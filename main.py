"""
API de Facturación Electrónica DIAN
====================================
FastAPI + lxml + cryptography

Endpoints:
  POST /facturas          → genera, firma y envía factura a la DIAN
  GET  /facturas/{numero} → consulta estado de una factura
  GET  /empresa           → info de la empresa configurada
  GET  /health            → estado de la API
"""

import uuid
import httpx
import logging
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, field_validator

# Importar los módulos que ya construimos
from xml_generator import (
    Empresa,
    ItemFactura,
    Impuesto,
    Factura,
    GeneradorXMLFactura,
    calcular_cufe,
)

from firma_dian import CertificadoDigital, FirmadorXAdES, crear_certificado_prueba

from envio_soap import enviar_a_dian_async

import os

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("facturacion")


# ─────────────────────────────────────────────────────
# CONFIGURACIÓN FIJA DE LA EMPRESA EMISORA
# (en producción esto vendría de variables de entorno
#  o una tabla de configuración en la BD)
# ─────────────────────────────────────────────────────

EMPRESA_EMISORA = Empresa(
    nit="900123456",
    digito_verificacion="7",
    razon_social="Mi Empresa SAS",
    nombre_comercial="Mi Empresa",
    direccion="Calle 10 # 5-23",
    ciudad="Cali",
    departamento_codigo="76",  # 76 = Valle del Cauca
    pais_codigo="CO",
    regimen="O-13",  # Responsable de IVA
    correo="facturacion@miempresa.com",
    telefono="3001234567",
)

CONFIG_DIAN = {
    # Ambiente: "1"=producción, "2"=pruebas
    "ambiente": "2",
    # Clave técnica entregada por la DIAN al registrar el software
    "clave_tecnica": "fc8eac422eba16e22ffd8c6f94b3f40a6e38162c",
    # URL inventada para pruebas (en producción sería el WS SOAP de la DIAN)
    "url_dian": "https://vpfe-hab.dian.gov.co/WcfDianCustomerServices.svc",
    # Prefijo autorizado por la DIAN en MUISCA
    "prefijo": "SETP",
}

# Consecutivo en memoria (en producción esto va en la BD)
_consecutivo_actual = 990000000


def siguiente_consecutivo() -> str:
    global _consecutivo_actual
    _consecutivo_actual += 1
    return str(_consecutivo_actual)


# ─────────────────────────────────────────────────────
# CERTIFICADO DIGITAL
# ─────────────────────────────────────────────────────

CERT_PATH = "certificado_prueba.p12"
CERT_PASS = "prueba123"

if not os.path.exists(CERT_PATH):
    log.info("Creando certificado de prueba...")
    crear_certificado_prueba(CERT_PATH, CERT_PASS)

certificado = CertificadoDigital(CERT_PATH, CERT_PASS)
firmador = FirmadorXAdES(certificado)
generador = GeneradorXMLFactura()

log.info(f"Certificado cargado: {certificado.issuer_name}")


# ─────────────────────────────────────────────────────
# SCHEMAS PYDANTIC (lo que recibe la API)
# ─────────────────────────────────────────────────────


class ImpuestoRequest(BaseModel):
    codigo: str = "01"  # "01"=IVA, "04"=INC, "ZZ"=no aplica
    porcentaje: Decimal = Decimal("19.00")

    @field_validator("codigo")
    @classmethod
    def validar_codigo(cls, v):
        if v not in ("01", "04", "ZZ"):
            raise ValueError("codigo debe ser 01 (IVA), 04 (INC) o ZZ")
        return v


class ItemRequest(BaseModel):
    descripcion: str
    cantidad: Decimal
    precio_unitario: Decimal
    unidad: str = "EA"
    impuesto: ImpuestoRequest = ImpuestoRequest()

    @field_validator("cantidad", "precio_unitario")
    @classmethod
    def debe_ser_positivo(cls, v):
        if v <= 0:
            raise ValueError("Debe ser mayor a 0")
        return v


