"""
Generador de XML para Factura Electrónica DIAN
Formato: UBL 2.1 - Anexo Técnico v1.9
Resolución DIAN 000165 de 2023
"""

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from lxml import etree


# ─────────────────────────────────────────
# NAMESPACES UBL 2.1 requeridos por la DIAN
# ─────────────────────────────────────────
NS = {
    "xmlns":     "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "xmlns:cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "xmlns:cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "xmlns:ext": "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2",
    "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
}

CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
EXT = "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"


# ─────────────────────────────────────────
# MODELOS DE DATOS
# ─────────────────────────────────────────

@dataclass
class Impuesto:
    codigo: str          # "01"=IVA, "04"=INC, "ZZ"=no aplica
    porcentaje: Decimal  # 19.00, 5.00, 0.00
    base: Decimal        # base gravable
    valor: Decimal       # base * porcentaje / 100


@dataclass
class ItemFactura:
    numero_linea: int
    descripcion: str
    cantidad: Decimal
    precio_unitario: Decimal
    impuestos: list[Impuesto] = field(default_factory=list)
    unidad: str = "EA"   # EA=each, KGM=kilogramo, etc.

    @property
    def subtotal(self) -> Decimal:
        return (self.cantidad * self.precio_unitario).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    @property
    def total_impuestos(self) -> Decimal:
        return sum(i.valor for i in self.impuestos)

    @property
    def total_linea(self) -> Decimal:
        return self.subtotal + self.total_impuestos


@dataclass
class Empresa:
    nit: str                    # sin dígito de verificación
    digito_verificacion: str    # dígito de verificación
    razon_social: str
    nombre_comercial: Optional[str]
    direccion: str
    ciudad: str
    departamento_codigo: str    # "76"=Valle, "11"=Bogotá, etc.
    pais_codigo: str = "CO"
    regimen: str = "O-13"       # O-13=responsable IVA, O-47=no responsable
    tipo_documento: str = "31"  # 31=NIT, 13=cédula
    correo: Optional[str] = None
    telefono: Optional[str] = None


@dataclass
class Factura:
    prefijo: str
    consecutivo: str
    fecha_emision: datetime
    emisor: Empresa
    receptor: Empresa
    items: list[ItemFactura]
    clave_tecnica: str          # entregada por la DIAN al registrar el software
    ambiente: str = "2"         # "1"=producción, "2"=pruebas
    medio_pago: str = "10"      # 10=efectivo, 42=débito, 48=tarjeta crédito
    forma_pago: str = "1"       # 1=contado, 2=crédito
    moneda: str = "COP"
    nota: Optional[str] = None

    @property
    def numero_factura(self) -> str:
        return f"{self.prefijo}{self.consecutivo}"

    @property
    def total_sin_iva(self) -> Decimal:
        return sum(item.subtotal for item in self.items)

    @property
    def total_iva(self) -> Decimal:
        return sum(
            imp.valor
            for item in self.items
            for imp in item.impuestos
            if imp.codigo == "01"
        )

    @property
    def total_inc(self) -> Decimal:
        return sum(
            imp.valor
            for item in self.items
            for imp in item.impuestos
            if imp.codigo == "04"
        )

    @property
    def total_a_pagar(self) -> Decimal:
        return self.total_sin_iva + self.total_iva + self.total_inc


# ─────────────────────────────────────────
# CÁLCULO DEL CUFE (SHA384)
# ─────────────────────────────────────────

def calcular_cufe(factura: Factura) -> str:
    """
    Calcula el Código Único de Factura Electrónica (CUFE).
    Fórmula: SHA384(NumFac + FecFac + HorFac + ValFac + CodImp1 + ValImp1
                    + CodImp2 + ValImp2 + CodImp3 + ValImp3 + ValTot
                    + NitOFE + NumAdq + ClTec)
    """
    fmt_decimal = lambda v: f"{v:.2f}"

    cadena = (
        factura.numero_factura
        + factura.fecha_emision.strftime("%Y-%m-%d")
        + factura.fecha_emision.strftime("%H:%M:%S")
        + fmt_decimal(factura.total_sin_iva)
        + "01"                              # código IVA
        + fmt_decimal(factura.total_iva)
        + "04"                              # código INC
        + fmt_decimal(factura.total_inc)
        + "ZZ"                              # otro impuesto
        + "0.00"
        + fmt_decimal(factura.total_a_pagar)
        + factura.emisor.nit
        + factura.receptor.nit
        + factura.clave_tecnica
    )

    return hashlib.sha384(cadena.encode("utf-8")).hexdigest()


