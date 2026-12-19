"""
API de Facturacion Electronica DIAN
====================================
FastAPI + lxml + cryptography + SQLite + WeasyPrint

Endpoints:
  POST   /facturas              → genera, firma, envia a DIAN, guarda PDF, envia email
  GET    /facturas              → lista facturas generadas
  GET    /facturas/{numero}     → consulta una factura
  GET    /facturas/{numero}/pdf → descarga el PDF
  GET    /facturas/{numero}/xml → descarga el XML firmado
  GET    /empresa               → info de la empresa configurada
  GET    /health                → estado de la API
"""

import asyncio
import logging
import os
import re
from datetime import datetime
from decimal import Decimal
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, JSONResponse
from pydantic import BaseModel, EmailStr, field_validator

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

from database import FacturaDB
from pdf_generator import generar_pdf
from email_sender import enviar_factura_email

# ── Configurar logging ─────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
log = logging.getLogger("facturacion")

# ── Cargar variables de entorno ────────────────────

load_dotenv()


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


# ── Configuracion de la empresa ────────────────────

EMPRESA_EMISORA = Empresa(
    nit=_env("NIT_EMPRESA", "900123456"),
    digito_verificacion=_env("DV_EMPRESA", "7"),
    razon_social=_env("RAZON_SOCIAL", "Mi Empresa SAS"),
    nombre_comercial=_env("NOMBRE_COMERCIAL", "Mi Empresa"),
    direccion=_env("DIRECCION_EMPRESA", "Calle 10 # 5-23"),
    ciudad=_env("CIUDAD_EMPRESA", "Cali"),
    departamento_codigo=_env("DEPARTAMENTO_CODIGO", "76"),
    pais_codigo="CO",
    regimen=_env("REGIMEN", "O-13"),
    correo=_env("CORREO_EMPRESA", "facturacion@miempresa.com"),
    telefono=_env("TELEFONO_EMPRESA", "3001234567"),
)

CONFIG_DIAN = {
    "ambiente": _env("AMBIENTE_DIAN", "2"),
    "clave_tecnica": _env(
        "CLAVE_TECNICA",
        "" if _env("AMBIENTE_DIAN", "2") == "1" else "fc8eac422eba16e22ffd8c6f94b3f40a6e38162c",
    ),
    "url_dian": _env("URL_DIAN", "https://vpfe-hab.dian.gov.co/WcfDianCustomerServices.svc"),
    "prefijo": _env("PREFIJO", "SETP"),
}

if CONFIG_DIAN["ambiente"] == "1" and not CONFIG_DIAN["clave_tecnica"]:
    raise RuntimeError("CLAVE_TECNICA es obligatoria en ambiente de produccion.")

CONFIG_SMTP = {
    "host": _env("SMTP_HOST", ""),
    "port": int(_env("SMTP_PORT", "587")),
    "user": _env("SMTP_USER", ""),
    "password": _env("SMTP_PASSWORD", ""),
    "from": _env("SMTP_FROM", ""),
}

CONSECUTIVO_INICIAL = int(_env("CONSECUTIVO_INICIAL", "990000000"))

# ── Inicializar modulos ────────────────────────────

CERT_PATH = _env("CERT_PATH", "certificado_prueba.p12")
CERT_PASS = _env(
    "CERT_PASSWORD",
    "" if CONFIG_DIAN["ambiente"] == "1" else "prueba123",
)

if CONFIG_DIAN["ambiente"] == "1":
    if not CERT_PASS:
        raise RuntimeError("CERT_PASSWORD es obligatorio en ambiente de produccion.")
    if not os.path.exists(CERT_PATH):
        raise RuntimeError("No se encontro el certificado digital configurado en CERT_PATH.")
elif not os.path.exists(CERT_PATH):
    log.info("Creando certificado de prueba...")
    crear_certificado_prueba(CERT_PATH, CERT_PASS)

certificado = CertificadoDigital(CERT_PATH, CERT_PASS)
firmador = FirmadorXAdES(certificado)
generador = GeneradorXMLFactura()
db = FacturaDB(_env("DB_PATH", "facturas.db"))

log.info(f"Certificado cargado: {certificado.issuer_name}")
log.info(f"Base de datos: {db.db_path}")


# ── Función de background: PDF + email ─────────────