class ReceptorRequest(BaseModel):
    tipo_documento: str = "13"  # 13=cédula, 31=NIT, 22=pasaporte
    numero_documento: str
    nombre: str
    correo: Optional[EmailStr] = None
    direccion: str = "No especificada"
    ciudad: str = "Colombia"
    departamento_codigo: str = "11"

    @field_validator("tipo_documento")
    @classmethod
    def validar_tipo_doc(cls, v):
        validos = ("13", "31", "22", "41", "42", "50", "91")
        if v not in validos:
            raise ValueError(f"tipo_documento debe ser uno de: {validos}")
        return v


class FacturaRequest(BaseModel):
    receptor: ReceptorRequest
    items: list[ItemRequest]
    forma_pago: str = "1"  # 1=contado, 2=crédito
    medio_pago: str = "10"  # 10=efectivo, 42=débito, 48=tarjeta
    nota: Optional[str] = None

    @field_validator("items")
    @classmethod
    def al_menos_un_item(cls, v):
        if not v:
            raise ValueError("Debe incluir al menos un ítem")
        return v


# ─────────────────────────────────────────────────────
# SCHEMAS DE RESPUESTA
# ─────────────────────────────────────────────────────


class TotalesResponse(BaseModel):
    subtotal: str
    total_iva: str
    total_a_pagar: str
    moneda: str = "COP"


class FacturaResponse(BaseModel):
    numero_factura: str
    cufe: str
    fecha_emision: str
    estado_dian: str
    mensaje_dian: str
    totales: TotalesResponse
    xml_bytes: int

    # ── Código de producción (descomentar cuando tengas el WS real) ──
    # envelope = construir_soap_envelope(xml_firmado)
    # async with httpx.AsyncClient(timeout=30) as client:
    #     resp = await client.post(
    #         url,
    #         content=envelope,
    #         headers={"Content-Type": "text/xml; charset=utf-8",
    #                  "SOAPAction": "http://wcf.dian.colombia/IWcfDianCustomerServices/SendBillSync"},
    #     )
    # return parsear_application_response(resp.content)


# ─────────────────────────────────────────────────────
# APP FASTAPI
# ─────────────────────────────────────────────────────

app = FastAPI(
    title="API Facturación Electrónica DIAN",
    description="Genera, firma y envía facturas electrónicas a la DIAN (UBL 2.1 / Anexo Técnico v1.9)",
    version="1.0.0",
)


# ── GET /health ───────────────────────────────────────


@app.get("/health", tags=["Sistema"])
def health():
    return {
        "status": "ok",
        "empresa": EMPRESA_EMISORA.razon_social,
        "nit": EMPRESA_EMISORA.nit,
        "ambiente": "pruebas" if CONFIG_DIAN["ambiente"] == "2" else "producción",
        "certificado": certificado.issuer_name,
    }


# ── GET /empresa ──────────────────────────────────────


@app.get("/empresa", tags=["Configuración"])
def obtener_empresa():
    return {
        "nit": EMPRESA_EMISORA.nit,
        "razon_social": EMPRESA_EMISORA.razon_social,
        "nombre_comercial": EMPRESA_EMISORA.nombre_comercial,
        "ciudad": EMPRESA_EMISORA.ciudad,
        "correo": EMPRESA_EMISORA.correo,
        "regimen": EMPRESA_EMISORA.regimen,
        "ambiente_dian": CONFIG_DIAN["ambiente"],
        "prefijo": CONFIG_DIAN["prefijo"],
    }


# ── POST /facturas ────────────────────────────────────