# ─────────────────────────────────────────
# HELPERS PARA CONSTRUCCIÓN DEL XML
# ─────────────────────────────────────────

def cbc(tag: str) -> str:
    return f"{{{CBC}}}{tag}"

def cac(tag: str) -> str:
    return f"{{{CAC}}}{tag}"

def ext(tag: str) -> str:
    return f"{{{EXT}}}{tag}"

def sub(parent, tag_fn, tag: str, text: str, **attribs) -> etree._Element:
    """Crea un sub-elemento con texto y atributos opcionales."""
    el = etree.SubElement(parent, tag_fn(tag), **attribs)
    el.text = text
    return el


# ─────────────────────────────────────────
# GENERADOR PRINCIPAL
# ─────────────────────────────────────────

class GeneradorXMLFactura:

    def generar(self, factura: Factura) -> bytes:
        """Genera el XML completo de la factura y retorna bytes UTF-8."""
        cufe = calcular_cufe(factura)

        root = etree.Element(
            "Invoice",
            nsmap={
                None:  "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
                "cac": CAC,
                "cbc": CBC,
                "ext": EXT,
            }
        )

        self._cabecera(root, factura, cufe)
        self._extension_firma(root)          # placeholder para la firma digital
        self._emisor(root, factura.emisor)
        self._receptor(root, factura.receptor)
        self._pago(root, factura)
        self._impuestos_totales(root, factura)
        self._totales(root, factura)
        self._items(root, factura.items)

        return etree.tostring(
            root,
            pretty_print=True,
            xml_declaration=True,
            encoding="UTF-8",
        )

    # ── Sección 1: Cabecera ──────────────────

    def _cabecera(self, root, factura: Factura, cufe: str):
        sub(root, cbc, "UBLVersionID", "UBL 2.1")
        sub(root, cbc, "CustomizationID", "10")
        sub(root, cbc, "ProfileID", "DIAN 2.1")
        sub(root, cbc, "ProfileExecutionID", factura.ambiente)
        sub(root, cbc, "ID", factura.numero_factura)
        sub(root, cbc, "UUID", cufe,
            schemeID=factura.ambiente, schemeName="CUFE-SHA384")
        sub(root, cbc, "IssueDate", factura.fecha_emision.strftime("%Y-%m-%d"))
        sub(root, cbc, "IssueTime",
            factura.fecha_emision.strftime("%H:%M:%S") + "-05:00")
        sub(root, cbc, "InvoiceTypeCode",
            "01",  # 01=factura venta nacional
            listAgencyID="195", listSchemeURI="http://www.dian.gov.co")
        if factura.nota:
            sub(root, cbc, "Note", factura.nota)
        sub(root, cbc, "DocumentCurrencyCode", factura.moneda)
        sub(root, cbc, "LineCountNumeric", str(len(factura.items)))

    # ── Sección 2: Extensión (firma) ─────────

    def _extension_firma(self, root):
        """
        Placeholder donde va la firma XAdES-EPES.
        En producción este bloque se rellena DESPUÉS de firmar el XML.
        """
        DS = "http://www.w3.org/2000/09/xmldsig#"
        extensions = etree.SubElement(root, ext("UBLExtensions"))
        extension = etree.SubElement(extensions, ext("UBLExtension"))
        content = etree.SubElement(extension, ext("ExtensionContent"))
        # La firma digital se inyecta aquí por el módulo de firma
        etree.SubElement(
            content,
            f"{{{DS}}}Signature",
            attrib={"Id": "xmldsig-placeholder"},
            nsmap={"ds": DS},
        )

    # ── Sección 3: Emisor ────────────────────

    def _emisor(self, root, empresa: Empresa):
        supplier = etree.SubElement(root, cac("AccountingSupplierParty"))
        sub(supplier, cbc, "AdditionalAccountID", "1")  # 1=persona jurídica
        party = etree.SubElement(supplier, cac("Party"))
        self._datos_parte(party, empresa, es_emisor=True)

    # ── Sección 4: Receptor ──────────────────

    def _receptor(self, root, empresa: Empresa):
        customer = etree.SubElement(root, cac("AccountingCustomerParty"))
        sub(customer, cbc, "AdditionalAccountID", "1")
        party = etree.SubElement(customer, cac("Party"))
        self._datos_parte(party, empresa, es_emisor=False)

    def _datos_parte(self, party, empresa: Empresa, es_emisor: bool):
        # Nombre comercial
        if empresa.nombre_comercial:
            name_el = etree.SubElement(party, cac("PartyName"))
            sub(name_el, cbc, "Name", empresa.nombre_comercial)

        # Dirección física
        location = etree.SubElement(party, cac("PhysicalLocation"))
        address = etree.SubElement(location, cac("Address"))
        sub(address, cbc, "CityName", empresa.ciudad)
        sub(address, cbc, "CountrySubentityCode", empresa.departamento_codigo)
        addr_line = etree.SubElement(address, cac("AddressLine"))
        sub(addr_line, cbc, "Line", empresa.direccion)
        country = etree.SubElement(address, cac("Country"))
        sub(country, cbc, "IdentificationCode", empresa.pais_codigo)

        # Información tributaria
        tax_scheme = etree.SubElement(party, cac("PartyTaxScheme"))
        sub(tax_scheme, cbc, "RegistrationName", empresa.razon_social)
        sub(tax_scheme, cbc, "CompanyID", empresa.nit,
            schemeID=empresa.digito_verificacion,
            schemeName="31",
            schemeAgencyID="195",
            schemeAgencyName="CO, DIAN (Dirección de Impuestos y Aduanas Nacionales)")
        sub(tax_scheme, cbc, "TaxLevelCode", empresa.regimen, listName="48")
        scheme = etree.SubElement(tax_scheme, cac("TaxScheme"))
        sub(scheme, cbc, "ID", "01")
        sub(scheme, cbc, "Name", "IVA")

        # Razón social
        legal = etree.SubElement(party, cac("PartyLegalEntity"))
        sub(legal, cbc, "RegistrationName", empresa.razon_social)
        sub(legal, cbc, "CompanyID", empresa.nit,
            schemeID=empresa.digito_verificacion,
            schemeName="31",
            schemeAgencyID="195")

        # Contacto
        if empresa.correo or empresa.telefono:
            contact = etree.SubElement(party, cac("Contact"))
            if empresa.telefono:
                sub(contact, cbc, "Telephone", empresa.telefono)
            if empresa.correo:
                sub(contact, cbc, "ElectronicMail", empresa.correo)

    # ── Sección 5: Pago ──────────────────────

    def _pago(self, root, factura: Factura):
        payment = etree.SubElement(root, cac("PaymentMeans"))
        sub(payment, cbc, "ID", factura.medio_pago)
        sub(payment, cbc, "PaymentMeansCode", factura.forma_pago)
        sub(payment, cbc, "PaymentDueDate",
            factura.fecha_emision.strftime("%Y-%m-%d"))

    # ── Sección 6: Impuestos totales ─────────

    def _impuestos_totales(self, root, factura: Factura):
        # Agrupar impuestos por código
        impuestos_agrupados: dict[str, Decimal] = {}
        bases_agrupadas: dict[str, Decimal] = {}

        for item in factura.items:
            for imp in item.impuestos:
                impuestos_agrupados[imp.codigo] = (
                    impuestos_agrupados.get(imp.codigo, Decimal("0"))
                    + imp.valor
                )
                bases_agrupadas[imp.codigo] = (
                    bases_agrupadas.get(imp.codigo, Decimal("0"))
                    + imp.base
                )

        for codigo, total_imp in impuestos_agrupados.items():
            tax_total = etree.SubElement(root, cac("TaxTotal"))
            sub(tax_total, cbc, "TaxAmount", f"{total_imp:.2f}",
                currencyID=factura.moneda)
            subtotal = etree.SubElement(tax_total, cac("TaxSubtotal"))
            sub(subtotal, cbc, "TaxableAmount",
                f"{bases_agrupadas[codigo]:.2f}", currencyID=factura.moneda)
            sub(subtotal, cbc, "TaxAmount", f"{total_imp:.2f}",
                currencyID=factura.moneda)
            category = etree.SubElement(subtotal, cac("TaxCategory"))
            base = bases_agrupadas[codigo]
            porcentaje = ((total_imp / base * 100).quantize(Decimal("0.01"))
                          if base else Decimal("0"))
            sub(category, cbc, "Percent", f"{porcentaje:.2f}")
            scheme = etree.SubElement(category, cac("TaxScheme"))
            sub(scheme, cbc, "ID", codigo)
            nombres = {"01": "IVA", "04": "INC", "ZZ": "No aplica"}
            sub(scheme, cbc, "Name", nombres.get(codigo, codigo))

    # ── Sección 7: Totales monetarios ────────

    def _totales(self, root, factura: Factura):
        totals = etree.SubElement(root, cac("LegalMonetaryTotal"))
        cur = factura.moneda
        sub(totals, cbc, "LineExtensionAmount",
            f"{factura.total_sin_iva:.2f}", currencyID=cur)
        sub(totals, cbc, "TaxExclusiveAmount",
            f"{factura.total_sin_iva:.2f}", currencyID=cur)
        sub(totals, cbc, "TaxInclusiveAmount",
            f"{factura.total_a_pagar:.2f}", currencyID=cur)
        sub(totals, cbc, "PayableAmount",
            f"{factura.total_a_pagar:.2f}", currencyID=cur)

    # ── Sección 8: Líneas / ítems ────────────

    def _items(self, root, items: list[ItemFactura]):
        for item in items:
            line = etree.SubElement(root, cac("InvoiceLine"))
            sub(line, cbc, "ID", str(item.numero_linea))
            sub(line, cbc, "InvoicedQuantity",
                f"{item.cantidad:.2f}", unitCode=item.unidad)
            sub(line, cbc, "LineExtensionAmount",
                f"{item.subtotal:.2f}", currencyID="COP")

            # Impuestos de la línea
            for imp in item.impuestos:
                tax_total = etree.SubElement(line, cac("TaxTotal"))
                sub(tax_total, cbc, "TaxAmount",
                    f"{imp.valor:.2f}", currencyID="COP")
                subtotal = etree.SubElement(tax_total, cac("TaxSubtotal"))
                sub(subtotal, cbc, "TaxableAmount",
                    f"{imp.base:.2f}", currencyID="COP")
                sub(subtotal, cbc, "TaxAmount",
                    f"{imp.valor:.2f}", currencyID="COP")
                category = etree.SubElement(subtotal, cac("TaxCategory"))
                sub(category, cbc, "Percent", f"{imp.porcentaje:.2f}")
                scheme = etree.SubElement(category, cac("TaxScheme"))
                sub(scheme, cbc, "ID", imp.codigo)

            # Descripción del producto
            item_el = etree.SubElement(line, cac("Item"))
            sub(item_el, cbc, "Description", item.descripcion)

            # Precio unitario
            price = etree.SubElement(line, cac("Price"))
            sub(price, cbc, "PriceAmount",
                f"{item.precio_unitario:.2f}", currencyID="COP")


