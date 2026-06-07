"""
envio_soap.py - Módulo de envío SOAP a los servicios electrónicos de la DIAN

Implementa:
- Construcción del sobre SOAP con el XML firmado embebido como AttachedDocument.
- Envío síncrono y asíncrono al WS de validación previa.
- Parseo de la respuesta ApplicationResponse (código, mensaje, CUFE).
"""

import base64
import logging
from typing import Optional, Dict, Any
from lxml import etree
import httpx

# Configurar logging
logger = logging.getLogger(__name__)

# URLs de los servicios de la DIAN (ambiente pruebas / producción)
URLS_DIAN = {
    "2": "https://vpfe-hab.dian.gov.co/WcfDianCustomerServices.svc",   # Habilitación / pruebas
    "1": "https://vpfe.dian.gov.co/WcfDianCustomerServices.svc",       # Producción
}


def construir_soap_envelope(xml_firmado: bytes, nombre_archivo: str = "factura.xml") -> bytes:
    """
    Construye el sobre SOAP que envuelve el XML firmado.

    El XML firmado se coloca en Base64 dentro del elemento <contentData>,
    y se especifica el nombre del archivo en <fileName>.

    Esquema esperado por la DIAN:
        <soap:Envelope ...>
          <soap:Body>
            <SendBillAsync xmlns="http://tempuri.org/">
              <fileName>factura.xml</fileName>
              <contentData>base64...</contentData>
            </SendBillAsync>
          </soap:Body>
        </soap:Envelope>
    """
    # Codificar el XML firmado a Base64 (sin saltos de línea)
    contenido_b64 = base64.b64encode(xml_firmado).decode("ascii")

    # Construir el sobre SOAP usando lxml para garantizar namespaces correctos
    ns_soap = "http://schemas.xmlsoap.org/soap/envelope/"
    ns_tempuri = "http://tempuri.org/"

    envelope = etree.Element(f"{{{ns_soap}}}Envelope", nsmap={
        "soap": ns_soap,
    })
    body = etree.SubElement(envelope, f"{{{ns_soap}}}Body")
    send_bill = etree.SubElement(body, f"{{{ns_tempuri}}}SendBillAsync")

    file_name_elem = etree.SubElement(send_bill, f"{{{ns_tempuri}}}fileName")
    file_name_elem.text = nombre_archivo

    content_data_elem = etree.SubElement(send_bill, f"{{{ns_tempuri}}}contentData")
    content_data_elem.text = contenido_b64

    # Convertir a bytes con declaración XML (opcional pero recomendado)
    xml_str = etree.tostring(envelope, encoding="UTF-8", xml_declaration=True, pretty_print=True)
    return xml_str


def parsear_respuesta_dian(respuesta_xml: bytes) -> Dict[str, Any]:
    """
    Parsea la respuesta de la DIAN (ApplicationResponse) y extrae:
        - código de respuesta (00 = aceptado, 99 = rechazado, otros)
        - descripción del mensaje
        - CUFE / UUID si está presente
        - XML completo de la respuesta (para depuración)

    Retorna un diccionario con las claves:
        codigo, descripcion, cufe, application_response_xml (str)
    """
    try:
        root = etree.fromstring(respuesta_xml)
    except etree.XMLSyntaxError as e:
        logger.error(f"Error parseando respuesta XML de la DIAN: {e}")
        return {
            "codigo": "ERROR",
            "descripcion": f"Error parseando XML: {str(e)}",
            "cufe": None,
            "application_response_xml": respuesta_xml.decode("utf-8", errors="replace"),
        }

    # Namespaces comunes en la respuesta
    ns = {
        "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
        "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
        "fe": "http://www.dian.gov.co/contratos/facturaelectronica/v1",
    }

    # Buscar el código de respuesta (ResponseCode)
    codigo_elem = root.find(".//cbc:ResponseCode", namespaces=ns)
    codigo = codigo_elem.text if codigo_elem is not None else "99"

    # Descripción del resultado
    desc_elem = root.find(".//cbc:Description", namespaces=ns)
    descripcion = desc_elem.text if desc_elem is not None else "Sin descripción"

    # CUFE: se encuentra en el UUID del documento original referenciado
    # Normalmente en ApplicationResponse > cac:DocumentResponse > cac:DocumentReference > cbc:UUID
    cufe = None
    uuid_elem = root.find(".//cac:DocumentResponse/cac:DocumentReference/cbc:UUID", namespaces=ns)
    if uuid_elem is not None:
        cufe = uuid_elem.text

    # Track ID: cbc:ID del ApplicationResponse (identificador de la transacción DIAN)
    track_id = None
    id_elem = root.find(".//cbc:ID", namespaces=ns)
    if id_elem is not None:
        track_id = id_elem.text

    return {
        "codigo": codigo,
        "descripcion": descripcion,
        "cufe": cufe,
        "track_id": track_id,
        "application_response_xml": etree.tostring(root, encoding="unicode", pretty_print=True),
    }


