"""
Prueba rápida del generador de XML
Instalar dependencias: pip install lxml
"""
from decimal import Decimal
from datetime import datetime

# Importar el generador
import sys
sys.path.insert(0, ".")
from xml_generator import (
    Empresa, ItemFactura, Impuesto, Factura,
    GeneradorXMLFactura, calcular_cufe
)

def test_generar_factura():
    emisor = Empresa(
        nit="900123456",
        digito_verificacion="7",
        razon_social="Mi Empresa SAS",
        nombre_comercial="Mi Empresa",
        direccion="Calle 10 # 5-23",
        ciudad="Cali",
        departamento_codigo="76",
        correo="facturacion@miempresa.com",
        telefono="3001234567",
    )

    receptor = Empresa(
        nit="1234567890",
        digito_verificacion="0",
        razon_social="Juan Pérez",
        nombre_comercial=None,
        direccion="Carrera 15 # 20-30",
        ciudad="Bogotá",
        departamento_codigo="11",
        tipo_documento="13",
        regimen="R-99-PN",
        correo="juan@email.com",
    )

    base = Decimal("100000.00")
    iva  = (base * Decimal("0.19")).quantize(Decimal("0.01"))

    item = ItemFactura(
        numero_linea=1,
        descripcion="Servicio de consultoría",
        cantidad=Decimal("2"),
        precio_unitario=Decimal("50000.00"),
        impuestos=[
            Impuesto(codigo="01", porcentaje=Decimal("19.00"), base=base, valor=iva)
        ],
    )

    factura = Factura(
        prefijo="SETP",
        consecutivo="990000001",
        fecha_emision=datetime(2024, 4, 4, 10, 30, 0),
        emisor=emisor,
        receptor=receptor,
        items=[item],
        clave_tecnica="fc8eac422eba16e22ffd8c6f94b3f40a6e38162c",
        ambiente="2",
    )

    cufe = calcular_cufe(factura)
    print(f"CUFE generado: {cufe[:20]}...  ({len(cufe)} chars)")
    assert len(cufe) == 96, f"CUFE debe tener 96 chars, tiene {len(cufe)}"

    xml_bytes = GeneradorXMLFactura().generar(factura)
    assert b"UBL 2.1" in xml_bytes
    assert b"SETP990000001" in xml_bytes
    assert b"119000.00" in xml_bytes  # total con IVA
    print(f"XML generado: {len(xml_bytes)} bytes")
    print(f"Total sin IVA: ${factura.total_sin_iva:,.2f}")
    print(f"Total IVA:     ${factura.total_iva:,.2f}")
    print(f"Total a pagar: ${factura.total_a_pagar:,.2f}")
    print("\nTodo OK")
    return xml_bytes

if __name__ == "__main__":
    xml = test_generar_factura()
    with open("test_output.xml", "wb") as f:
        f.write(xml)
    print("\nArchivo guardado: test_output.xml")