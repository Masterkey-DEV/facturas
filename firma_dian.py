"""
Módulo de Firma Digital XAdES-EPES para Factura Electrónica DIAN
================================================================
Estándar: XAdES-EPES (XML Advanced Electronic Signatures)
Política de firma: DIAN - Resolución 000165 de 2023

Qué hace este módulo:
  1. Carga tu certificado digital (.p12 o .pfx)
  2. Canonicaliza el XML (lo normaliza antes de firmar)
  3. Calcula el hash SHA256 del XML
  4. Firma ese hash con tu llave privada (RSA)
  5. Inserta la firma dentro del XML en el bloque ds:Signature

Dependencias: pip install lxml cryptography
"""

import base64
import hashlib
import uuid
from datetime import datetime, timezone
from lxml import etree
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509 import Certificate


# ─────────────────────────────────────────
# NAMESPACES
# ─────────────────────────────────────────
DS  = "http://www.w3.org/2000/09/xmldsig#"
XDS = "http://uri.etsi.org/01903/v1.3.2#"       # XAdES namespace
EXT = "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"

def ds(tag):  return f"{{{DS}}}{tag}"
def xds(tag): return f"{{{XDS}}}{tag}"
def ext(tag): return f"{{{EXT}}}{tag}"


# ─────────────────────────────────────────
# CARGADOR DE CERTIFICADO
# ─────────────────────────────────────────

class CertificadoDigital:
    """
    Carga un certificado .p12 / .pfx (el que compras a Certicámara etc.)
    y expone la llave privada y el certificado X.509.
    """

    def __init__(self, ruta_p12: str, password: str):
        with open(ruta_p12, "rb") as f:
            datos_p12 = f.read()

        self.llave_privada, self.certificado, self.cadena = (
            pkcs12.load_key_and_certificates(
                datos_p12,
                password.encode("utf-8"),
            )
        )

    @property
    def certificado_base64(self) -> str:
        """Certificado X.509 en Base64 (va dentro del XML)."""
        der = self.certificado.public_bytes(serialization.Encoding.DER)
        return base64.b64encode(der).decode("ascii")

    @property
    def serial_number(self) -> str:
        return str(self.certificado.serial_number)

    @property
    def issuer_name(self) -> str:
        return self.certificado.issuer.rfc4514_string()

    def firmar(self, datos: bytes) -> bytes:
        """Firma bytes con RSA-SHA256 y retorna la firma en bytes."""
        return self.llave_privada.sign(
            datos,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )


# ─────────────────────────────────────────
# CANONICALIZACIÓN C14N
# ─────────────────────────────────────────

def canonicalizar(elemento: etree._Element) -> bytes:
    """
    C14N (Canonical XML 1.0) - normaliza el XML antes de firmar.
    La DIAN exige este paso para que la firma sea reproducible.
    Sin esto, espacios y atributos podrían variar y la firma fallaría.
    """
    from io import BytesIO
    out = BytesIO()
    elemento.getroottree().write_c14n(out, exclusive=True, with_comments=False)
    # Si es un subelemento, canonicalizar solo ese elemento
    out2 = BytesIO()
    etree.ElementTree(elemento).write_c14n(
        out2, exclusive=True, with_comments=False
    )
    return out2.getvalue()


def hash_sha256_b64(datos: bytes) -> str:
    """SHA-256 de datos, resultado en Base64."""
    digest = hashlib.sha256(datos).digest()
    return base64.b64encode(digest).decode("ascii")


# ─────────────────────────────────────────
# CONSTRUCTOR DE LA FIRMA XADES-EPES
# ─────────────────────────────────────────