@app.post(
    "/facturas",
    response_model=FacturaResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Facturación"],
    summary="Generar y enviar factura electrónica a la DIAN",
)
async def crear_factura(datos: FacturaRequest):
    """
    Recibe los datos del receptor e ítems, genera el XML UBL 2.1,
    lo firma con XAdES-EPES y lo envía al servicio de la DIAN.

    Retorna el número de factura, CUFE y estado de validación.
    """

    # ── 1. Construir receptor ─────────────────────────
    receptor = Empresa(
        nit=datos.receptor.numero_documento,
        digito_verificacion="0",
        razon_social=datos.receptor.nombre,
        nombre_comercial=None,
        direccion=datos.receptor.direccion,
        ciudad=datos.receptor.ciudad,
        departamento_codigo=datos.receptor.departamento_codigo,
        tipo_documento=datos.receptor.tipo_documento,
        regimen="R-99-PN",
        correo=str(datos.receptor.correo) if datos.receptor.correo else None,
    )

    # ── 2. Construir ítems con cálculo de impuestos ───
    items = []
    for i, item_req in enumerate(datos.items, start=1):
        base = (item_req.cantidad * item_req.precio_unitario).quantize(Decimal("0.01"))
        imp = item_req.impuesto
        valor_impuesto = Decimal("0.00")

        if imp.codigo != "ZZ":
            valor_impuesto = (base * imp.porcentaje / 100).quantize(Decimal("0.01"))

        items.append(
            ItemFactura(
                numero_linea=i,
                descripcion=item_req.descripcion,
                cantidad=item_req.cantidad,
                precio_unitario=item_req.precio_unitario,
                unidad=item_req.unidad,
                impuestos=[
                    Impuesto(
                        codigo=imp.codigo,
                        porcentaje=imp.porcentaje,
                        base=base,
                        valor=valor_impuesto,
                    )
                ],
            )
        )

    # ── 3. Construir factura ──────────────────────────
    consecutivo = siguiente_consecutivo()
    factura = Factura(
        prefijo=CONFIG_DIAN["prefijo"],
        consecutivo=consecutivo,
        fecha_emision=datetime.now(),
        emisor=EMPRESA_EMISORA,
        receptor=receptor,
        items=items,
        clave_tecnica=CONFIG_DIAN["clave_tecnica"],
        ambiente=CONFIG_DIAN["ambiente"],
        forma_pago=datos.forma_pago,
        medio_pago=datos.medio_pago,
        nota=datos.nota,
    )

    cufe = calcular_cufe(factura)
    log.info(f"Generando factura {factura.numero_factura} | CUFE: {cufe[:20]}...")

    # ── 4. Generar XML ────────────────────────────────
    try:
        xml_sin_firma = generador.generar(factura)
    except Exception as e:
        log.error(f"Error generando XML: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error generando XML: {str(e)}",
        )

    # ── 5. Firmar XML ─────────────────────────────────
    try:
        xml_firmado = firmador.firmar_xml(xml_sin_firma)
    except Exception as e:
        log.error(f"Error firmando XML: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error en firma digital: {str(e)}",
        )

    log.info(f"XML firmado: {len(xml_firmado)} bytes")

    # ── 6. Enviar a la DIAN ───────────────────────────
    try:
        respuesta_dian = await enviar_a_dian_async(
            xml_firmado,
            ambiente=CONFIG_DIAN["ambiente"],
            url_dian=CONFIG_DIAN.get("url_dian"),  # opcional, si quieres override
            timeout=30.0,
            nombre_archivo=f"{factura.numero_factura}.xml",
        )
    except Exception as e:
        log.error(f"Error enviando a DIAN: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Error comunicándose con la DIAN: {str(e)}",
        )

    aprobada = respuesta_dian["codigo"] == "00"
    log.info(
        f"Factura {factura.numero_factura} → DIAN: "
        f"{'APROBADA' if aprobada else 'RECHAZADA'} | {respuesta_dian['descripcion']}"
    )

    # ── 7. Retornar resultado ─────────────────────────
    return FacturaResponse(
        numero_factura=factura.numero_factura,
        cufe=cufe,
        fecha_emision=factura.fecha_emision.isoformat(),
        estado_dian="VALIDADA" if aprobada else "RECHAZADA",
        mensaje_dian=respuesta_dian["descripcion"],
        totales=TotalesResponse(
            subtotal=f"{factura.total_sin_iva:,.2f}",
            total_iva=f"{factura.total_iva:,.2f}",
            total_a_pagar=f"{factura.total_a_pagar:,.2f}",
        ),
        xml_bytes=len(xml_firmado),
    )


# ── GET /facturas/{numero} ────────────────────────────


@app.get("/facturas/{numero_factura}", tags=["Facturación"])
def consultar_factura(numero_factura: str):
    """
    Consulta el estado de una factura por su número.
    En producción esto consultaría la BD o el WS de la DIAN.
    """
    # Placeholder — en producción consulta tu BD
    return {
        "numero_factura": numero_factura,
        "mensaje": "En producción aquí consultas el estado en tu BD o en la DIAN",
        "url_consulta_dian": f"https://catalogo-vpfe-hab.dian.gov.co/document/searchqr?documentkey={numero_factura}",
    }