async def enviar_a_dian_async(
    xml_firmado: bytes,
    ambiente: str = "2",
    url_dian: Optional[str] = None,
    timeout: float = 30.0,
    nombre_archivo: str = "factura.xml",
) -> Dict[str, Any]:
    """
    Envía el XML firmado a la DIAN de forma asíncrona.

    Parámetros:
        xml_firmado: bytes del XML firmado (UBL + XAdES)
        ambiente: "1" = producción, "2" = pruebas (habilitación)
        url_dian: URL personalizada (opcional, sobreescribe la automática)
        timeout: segundos de espera
        nombre_archivo: nombre del archivo dentro del sobre SOAP

    Retorna:
        Diccionario con:
            - estado: "enviado" / "error"
            - codigo: "00", "99", "ERROR"
            - descripcion: texto legible
            - cufe: string (si disponible)
            - application_response_xml: XML de respuesta (str)
            - error_detalle: (si ocurrió)
    """
    # Determinar URL destino
    if url_dian is None:
        url_dian = URLS_DIAN.get(ambiente)
        if not url_dian:
            raise ValueError(f"Ambiente inválido: {ambiente}. Use '1' o '2'.")
    else:
        # Si se proporciona URL, se usa directamente
        pass

    # Construir sobre SOAP
    soap_envelope = construir_soap_envelope(xml_firmado, nombre_archivo)

    # Headers HTTP necesarios
    headers = {
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": "http://tempuri.org/IServicesCustomer/SendBillAsync",
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url_dian, content=soap_envelope, headers=headers)
            response.raise_for_status()  # Lanza excepción si HTTP error
    except httpx.TimeoutException:
        logger.error(f"Timeout ({timeout}s) al conectar con la DIAN")
        return {
            "estado": "error",
            "codigo": "TIMEOUT",
            "descripcion": f"La conexión con la DIAN excedió el tiempo límite ({timeout}s)",
            "cufe": None,
            "application_response_xml": None,
            "error_detalle": "Timeout",
        }
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error {e.response.status_code}: {e.response.text[:500]}")
        return {
            "estado": "error",
            "codigo": f"HTTP_{e.response.status_code}",
            "descripcion": f"Error HTTP {e.response.status_code}",
            "cufe": None,
            "application_response_xml": e.response.text,
            "error_detalle": str(e),
        }
    except Exception as e:
        logger.exception("Error inesperado durante el envío a la DIAN")
        return {
            "estado": "error",
            "codigo": "UNKNOWN_ERROR",
            "descripcion": "Error interno de comunicación",
            "cufe": None,
            "application_response_xml": None,
            "error_detalle": str(e),
        }

    # Parsear la respuesta SOAP (puede venir con un wrapper SOAP)
    # La DIAN normalmente devuelve un sobre SOAP con el ApplicationResponse dentro
    respuesta_soap = response.content
    try:
        # Intentar extraer el contenido de la respuesta SOAP
        soap_root = etree.fromstring(respuesta_soap)
        # Buscar dentro del Body -> SendBillAsyncResponse -> SendBillAsyncResult (o ApplicationResponse directo)
        ns_soap = "http://schemas.xmlsoap.org/soap/envelope/"
        body = soap_root.find(f".//{{{ns_soap}}}Body")
        if body is not None:
            # El contenido puede ser un elemento <SendBillAsyncResponse> con un <SendBillAsyncResult>
            # O directamente el ApplicationResponse. Buscamos cualquier elemento hijo no namespace? Mejor buscar por tag local.
            # Alternativa: extraer todo el texto dentro del Body y parsearlo como XML.
            # La DIAN a veces devuelve ApplicationResponse como texto plano dentro de un nodo.
            # Vamos a buscar el primer elemento hijo del Body.
            for child in body:
                if child.text and child.text.strip().startswith("<"):
                    # Podría ser el XML embebido como texto
                    inner_xml = child.text.strip()
                    return parsear_respuesta_dian(inner_xml.encode("utf-8"))
                else:
                    # El hijo podría ser directamente el ApplicationResponse
                    return parsear_respuesta_dian(etree.tostring(child))
    except Exception as e:
        logger.warning(f"Error al parsear sobre SOAP, intentando directo: {e}")
        # Si no se pudo extraer, asumir que la respuesta completa es el ApplicationResponse
        return parsear_respuesta_dian(respuesta_soap)

    # Si no se encontró nada, devolver error
    return {
        "estado": "error",
        "codigo": "PARSE_ERROR",
        "descripcion": "No se pudo interpretar la respuesta de la DIAN",
        "cufe": None,
        "application_response_xml": respuesta_soap.decode("utf-8", errors="replace"),
        "error_detalle": "Respuesta SOAP sin ApplicationResponse detectable",
    }


def enviar_a_dian_sync(
    xml_firmado: bytes,
    ambiente: str = "2",
    url_dian: Optional[str] = None,
    timeout: float = 30.0,
    nombre_archivo: str = "factura.xml",
) -> Dict[str, Any]:
    """
    Versión síncrona de envío a la DIAN (útil para scripts o tareas en background).
    """
    import asyncio
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        # Si ya hay un loop corriendo, no podemos llamar run_until_complete, mejor lanzar advertencia
        # y usar asyncio.create_task? Mejor devolver error o usar asyncio.run_coroutine_threadsafe.
        # Para simplicidad, lanzamos una excepción indicando que se debe usar la versión async.
        raise RuntimeError(
            "No se puede llamar enviar_a_dian_sync desde un loop asíncrono. "
            "Use await enviar_a_dian_async() en su lugar."
        )
    else:
        return asyncio.run(enviar_a_dian_async(xml_firmado, ambiente, url_dian, timeout, nombre_archivo))


# Ejemplo de uso directo (solo para pruebas)
if __name__ == "__main__":
    # Simular un XML firmado (en realidad debería venir de firma_dian)
    dummy_xml = b"<?xml version='1.0'?><Invoice>...</Invoice>"
    resultado = enviar_a_dian_sync(dummy_xml, ambiente="2")
    print(resultado)