class FirmadorXAdES:
    """
    Construye y firma el bloque ds:Signature dentro del XML de la factura.

    Flujo interno:
      1. Canonicaliza el XML raíz              → digest del documento
      2. Construye SignedInfo con ese digest
      3. Canonicaliza SignedInfo               → lo que se firma con RSA
      4. Firma con llave privada               → SignatureValue
      5. Inserta todo en el XML original
    """

    # URL de la política de firma DIAN (obligatorio en XAdES-EPES)
    POLICY_ID  = "https://facturaelectronica.dian.gov.co/politicadefirma/v2/politicadefirmav2.pdf"
    POLICY_HASH = "dMoMvtcG5aIzgYo0tIsSQeVa5YzO6wVB3oLGoXZDj4o="  # SHA256 del PDF política DIAN

    def __init__(self, certificado: CertificadoDigital):
        self.cert = certificado

    def firmar_xml(self, xml_bytes: bytes) -> bytes:
        """
        Recibe el XML de la factura (con placeholder ds:Signature vacío),
        inserta la firma real y retorna el XML firmado como bytes.
        """
        parser = etree.XMLParser(remove_blank_text=False)
        tree   = etree.fromstring(xml_bytes, parser)

        sig_id   = f"xmldsig-{uuid.uuid4()}"
        ref_id   = f"xmldsig-ref0-{uuid.uuid4()}"
        ki_id    = f"xmldsig-keyinfo-{uuid.uuid4()}"
        obj_id   = f"xmldsig-object-{uuid.uuid4()}"
        sp_id    = f"xmldsig-signedprops-{uuid.uuid4()}"
        ts_firma = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000-05:00")

        # ── Paso 1: digest del documento completo ──────────────────────
        # Canonicalizar el XML sin el bloque de firma
        xml_sin_firma = self._remover_firma_existente(tree)
        c14n_doc      = canonicalizar(xml_sin_firma)
        digest_doc    = hash_sha256_b64(c14n_doc)

        # ── Paso 2: construir SignedProperties (XAdES) ─────────────────
        signed_props_el = self._construir_signed_properties(
            sp_id, sig_id, ts_firma
        )
        c14n_sp       = canonicalizar(signed_props_el)
        digest_sp     = hash_sha256_b64(c14n_sp)

        # ── Paso 3: construir SignedInfo ───────────────────────────────
        signed_info_el = self._construir_signed_info(
            ref_id, digest_doc, sp_id, digest_sp
        )

        # ── Paso 4: firmar SignedInfo con RSA-SHA256 ───────────────────
        c14n_si       = canonicalizar(signed_info_el)
        firma_bytes   = self.cert.firmar(c14n_si)
        firma_b64     = base64.b64encode(firma_bytes).decode("ascii")

        # ── Paso 5: construir bloque ds:Signature completo ─────────────
        signature_el  = self._construir_signature_completa(
            sig_id, signed_info_el, firma_b64,
            ki_id, obj_id, sp_id, signed_props_el
        )

        # ── Paso 6: insertar en el XML original ───────────────────────
        self._insertar_firma(tree, signature_el)

        return etree.tostring(
            tree,
            pretty_print=True,
            xml_declaration=True,
            encoding="UTF-8",
        )

    # ── Helpers privados ──────────────────────────────────────────────

    def _remover_firma_existente(self, tree: etree._Element) -> etree._Element:
        """Retorna una copia del árbol sin el placeholder ds:Signature."""
        import copy
        copia = copy.deepcopy(tree)
        # Buscar y vaciar el bloque ExtensionContent que contiene la firma
        for sig in copia.findall(f".//{{{DS}}}Signature"):
            sig.getparent().remove(sig)
        return copia

    def _construir_signed_properties(
        self, sp_id: str, sig_id: str, timestamp: str
    ) -> etree._Element:
        """
        SignedProperties: metadatos XAdES obligatorios.
        Incluye: timestamp, info del certificado, política de firma.
        """
        sp = etree.Element(
            xds("SignedProperties"),
            attrib={"Id": sp_id},
            nsmap={"xades": XDS},
        )

        # SignedSignatureProperties
        ssp = etree.SubElement(sp, xds("SignedSignatureProperties"))

        # Timestamp de la firma
        st = etree.SubElement(ssp, xds("SigningTime"))
        st.text = timestamp

        # Referencia al certificado del firmante
        sc = etree.SubElement(ssp, xds("SigningCertificate"))
        cert_el = etree.SubElement(sc, xds("Cert"))

        cert_digest = etree.SubElement(cert_el, xds("CertDigest"))
        dm = etree.SubElement(cert_digest, ds("DigestMethod"))
        dm.set("Algorithm", "http://www.w3.org/2001/04/xmlenc#sha256")
        dv = etree.SubElement(cert_digest, ds("DigestValue"))
        # Hash SHA256 del certificado DER
        der = self.cert.certificado.public_bytes(serialization.Encoding.DER)
        dv.text = base64.b64encode(hashlib.sha256(der).digest()).decode("ascii")

        issuer_serial = etree.SubElement(cert_el, xds("IssuerSerial"))
        x509in = etree.SubElement(issuer_serial, ds("X509IssuerName"))
        x509in.text = self.cert.issuer_name
        x509sn = etree.SubElement(issuer_serial, ds("X509SerialNumber"))
        x509sn.text = self.cert.serial_number

        # Política de firma DIAN (obligatorio XAdES-EPES)
        ssp2 = etree.SubElement(ssp, xds("SignaturePolicyIdentifier"))
        spi  = etree.SubElement(ssp2, xds("SignaturePolicyId"))
        siid = etree.SubElement(spi, xds("SigPolicyId"))

        ident = etree.SubElement(siid, xds("Identifier"))
        ident.text = self.POLICY_ID

        sph   = etree.SubElement(spi, xds("SigPolicyHash"))
        pm    = etree.SubElement(sph, ds("DigestMethod"))
        pm.set("Algorithm", "http://www.w3.org/2001/04/xmlenc#sha256")
        pv    = etree.SubElement(sph, ds("DigestValue"))
        pv.text = self.POLICY_HASH

        return sp

    def _construir_signed_info(
        self,
        ref_id: str,
        digest_doc: str,
        sp_id: str,
        digest_sp: str,
    ) -> etree._Element:
        """
        SignedInfo: qué algoritmos se usan y qué se está firmando.
        Contiene dos References:
          - Ref 0: el documento XML completo
          - Ref 1: las SignedProperties XAdES
        """
        si = etree.Element(ds("SignedInfo"), nsmap={"ds": DS})

        # Algoritmo de canonicalización
        cm = etree.SubElement(si, ds("CanonicalizationMethod"))
        cm.set("Algorithm", "http://www.w3.org/TR/2001/REC-xml-c14n-20010315")

        # Algoritmo de firma: RSA-SHA256
        sm = etree.SubElement(si, ds("SignatureMethod"))
        sm.set("Algorithm", "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256")

        # Reference 0: el documento XML
        ref0 = etree.SubElement(si, ds("Reference"))
        ref0.set("Id", ref_id)
        ref0.set("URI", "")  # URI vacío = documento completo

        transforms = etree.SubElement(ref0, ds("Transforms"))
        t = etree.SubElement(transforms, ds("Transform"))
        t.set("Algorithm", "http://www.w3.org/TR/1999/REC-xpath-19991116")
        xpath = etree.SubElement(t, ds("XPath"), nsmap={"ds": DS})
        xpath.text = "not(ancestor-or-self::ds:Signature)"

        dm0 = etree.SubElement(ref0, ds("DigestMethod"))
        dm0.set("Algorithm", "http://www.w3.org/2001/04/xmlenc#sha256")
        dv0 = etree.SubElement(ref0, ds("DigestValue"))
        dv0.text = digest_doc

        # Reference 1: SignedProperties XAdES
        ref1 = etree.SubElement(si, ds("Reference"))
        ref1.set("URI", f"#{sp_id}")
        ref1.set("Type", "http://uri.etsi.org/01903#SignedProperties")

        dm1 = etree.SubElement(ref1, ds("DigestMethod"))
        dm1.set("Algorithm", "http://www.w3.org/2001/04/xmlenc#sha256")
        dv1 = etree.SubElement(ref1, ds("DigestValue"))
        dv1.text = digest_sp

        return si

    def _construir_signature_completa(
        self,
        sig_id: str,
        signed_info_el: etree._Element,
        firma_b64: str,
        ki_id: str,
        obj_id: str,
        sp_id: str,
        signed_props_el: etree._Element,
    ) -> etree._Element:
        """Ensambla el elemento ds:Signature completo."""
        signature = etree.Element(
            ds("Signature"),
            attrib={"Id": sig_id},
            nsmap={"ds": DS, "xades": XDS},
        )

        # SignedInfo (ya construido)
        signature.append(signed_info_el)

        # SignatureValue: la firma RSA en Base64
        sv = etree.SubElement(signature, ds("SignatureValue"))
        sv.set("Id", f"{sig_id}-sigvalue")
        sv.text = firma_b64

        # KeyInfo: tu certificado X.509
        ki = etree.SubElement(signature, ds("KeyInfo"))
        ki.set("Id", ki_id)
        x509data = etree.SubElement(ki, ds("X509Data"))
        x509cert = etree.SubElement(x509data, ds("X509Certificate"))
        x509cert.text = self.cert.certificado_base64

        # Object: contiene las propiedades XAdES (SignedProperties)
        obj = etree.SubElement(signature, ds("Object"))
        obj.set("Id", obj_id)
        qp = etree.SubElement(obj, xds("QualifyingProperties"))
        qp.set("Target", f"#{sig_id}")
        qp.append(signed_props_el)

        return signature

    def _insertar_firma(
        self, tree: etree._Element, signature_el: etree._Element
    ):
        """Reemplaza el placeholder ds:Signature con la firma real."""
        EXT_NS = "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"

        # Buscar ExtensionContent y limpiar el placeholder
        for content in tree.findall(
            f".//{{{EXT_NS}}}ExtensionContent"
        ):
            for child in list(content):
                content.remove(child)
            content.append(signature_el)
            return

        # Si no hay ExtensionContent, crear la estructura
        extensions = etree.SubElement(tree, ext("UBLExtensions"))
        extension  = etree.SubElement(extensions, ext("UBLExtension"))
        content    = etree.SubElement(extension, ext("ExtensionContent"))
        content.append(signature_el)