async def _generar_y_enviar_pdf(
    factura: Factura,
    cufe: str,
    xml_firmado: bytes,
    items_data: list[dict],
    receptor_correo: Optional[str],
):
    """Tarea en background: genera PDF, guarda en BD y envia por email."""
    try:
        pdf_bytes = await asyncio.to_thread(
            generar_pdf,
            numero_factura=factura.numero_factura,
            cufe=cufe,
            fecha_emision=factura.fecha_emision.isoformat(),
            emisor_nombre=EMPRESA_EMISORA.razon_social,
            emisor_nit=EMPRESA_EMISORA.nit,
            emisor_direccion=EMPRESA_EMISORA.direccion,
            emisor_ciudad=EMPRESA_EMISORA.ciudad,
            emisor_telefono=EMPRESA_EMISORA.telefono or "",
            emisor_correo=EMPRESA_EMISORA.correo or "",
            receptor_nombre=factura.receptor.razon_social,
            receptor_nit=factura.receptor.nit,
            receptor_direccion=factura.receptor.direccion or "",
            receptor_ciudad=factura.receptor.ciudad or "",
            receptor_correo=receptor_correo,
            items=items_data,
            subtotal=str(factura.total_sin_iva),
            total_iva=str(factura.total_iva),
            total_a_pagar=str(factura.total_a_pagar),
            nota=factura.nota,
            forma_pago=factura.forma_pago,
            medio_pago=factura.medio_pago,
        )

        db.guardar_pdf(factura.numero_factura, pdf_bytes)
        log.info(f"PDF guardado para factura {factura.numero_factura}")

        if receptor_correo and CONFIG_SMTP["host"]:
            await asyncio.to_thread(
                enviar_factura_email,
                destinatario=receptor_correo,
                numero_factura=factura.numero_factura,
                pdf_bytes=pdf_bytes,
                smtp_host=CONFIG_SMTP["host"],
                smtp_port=CONFIG_SMTP["port"],
                smtp_user=CONFIG_SMTP["user"],
                smtp_password=CONFIG_SMTP["password"],
                smtp_from=CONFIG_SMTP["from"],
                cufe=cufe,
            )

    except Exception as e:
        log.error(f"Error en tarea background (PDF/email): {e}")


# ── Schemas Pydantic ───────────────────────────────


class ImpuestoRequest(BaseModel):
    codigo: str = "01"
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
    tipo_documento: str = "13"
    numero_documento: str
    nombre: str
    correo: Optional[EmailStr] = None
    direccion: str = "No especificada"
    ciudad: str = "Colombia"
    departamento_codigo: str = "11"

    @field_validator("tipo_documento")
    @classmethod
    def validar_tipo_doc(cls, v):
        if v not in ("13", "31", "22", "41", "42", "50", "91"):
            raise ValueError(f"tipo_documento debe ser uno de: 13,31,22,41,42,50,91")
        return v


class FacturaRequest(BaseModel):
    receptor: ReceptorRequest
    items: list[ItemRequest]
    forma_pago: str = "1"
    medio_pago: str = "10"
    nota: Optional[str] = None

    @field_validator("items")
    @classmethod
    def al_menos_un_item(cls, v):
        if not v:
            raise ValueError("Debe incluir al menos un item")
        return v


class TotalesResponse(BaseModel):
    subtotal: str
    total_iva: str
    total_a_pagar: str
    moneda: str = "COP"


class FacturaResponse(BaseModel):
    numero_factura: str
    cufe: str
    track_id: Optional[str] = None
    fecha_emision: str
    estado_dian: str
    mensaje_dian: str
    totales: TotalesResponse
    xml_bytes: int


class FacturaListItem(BaseModel):
    numero_factura: str
    cufe: str
    fecha_emision: str
    receptor_nit: str
    receptor_nombre: str
    total_a_pagar: str
    estado_dian: str
    pdf_enviado: bool
    created_at: str


# ── App FastAPI ────────────────────────────────────

app = FastAPI(
    title="API Facturacion Electronica DIAN",
    description="Genera, firma y envia facturas electronicas a la DIAN (UBL 2.1 / XAdES-EPES). Incluye generacion de PDF y envio por email.",
    version="2.0.0",
)