# ─────────────────────────────────────────
# EJEMPLO DE USO
# ─────────────────────────────────────────

if __name__ == "__main__":
    from decimal import Decimal

    # Datos de tu empresa (emisor)
    mi_empresa = Empresa(
        nit="900123456",
        digito_verificacion="7",
        razon_social="Mi Empresa SAS",
        nombre_comercial="Mi Empresa",
        direccion="Calle 10 # 5-23",
        ciudad="Cali",
        departamento_codigo="76",
        regimen="O-13",
        correo="facturacion@miempresa.com",
        telefono="3001234567",
    )

    # Datos del cliente (receptor)
    cliente = Empresa(
        nit="1234567890",
        digito_verificacion="0",
        razon_social="Juan Pérez",
        nombre_comercial=None,
        direccion="Carrera 15 # 20-30",
        ciudad="Bogotá",
        departamento_codigo="11",
        tipo_documento="13",  # cédula
        regimen="R-99-PN",
        correo="juan@email.com",
    )

    # Ítem con IVA del 19%
    base = Decimal("100000.00")
    iva = (base * Decimal("0.19")).quantize(Decimal("0.01"))

    item1 = ItemFactura(
        numero_linea=1,
        descripcion="Servicio de consultoría tecnológica",
        cantidad=Decimal("2"),
        precio_unitario=Decimal("50000.00"),
        impuestos=[
            Impuesto(
                codigo="01",
                porcentaje=Decimal("19.00"),
                base=base,
                valor=iva,
            )
        ],
    )

    factura = Factura(
        prefijo="SETP",
        consecutivo="990000001",
        fecha_emision=datetime(2024, 4, 4, 10, 30, 0),
        emisor=mi_empresa,
        receptor=cliente,
        items=[item1],
        clave_tecnica="fc8eac422eba16e22ffd8c6f94b3f40a6e38162c",  # la da la DIAN
        ambiente="2",  # pruebas
        nota="Factura de prueba",
    )

    generador = GeneradorXMLFactura()
    xml_bytes = generador.generar(factura)

    # Guardar en archivo
    with open("factura_SETP990000001.xml", "wb") as f:
        f.write(xml_bytes)

    print("XML generado correctamente.")
    print(f"CUFE: {calcular_cufe(factura)}")
    print(f"Total sin IVA: ${factura.total_sin_iva:,.2f}")
    print(f"Total IVA:     ${factura.total_iva:,.2f}")
    print(f"Total a pagar: ${factura.total_a_pagar:,.2f}")
    print("\nXML:")
    print(xml_bytes.decode("utf-8"))