# ─────────────────────────────────────────
# GENERADOR DE CERTIFICADO DE PRUEBA
# ─────────────────────────────────────────

def crear_certificado_prueba(
    ruta_salida: str = "certificado_prueba.p12",
    password: str = "prueba123",
    nombre_empresa: str = "Mi Empresa SAS",
    nit: str = "900123456",
) -> None:
    """
    Genera un certificado autofirmado para desarrollo y pruebas locales.
    En producción usarás el .p12 que te da Certicámara o similar.
    """
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.backends import default_backend
    import datetime as dt

    # Generar par de llaves RSA 2048
    llave = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
        backend=default_backend(),
    )

    # Datos del certificado
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "CO"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, nombre_empresa),
        x509.NameAttribute(NameOID.COMMON_NAME, f"NIT:{nit}"),
    ])

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(llave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(dt.datetime.utcnow())
        .not_valid_after(dt.datetime.utcnow() + dt.timedelta(days=365))
        .sign(llave, hashes.SHA256(), default_backend())
    )

    # Empaquetar en .p12
    p12 = pkcs12.serialize_key_and_certificates(
        name=nombre_empresa.encode(),
        key=llave,
        cert=cert,
        cas=None,
        encryption_algorithm=serialization.BestAvailableEncryption(
            password.encode("utf-8")
        ),
    )

    with open(ruta_salida, "wb") as f:
        f.write(p12)

    print(f"Certificado de prueba creado: {ruta_salida}")
    print(f"Password: {password}")