CORS_ORIGINS = [
    origin.strip()
    for origin in _env("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials="*" not in CORS_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


# ── GET /health ────────────────────────────────────


@app.get("/health", tags=["Sistema"])
def health():
    return {
        "status": "ok",
        "empresa": EMPRESA_EMISORA.razon_social,
        "nit": EMPRESA_EMISORA.nit,
        "ambiente": "pruebas" if CONFIG_DIAN["ambiente"] == "2" else "produccion",
        "certificado": certificado.issuer_name,
        "facturas_emitidas": db.total_facturas(),
        "pdf_pendientes": db.total_facturas()
        - sum(
            1
            for f in db.listar_facturas(limit=99999)
            if f["pdf_enviado"]
        ),
    }


# ── GET /empresa ───────────────────────────────────


@app.get("/empresa", tags=["Configuracion"])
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
        "smtp_configurado": bool(CONFIG_SMTP["host"]),
    }


# ── POST /facturas ─────────────────────────────────


@app.post(
    "/facturas",
    response_model=FacturaResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Facturacion"],
    summary="Generar y enviar factura electronica a la DIAN",
)
async def crear_factura(datos: FacturaRequest):
    """Recibe los datos del receptor e items, genera XML UBL 2.1,
    firma con XAdES-EPES, envia a la DIAN, genera PDF y envia por email."""

    # ── 1. Construir receptor ─────────────────────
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

    # ── 2. Construir items ────────────────────────
    items = []
    items_data = []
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
        items_data.append({
            "numero_linea": i,
            "descripcion": item_req.descripcion,
            "cantidad": str(item_req.cantidad),
            "precio_unitario": str(item_req.precio_unitario),
            "unidad": item_req.unidad,
            "impuesto_codigo": imp.codigo,
            "impuesto_porcentaje": str(imp.porcentaje),
            "impuesto_base": str(base),
            "impuesto_valor": str(valor_impuesto),
        })

    # ── 3. Construir factura ──────────────────────
    consecutivo = db.obtener_consecutivo(
        CONFIG_DIAN["prefijo"], CONSECUTIVO_INICIAL
    )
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

    # ── 4. Generar XML ────────────────────────────
    try:
        xml_sin_firma = generador.generar(factura)
    except Exception as e:
        log.error(f"Error generando XML: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error interno generando XML.",
        )

    # ── 5. Firmar XML ─────────────────────────────
    try:
        xml_firmado = firmador.firmar_xml(xml_sin_firma)
    except Exception as e:
        log.error(f"Error firmando XML: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error interno en firma digital.",
        )

    log.info(f"XML firmado: {len(xml_firmado)} bytes")

    # ── 6. Enviar a la DIAN ───────────────────────
    try:
        respuesta_dian = await enviar_a_dian_async(
            xml_firmado,
            ambiente=CONFIG_DIAN["ambiente"],
            url_dian=CONFIG_DIAN.get("url_dian"),
            timeout=30.0,
            nombre_archivo=f"{factura.numero_factura}.xml",
        )
    except Exception as e:
        log.error(f"Error enviando a DIAN: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error comunicandose con la DIAN.",
        )

    aprobada = respuesta_dian["codigo"] == "00"
    log.info(
        f"Factura {factura.numero_factura} -> DIAN: "
        f"{'APROBADA' if aprobada else 'RECHAZADA'} | {respuesta_dian['descripcion']}"
    )

    estado_dian = "VALIDADA" if aprobada else "RECHAZADA"

    # ── 7. Guardar en BD ──────────────────────────
    track_id = respuesta_dian.get("track_id")
    db.guardar_factura(
        numero_factura=factura.numero_factura,
        cufe=cufe,
        fecha_emision=factura.fecha_emision.isoformat(),
        emisor_nit=EMPRESA_EMISORA.nit,
        emisor_nombre=EMPRESA_EMISORA.razon_social,
        receptor_tipo_doc=datos.receptor.tipo_documento,
        receptor_nit=datos.receptor.numero_documento,
        receptor_nombre=datos.receptor.nombre,
        receptor_correo=str(datos.receptor.correo) if datos.receptor.correo else None,
        total_sin_iva=str(factura.total_sin_iva),
        total_iva=str(factura.total_iva),
        total_a_pagar=str(factura.total_a_pagar),
        moneda="COP",
        forma_pago=datos.forma_pago,
        medio_pago=datos.medio_pago,
        nota=datos.nota,
        estado_dian=estado_dian,
        mensaje_dian=respuesta_dian["descripcion"],
        track_id=track_id,
        xml_firmado=xml_firmado,
        items=items_data,
    )

    # ── 8. PDF + Email en background ──────────────
    receptor_correo = str(datos.receptor.correo) if datos.receptor.correo else None
    asyncio.create_task(
        _generar_y_enviar_pdf(factura, cufe, xml_firmado, items_data, receptor_correo)
    )

    # ── 9. Retornar resultado ─────────────────────
    return FacturaResponse(
        numero_factura=factura.numero_factura,
        cufe=cufe,
        track_id=track_id,
        fecha_emision=factura.fecha_emision.isoformat(),
        estado_dian=estado_dian,
        mensaje_dian=respuesta_dian["descripcion"],
        totales=TotalesResponse(
            subtotal=f"{factura.total_sin_iva:,.2f}",
            total_iva=f"{factura.total_iva:,.2f}",
            total_a_pagar=f"{factura.total_a_pagar:,.2f}",
        ),
        xml_bytes=len(xml_firmado),
    )


# ── GET /facturas ──────────────────────────────────


@app.get("/facturas", tags=["Facturacion"], response_model=list[FacturaListItem])
def listar_facturas(limit: int = 50, offset: int = 0):
    """Lista las facturas emitidas, ordenadas por fecha (mas reciente primero)."""
    rows = db.listar_facturas(limit=limit, offset=offset)
    return [
        FacturaListItem(
            numero_factura=r["numero_factura"],
            cufe=r["cufe"],
            fecha_emision=r["fecha_emision"],
            receptor_nit=r["receptor_nit"],
            receptor_nombre=r["receptor_nombre"],
            total_a_pagar=r["total_a_pagar"],
            estado_dian=r["estado_dian"],
            pdf_enviado=bool(r["pdf_enviado"]),
            created_at=r["created_at"],
        )
        for r in rows
    ]


# ── GET /facturas/{numero} ─────────────────────────


@app.get("/facturas/{numero_factura}", tags=["Facturacion"])
def consultar_factura(numero_factura: str):
    """Consulta el detalle completo de una factura por su numero."""
    factura = db.obtener_factura(numero_factura)
    if not factura:
        raise HTTPException(status_code=404, detail="Factura no encontrada")

    factura.pop("xml_firmado", None)
    factura.pop("pdf", None)

    return {
        "numero_factura": factura["numero_factura"],
        "cufe": factura["cufe"],
        "fecha_emision": factura["fecha_emision"],
        "emisor": {
            "nit": factura["emisor_nit"],
            "nombre": factura["emisor_nombre"],
        },
        "receptor": {
            "tipo_documento": factura["receptor_tipo_doc"],
            "nit": factura["receptor_nit"],
            "nombre": factura["receptor_nombre"],
            "correo": factura["receptor_correo"],
        },
        "items": [
            {
                "numero_linea": i["numero_linea"],
                "descripcion": i["descripcion"],
                "cantidad": i["cantidad"],
                "precio_unitario": i["precio_unitario"],
                "unidad": i["unidad"],
                "impuesto": {
                    "codigo": i["impuesto_codigo"],
                    "porcentaje": i["impuesto_porcentaje"],
                    "base": i["impuesto_base"],
                    "valor": i["impuesto_valor"],
                },
            }
            for i in (factura.get("items") or [])
        ],
        "totales": {
            "subtotal": factura["total_sin_iva"],
            "total_iva": factura["total_iva"],
            "total_a_pagar": factura["total_a_pagar"],
            "moneda": factura["moneda"],
        },
        "estado_dian": factura["estado_dian"],
        "mensaje_dian": factura["mensaje_dian"],
        "pdf_enviado": bool(factura["pdf_enviado"]),
        "url_consulta_dian": f"https://catalogo-vpfe.dian.gov.co/document/searchqr?documentkey={factura['cufe']}",
    }


# ── GET /facturas/{numero}/pdf ─────────────────────


@app.get("/facturas/{numero_factura}/pdf", tags=["Facturacion"])
def descargar_pdf(numero_factura: str):
    """Descarga el PDF de la factura."""
    factura = db.obtener_factura(numero_factura)
    if not factura:
        raise HTTPException(status_code=404, detail="Factura no encontrada")

    pdf_bytes = db.obtener_pdf(numero_factura)
    if not pdf_bytes:
        raise HTTPException(status_code=404, detail="PDF aun no generado")

    safe_filename = re.sub(r"[^A-Za-z0-9._-]", "_", numero_factura)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_filename}.pdf"'
        },
    )


# ── GET /facturas/{numero}/xml ─────────────────────


@app.get("/facturas/{numero_factura}/xml", tags=["Facturacion"])
def descargar_xml(numero_factura: str):
    """Descarga el XML firmado de la factura."""
    factura = db.obtener_factura(numero_factura)
    if not factura:
        raise HTTPException(status_code=404, detail="Factura no encontrada")

    xml_bytes = db.obtener_xml(numero_factura)
    if not xml_bytes:
        raise HTTPException(status_code=404, detail="XML no encontrado")

    safe_filename = re.sub(r"[^A-Za-z0-9._-]", "_", numero_factura)
    return Response(
        content=xml_bytes,
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_filename}.xml"'
        },
    )