# ─────────────────────────────────────────
# EJEMPLO DE USO COMPLETO
# ─────────────────────────────────────────

if __name__ == "__main__":
    import sys
    import os

    # Agregar carpeta del generador al path
    sys.path.insert(0, os.path.dirname(__file__))

    print("=" * 60)
    print("PASO 1: Crear certificado de prueba")
    print("=" * 60)
    crear_certificado_prueba(
        ruta_salida="certificado_prueba.p12",
        password="prueba123",
        nombre_empresa="Mi Empresa SAS",
        nit="900123456",
    )

    print("\n" + "=" * 60)
    print("PASO 2: Cargar certificado")
    print("=" * 60)
    cert = CertificadoDigital(
        ruta_p12="certificado_prueba.p12",
        password="prueba123",
    )
    print(f"Certificado cargado: {cert.issuer_name}")
    print(f"Serial: {cert.serial_number}")

    print("\n" + "=" * 60)
    print("PASO 3: Cargar XML de factura (sin firma)")
    print("=" * 60)

    # Leer el XML generado por xml_generator.py
    xml_path = "factura_sin_firma.xml"

    # Si no existe, crear uno mínimo de demo
    if not os.path.exists(xml_path):
        from xml_generator import (
            Empresa, ItemFactura, Impuesto,
            Factura, GeneradorXMLFactura, calcular_cufe
        )
        from decimal import Decimal
        from datetime import datetime

        emisor = Empresa(
            nit="900123456", digito_verificacion="7",
            razon_social="Mi Empresa SAS", nombre_comercial="Mi Empresa",
            direccion="Calle 10 # 5-23", ciudad="Cali",
            departamento_codigo="76", correo="fe@empresa.com",
        )
        receptor = Empresa(
            nit="1234567890", digito_verificacion="0",
            razon_social="Juan Pérez", nombre_comercial=None,
            direccion="Cra 15 # 20-30", ciudad="Bogotá",
            departamento_codigo="11", tipo_documento="13",
            regimen="R-99-PN",
        )
        base = Decimal("100000.00")
        iva  = (base * Decimal("0.19")).quantize(Decimal("0.01"))
        item = ItemFactura(
            numero_linea=1, descripcion="Servicio de consultoría",
            cantidad=Decimal("2"), precio_unitario=Decimal("50000.00"),
            impuestos=[Impuesto("01", Decimal("19.00"), base, iva)],
        )
        factura = Factura(
            prefijo="SETP", consecutivo="990000001",
            fecha_emision=datetime(2024, 4, 4, 10, 30, 0),
            emisor=emisor, receptor=receptor, items=[item],
            clave_tecnica="fc8eac422eba16e22ffd8c6f94b3f40a6e38162c",
            ambiente="2",
        )
        xml_bytes = GeneradorXMLFactura().generar(factura)
        with open(xml_path, "wb") as f:
            f.write(xml_bytes)
        print(f"XML de ejemplo creado: {xml_path}")

    with open(xml_path, "rb") as f:
        xml_sin_firma = f.read()
    print(f"XML cargado: {len(xml_sin_firma)} bytes")

    print("\n" + "=" * 60)
    print("PASO 4: Firmar el XML")
    print("=" * 60)
    firmador = FirmadorXAdES(cert)
    xml_firmado = firmador.firmar_xml(xml_sin_firma)

    output_path = "factura_firmada.xml"
    with open(output_path, "wb") as f:
        f.write(xml_firmado)

    print(f"XML firmado guardado: {output_path}")
    print(f"Tamaño: {len(xml_firmado):,} bytes")

    # Verificar que la firma está en el XML
    tree = etree.fromstring(xml_firmado)
    firmas = tree.findall(f".//{{{DS}}}Signature")
    print(f"Bloques ds:Signature encontrados: {len(firmas)}")

    sig_value = tree.find(f".//{{{DS}}}SignatureValue")
    if sig_value is not None and sig_value.text:
        print(f"SignatureValue: {sig_value.text[:40]}...")
        print("\nFIRMA DIGITAL INSERTADA CORRECTAMENTE")
    else:
        print("ERROR: No se encontró SignatureValue")