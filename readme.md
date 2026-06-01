# Sistema de Facturación Electrónica DIAN
### Python + FastAPI + UBL 2.1 — Documentación técnica completa

---

## Tabla de contenidos

1. [Visión general](#1-visión-general)
2. [Contexto regulatorio](#2-contexto-regulatorio)
3. [Arquitectura del sistema](#3-arquitectura-del-sistema)
4. [Stack tecnológico](#4-stack-tecnológico)
5. [Estructura del proyecto](#5-estructura-del-proyecto)
6. [Módulo 1 — Generador de XML (`xml_generator.py`)](#6-módulo-1--generador-de-xml-xml_generatorpy)
7. [Módulo 2 — Firma digital XAdES-EPES (`firma_dian.py`)](#7-módulo-2--firma-digital-xades-epes-firma_dianpy)
8. [Módulo 3 — API REST (`main.py`)](#8-módulo-3--api-rest-mainpy)
9. [Flujo completo de una factura](#9-flujo-completo-de-una-factura)
10. [Estructura del XML UBL 2.1](#10-estructura-del-xml-ubl-21)
11. [Cálculo del CUFE](#11-cálculo-del-cufe)
12. [Configuración e instalación](#12-configuración-e-instalación)
13. [Endpoints de la API](#13-endpoints-de-la-api)
14. [Ejemplos de uso](#14-ejemplos-de-uso)
15. [Proceso de habilitación ante la DIAN](#15-proceso-de-habilitación-ante-la-dian)
16. [Pasos siguientes](#16-pasos-siguientes)

---

## 1. Visión general

Este sistema implementa un **software de facturación electrónica propio** habilitable ante la DIAN, conforme a la **Resolución 000165 de 2023** y el **Anexo Técnico de Factura Electrónica v1.9**.

El sistema recibe los datos de una factura por API REST, genera el XML en formato UBL 2.1, lo firma digitalmente con XAdES-EPES y lo transmite al servicio de validación previa de la DIAN.

```
Cliente (frontend / ERP)
        │
        │  POST /facturas  (JSON)
        ▼
┌─────────────────────┐
│   API FastAPI        │
│   main.py            │
└────────┬────────────┘
         │
    ┌────▼────┐     ┌──────────────┐     ┌──────────────────┐
    │ Genera  │────▶│  Firma       │────▶│  Envía a DIAN    │
    │ XML UBL │     │  XAdES-EPES  │     │  (SOAP / REST)   │
    └─────────┘     └──────────────┘     └──────────────────┘
  xml_generator.py    firma_dian.py       envio_soap.py (*)
```

> (*) El módulo de envío SOAP real está preparado como paso siguiente.

---

## 2. Contexto regulatorio

| Norma | Descripción |
|-------|-------------|
| Resolución DIAN 000165 / 2023 | Marco principal del sistema de facturación electrónica |
| Resolución DIAN 000202 / 2025 | Última modificación vigente (aplica en 2026) |
| Anexo Técnico FE v1.9 | Especificaciones técnicas del XML, validaciones, CUFE |
| Decreto 358 / 2020 | Requisitos generales factura electrónica |
| Concepto DIAN 013246 / 2025 | Aclara requisitos de software propio vs adquirido |

### Tipos de documentos soportados por el sistema UBL

| Documento UBL | Descripción |
|---------------|-------------|
| `Invoice` | Factura electrónica de venta |
| `CreditNote` | Nota crédito electrónica |
| `DebitNote` | Nota débito electrónica |
| `ApplicationResponse` | Respuesta de la DIAN (validado / rechazado) |
| `AttachedDocument` | Contenedor electrónico para envío |

---

## 3. Arquitectura del sistema

### Flujo de datos

```
                      ┌─────────────────────────────────────┐
                      │         EMPRESA EMISORA              │
                      │  (configuración fija en main.py)     │
                      │  NIT · Razón social · Dirección      │
                      │  Certificado digital · Clave técnica │
                      └─────────────────┬───────────────────┘
                                        │
POST /facturas ──────────────────────────▼
{                               ┌───────────────┐
  receptor: {...}               │  Validación   │
  items: [...]          ──────▶ │  Pydantic     │
  forma_pago: "1"               └───────┬───────┘
}                                       │
                                        ▼
                               ┌───────────────────┐
                               │  xml_generator.py  │
                               │                   │
                               │  • Dataclasses    │
                               │  • Cálculo CUFE   │
                               │  • XML UBL 2.1    │
                               └────────┬──────────┘
                                        │  XML sin firma (bytes)
                                        ▼
                               ┌───────────────────┐
                               │   firma_dian.py    │
                               │                   │
                               │  • C14N del XML   │
                               │  • SHA256 digest  │
                               │  • RSA-SHA256     │
                               │  • XAdES-EPES     │
                               └────────┬──────────┘
                                        │  XML firmado (bytes)
                                        ▼
                               ┌───────────────────┐
                               │   DIAN (SOAP)      │
                               │  WS validación    │
                               │  previa           │
                               └────────┬──────────┘
                                        │  ApplicationResponse
                                        ▼
                               ┌───────────────────┐
                               │  Respuesta JSON   │
                               │  al cliente       │
                               │                   │
                               │  numero_factura   │
                               │  cufe             │
                               │  estado_dian      │
                               │  totales          │
                               └───────────────────┘
```

---

## 4. Stack tecnológico

| Componente | Tecnología | Uso |
|-----------|-----------|-----|
| Framework API | `FastAPI` | Endpoints REST, validación, docs automáticas |
| Validación datos | `Pydantic v2` | Schemas de entrada y salida |
| XML UBL 2.1 | `lxml` | Generación y manipulación de XML |
| Firma digital | `cryptography` | RSA, X.509, PKCS#12 |
| Hash CUFE | `hashlib` (stdlib) | SHA384 nativo de Python |
| Cliente HTTP | `httpx` | Envío asíncrono a la DIAN |
| Servidor | `uvicorn` | ASGI server para FastAPI |
| Aritmética | `decimal` (stdlib) | Precisión en cálculos de dinero |

**Instalación de dependencias:**

```bash
pip install fastapi uvicorn httpx lxml cryptography pydantic[email]
```

---

## 5. Estructura del proyecto

```
factura/
├── main.py              # API FastAPI — endpoints y orquestación
├── xml_generator.py     # Generador de XML UBL 2.1
├── firma_dian.py        # Firma digital XAdES-EPES
├── certificado_prueba.p12  # Generado automáticamente en dev
├── requirements.txt
└── DOCUMENTACION.md
```

### `requirements.txt`

```txt
fastapi>=0.110.0
uvicorn>=0.29.0
httpx>=0.27.0
lxml>=5.0.0
cryptography>=42.0.0
pydantic[email]>=2.6.0
```

---

## 6. Módulo 1 — Generador de XML (`xml_generator.py`)

### Modelos de datos (dataclasses)

#### `Empresa`

Representa tanto al emisor (tu empresa) como al receptor (el cliente).

```python
@dataclass
class Empresa:
    nit: str                    # NIT sin dígito de verificación
    digito_verificacion: str    # Dígito de verificación
    razon_social: str
    nombre_comercial: Optional[str]
    direccion: str
    ciudad: str
    departamento_codigo: str    # "76"=Valle, "11"=Bogotá, etc.
    pais_codigo: str = "CO"
    regimen: str = "O-13"       # O-13=responsable IVA
    tipo_documento: str = "31"  # 31=NIT, 13=cédula
    correo: Optional[str] = None
    telefono: Optional[str] = None
```

#### `Impuesto`

```python
@dataclass
class Impuesto:
    codigo: str          # "01"=IVA, "04"=INC, "ZZ"=no aplica
    porcentaje: Decimal  # 19.00, 5.00, 0.00
    base: Decimal        # Base gravable
    valor: Decimal       # base × porcentaje / 100
```

#### `ItemFactura`

```python
@dataclass
class ItemFactura:
    numero_linea: int
    descripcion: str
    cantidad: Decimal
    precio_unitario: Decimal
    impuestos: list[Impuesto]
    unidad: str = "EA"   # EA=each, KGM=kilogramo, etc.

    # Propiedades calculadas automáticamente
    @property
    def subtotal(self) -> Decimal: ...    # cantidad × precio_unitario
    @property
    def total_impuestos(self) -> Decimal: ...
    @property
    def total_linea(self) -> Decimal: ...
```

#### `Factura`

```python
@dataclass
class Factura:
    prefijo: str            # "SETP" — autorizado por DIAN en MUISCA
    consecutivo: str        # Número consecutivo
    fecha_emision: datetime
    emisor: Empresa
    receptor: Empresa
    items: list[ItemFactura]
    clave_tecnica: str      # Entregada por la DIAN al registrar el software
    ambiente: str = "2"     # "1"=producción, "2"=pruebas
    medio_pago: str = "10"  # 10=efectivo, 42=débito, 48=tarjeta
    forma_pago: str = "1"   # 1=contado, 2=crédito
    moneda: str = "COP"
    nota: Optional[str] = None
```

### Clase `GeneradorXMLFactura`

Construye el árbol XML con `lxml.etree` siguiendo exactamente la estructura del Anexo Técnico v1.9.

```python
generador = GeneradorXMLFactura()
xml_bytes = generador.generar(factura)  # → bytes UTF-8
```

Internamente construye 8 secciones:

| Sección | Método | Contenido |
|---------|--------|-----------|
| 1 | `_cabecera()` | UBLVersionID, ID, UUID/CUFE, fechas, tipo |
| 2 | `_extension_firma()` | Placeholder `ds:Signature` para la firma |
| 3 | `_emisor()` | NIT, razón social, dirección, régimen |
| 4 | `_receptor()` | Datos del cliente |
| 5 | `_pago()` | Forma y medio de pago, fecha vencimiento |
| 6 | `_impuestos_totales()` | IVA e INC agrupados por código |
| 7 | `_totales()` | `LegalMonetaryTotal` con subtotal y total a pagar |
| 8 | `_items()` | Una `InvoiceLine` por cada ítem |

---

## 7. Módulo 2 — Firma digital XAdES-EPES (`firma_dian.py`)

### ¿Qué es XAdES-EPES?

**XAdES** (XML Advanced Electronic Signatures) es el estándar europeo ETSI para firmas digitales en XML. La DIAN exige la variante **XAdES-EPES**, que agrega información sobre la **política de firma** — en este caso el PDF de política publicado por la DIAN.

### Clase `CertificadoDigital`

Carga un archivo `.p12` / `.pfx` (el que compras a Certicámara, GSE, etc.):

```python
cert = CertificadoDigital(
    ruta_p12="mi_certificado.p12",
    password="mi_password",
)

cert.certificado_base64  # → X.509 en Base64 (va en el XML)
cert.serial_number       # → número serial del certificado
cert.issuer_name         # → nombre de la CA emisora
cert.firmar(datos)       # → firma RSA-SHA256 en bytes
```

### Clase `FirmadorXAdES`

Implementa el proceso completo de firma en 6 pasos:

```
Paso 1: Clonar XML y remover placeholder ds:Signature
        → XML limpio para calcular el digest del documento

Paso 2: Construir SignedProperties (XAdES)
        → Timestamp, hash del certificado, política de firma DIAN
        → Canonicalizar (C14N) → SHA256 → digest_sp

Paso 3: Construir SignedInfo
        → Reference 0: digest del documento XML completo
        → Reference 1: digest de las SignedProperties
        → Algoritmos: C14N exclusivo + RSA-SHA256

Paso 4: Canonicalizar SignedInfo → lo que se firma con RSA
        → cert.firmar(c14n_signed_info) → firma_bytes
        → base64(firma_bytes) → SignatureValue

Paso 5: Ensamblar ds:Signature completo
        → SignedInfo + SignatureValue + KeyInfo + QualifyingProperties

Paso 6: Insertar ds:Signature en el XML original
        → Reemplaza el placeholder en ExtensionContent
```

```python
firmador = FirmadorXAdES(cert)
xml_firmado = firmador.firmar_xml(xml_sin_firma)  # → bytes
```

### Canonicalización C14N

Antes de calcular cualquier hash, el XML se **canonicaliza** (C14N exclusivo sin comentarios). Esto normaliza espacios, atributos y encoding para garantizar que el hash sea reproducible independientemente del sistema donde se genere.

```python
def canonicalizar(elemento: etree._Element) -> bytes:
    # Usa lxml write_c14n con exclusive=True
    ...
```

### Certificado de prueba

Para desarrollo, el módulo incluye un generador de certificados autofirmados:

```python
crear_certificado_prueba(
    ruta_salida="certificado_prueba.p12",
    password="prueba123",
    nombre_empresa="Mi Empresa SAS",
    nit="900123456",
)
```

> En producción se reemplaza por el `.p12` comprado a una **Entidad Certificadora Digital (ECD)** autorizada por la **ONAC** (como Certicámara o GSE).

---

## 8. Módulo 3 — API REST (`main.py`)

### Configuración fija del emisor

Los datos de la empresa emisora se configuran una sola vez como constantes — no se reciben en cada petición:

```python
EMPRESA_EMISORA = Empresa(
    nit="900123456",
    digito_verificacion="7",
    razon_social="Mi Empresa SAS",
    ...
)

CONFIG_DIAN = {
    "ambiente": "2",           # "1"=producción, "2"=pruebas
    "clave_tecnica": "fc8e...", # La da la DIAN al registrar el software
    "url_dian": "https://vpfe-hab.dian.gov.co/...",
    "prefijo": "SETP",
}
```

### Schemas Pydantic

#### `FacturaRequest` — lo que recibe el `POST /facturas`

```json
{
  "receptor": {
    "tipo_documento": "13",
    "numero_documento": "1234567890",
    "nombre": "Juan Pérez",
    "correo": "juan@email.com",
    "ciudad": "Cali",
    "departamento_codigo": "76"
  },
  "items": [
    {
      "descripcion": "Servicio de consultoría",
      "cantidad": 2,
      "precio_unitario": 50000,
      "impuesto": {
        "codigo": "01",
        "porcentaje": 19
      }
    }
  ],
  "forma_pago": "1",
  "medio_pago": "10",
  "nota": "Gracias por su compra"
}
```

#### `FacturaResponse` — lo que retorna el endpoint

```json
{
  "numero_factura": "SETP990000001",
  "cufe": "a19c5c4884cfe6f9b2b4ee747be9d441...",
  "fecha_emision": "2024-04-04T10:30:00",
  "estado_dian": "VALIDADA",
  "mensaje_dian": "Documento validado exitosamente por la DIAN",
  "totales": {
    "subtotal": "100,000.00",
    "total_iva": "19,000.00",
    "total_a_pagar": "119,000.00",
    "moneda": "COP"
  },
  "xml_bytes": 9967
}
```

### Códigos de tipo de documento receptor

| Código | Documento |
|--------|-----------|
| `13` | Cédula de ciudadanía |
| `31` | NIT |
| `22` | Cédula de extranjería |
| `41` | Pasaporte |
| `42` | Documento de identificación extranjero |
| `50` | NIT de otro país |
| `91` | NUIP |

### Códigos de impuesto

| Código | Impuesto | Porcentajes válidos |
|--------|----------|---------------------|
| `01` | IVA | 0%, 5%, 19% |
| `04` | INC (Impuesto Nacional al Consumo) | Según tarifa |
| `ZZ` | No aplica | 0% |

### Códigos de medio de pago

| Código | Medio |
|--------|-------|
| `10` | Efectivo |
| `42` | Débito bancario |
| `48` | Tarjeta de crédito |
| `20` | Cheque |
| `71` | PSE / transferencia |

---

## 9. Flujo completo de una factura

Cada vez que llega un `POST /facturas`, el sistema ejecuta este flujo en orden:

```
1. Validación Pydantic
   └── Verifica tipos, rangos, valores permitidos

2. Construir receptor (Empresa)
   └── Mapea ReceptorRequest → dataclass Empresa

3. Calcular impuestos por ítem
   └── base = cantidad × precio_unitario
   └── valor_iva = base × porcentaje / 100

4. Construir objeto Factura
   └── Asigna consecutivo automático
   └── Fecha y hora actual

5. Calcular CUFE
   └── SHA384(NumFac + FecFac + HorFac + valores + NITs + clave_tecnica)

6. Generar XML UBL 2.1
   └── lxml construye el árbol con namespaces correctos
   └── Incluye placeholder ds:Signature vacío

7. Firmar XML XAdES-EPES
   └── C14N del XML → SHA256 → digest_doc
   └── Construir SignedProperties → C14N → SHA256 → digest_sp
   └── Construir SignedInfo con ambos digests
   └── RSA-SHA256(C14N(SignedInfo)) → SignatureValue
   └── Insertar ds:Signature completo en el XML

8. Enviar a la DIAN (SOAP)
   └── XML firmado dentro de AttachedDocument
   └── POST al WS de validación previa

9. Parsear ApplicationResponse
   └── codigo "00" → VALIDADA
   └── codigo "99" → RECHAZADA + motivo

10. Retornar JSON al cliente
    └── numero_factura, cufe, estado, totales
```

---

## 10. Estructura del XML UBL 2.1

El XML generado sigue exactamente la estructura del Anexo Técnico v1.9. Sus secciones principales:

```xml
<?xml version='1.0' encoding='UTF-8'?>
<Invoice xmlns="urn:oasis:names:...Invoice-2"
         xmlns:cac="urn:oasis:names:...CommonAggregateComponents-2"
         xmlns:cbc="urn:oasis:names:...CommonBasicComponents-2"
         xmlns:ext="urn:oasis:names:...CommonExtensionComponents-2">

  <!-- 1. CABECERA -->
  <cbc:UBLVersionID>UBL 2.1</cbc:UBLVersionID>
  <cbc:ProfileExecutionID>2</cbc:ProfileExecutionID>  <!-- 1=prod, 2=pruebas -->
  <cbc:ID>SETP990000001</cbc:ID>
  <cbc:UUID schemeID="2" schemeName="CUFE-SHA384">
    a19c5c4884cfe6f9...  <!-- 96 caracteres hex -->
  </cbc:UUID>
  <cbc:IssueDate>2024-04-04</cbc:IssueDate>
  <cbc:IssueTime>10:30:00-05:00</cbc:IssueTime>
  <cbc:InvoiceTypeCode>01</cbc:InvoiceTypeCode>  <!-- 01=venta nacional -->
  <cbc:DocumentCurrencyCode>COP</cbc:DocumentCurrencyCode>

  <!-- 2. FIRMA DIGITAL (XAdES-EPES) -->
  <ext:UBLExtensions>
    <ext:UBLExtension>
      <ext:ExtensionContent>
        <ds:Signature Id="xmldsig-...">
          <ds:SignedInfo>...</ds:SignedInfo>
          <ds:SignatureValue>ABC123...</ds:SignatureValue>
          <ds:KeyInfo>
            <ds:X509Data>
              <ds:X509Certificate>MIIFz...</ds:X509Certificate>
            </ds:X509Data>
          </ds:KeyInfo>
          <ds:Object>
            <xades:QualifyingProperties>
              <xades:SignedProperties>...</xades:SignedProperties>
            </xades:QualifyingProperties>
          </ds:Object>
        </ds:Signature>
      </ext:ExtensionContent>
    </ext:UBLExtension>
  </ext:UBLExtensions>

  <!-- 3. EMISOR -->
  <cac:AccountingSupplierParty>
    <cac:Party>
      <cac:PartyTaxScheme>
        <cbc:CompanyID schemeID="7">900123456</cbc:CompanyID>
        <cbc:TaxLevelCode listName="48">O-13</cbc:TaxLevelCode>
      </cac:PartyTaxScheme>
    </cac:Party>
  </cac:AccountingSupplierParty>

  <!-- 4. RECEPTOR -->
  <cac:AccountingCustomerParty>...</cac:AccountingCustomerParty>

  <!-- 5. PAGO -->
  <cac:PaymentMeans>
    <cbc:PaymentMeansCode>10</cbc:PaymentMeansCode>  <!-- efectivo -->
  </cac:PaymentMeans>

  <!-- 6. IMPUESTOS TOTALES -->
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="COP">19000.00</cbc:TaxAmount>
  </cac:TaxTotal>

  <!-- 7. TOTALES MONETARIOS -->
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="COP">100000.00</cbc:LineExtensionAmount>
    <cbc:TaxExclusiveAmount  currencyID="COP">100000.00</cbc:TaxExclusiveAmount>
    <cbc:TaxInclusiveAmount  currencyID="COP">119000.00</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount       currencyID="COP">119000.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>

  <!-- 8. LÍNEAS / ÍTEMS (una por producto/servicio) -->
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="EA">2</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="COP">100000.00</cbc:LineExtensionAmount>
    <cac:TaxTotal>
      <cbc:TaxAmount currencyID="COP">19000.00</cbc:TaxAmount>
    </cac:TaxTotal>
    <cac:Item>
      <cbc:Description>Servicio de consultoría</cbc:Description>
    </cac:Item>
    <cac:Price>
      <cbc:PriceAmount currencyID="COP">50000.00</cbc:PriceAmount>
    </cac:Price>
  </cac:InvoiceLine>

</Invoice>
```

---

## 11. Cálculo del CUFE

El **Código Único de Factura Electrónica** es un hash SHA384 que identifica inequívocamente cada factura.

### Fórmula

```
CUFE = SHA384(
    NumFac   +  -- número de factura: "SETP990000001"
    FecFac   +  -- fecha: "2024-04-04"
    HorFac   +  -- hora: "10:30:00"
    ValFac   +  -- subtotal sin impuestos: "100000.00"
    CodImp1  +  -- código IVA: "01"
    ValImp1  +  -- valor IVA: "19000.00"
    CodImp2  +  -- código INC: "04"
    ValImp2  +  -- valor INC: "0.00"
    CodImp3  +  -- otro impuesto: "ZZ"
    ValImp3  +  -- valor: "0.00"
    ValTot   +  -- total a pagar: "119000.00"
    NitOFE   +  -- NIT emisor: "900123456"
    NumAdq   +  -- documento receptor: "1234567890"
    ClTec       -- clave técnica DIAN: "fc8eac422eba..."
)
```

### Implementación Python

```python
import hashlib

def calcular_cufe(factura: Factura) -> str:
    fmt = lambda v: f"{v:.2f}"
    cadena = (
        factura.numero_factura
        + factura.fecha_emision.strftime("%Y-%m-%d")
        + factura.fecha_emision.strftime("%H:%M:%S")
        + fmt(factura.total_sin_iva)
        + "01" + fmt(factura.total_iva)
        + "04" + fmt(factura.total_inc)
        + "ZZ" + "0.00"
        + fmt(factura.total_a_pagar)
        + factura.emisor.nit
        + factura.receptor.nit
        + factura.clave_tecnica
    )
    return hashlib.sha384(cadena.encode("utf-8")).hexdigest()
    # Resultado: string hexadecimal de 96 caracteres
```

> La clave técnica la entrega la DIAN en el portal de habilitación al registrar el software.

---

## 12. Configuración e instalación

### Requisitos del sistema

- Python 3.11 o superior
- pip / venv

### Instalación

```bash
# 1. Clonar / crear el proyecto
mkdir factura && cd factura

# 2. Crear entorno virtual
python3 -m venv venv
source venv/bin/activate  # Linux/Mac
# venv\Scripts\activate   # Windows

# 3. Instalar dependencias
pip install fastapi uvicorn httpx lxml cryptography "pydantic[email]"

# 4. Copiar los 3 archivos del sistema
# main.py  |  xml_generator.py  |  firma_dian.py

# 5. Correr el servidor
uvicorn main:app --reload --port 8000
```

### Variables de entorno recomendadas para producción

En lugar de hardcodear la configuración en `main.py`, usar un archivo `.env`:

```env
# .env
NIT_EMPRESA=900123456
RAZON_SOCIAL=Mi Empresa SAS
CERT_PATH=/ruta/segura/certificado.p12
CERT_PASSWORD=mi_password_seguro
CLAVE_TECNICA=fc8eac422eba16e22ffd8c6f94b3f40a6e38162c
AMBIENTE_DIAN=1
PREFIJO=FE
URL_DIAN=https://vpfe.dian.gov.co/WcfDianCustomerServices.svc
```

```python
# En main.py — cargar con pydantic-settings
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    nit_empresa: str
    razon_social: str
    cert_path: str
    cert_password: str
    clave_tecnica: str
    ambiente_dian: str = "2"
    class Config:
        env_file = ".env"

settings = Settings()
```

---

## 13. Endpoints de la API

### `GET /health`

Estado del sistema.

**Respuesta:**
```json
{
  "status": "ok",
  "empresa": "Mi Empresa SAS",
  "nit": "900123456",
  "ambiente": "pruebas",
  "certificado": "CN=NIT:900123456,O=Mi Empresa SAS,C=CO"
}
```

---

### `GET /empresa`

Información de la empresa emisora configurada.

**Respuesta:**
```json
{
  "nit": "900123456",
  "razon_social": "Mi Empresa SAS",
  "nombre_comercial": "Mi Empresa",
  "ciudad": "Cali",
  "correo": "facturacion@miempresa.com",
  "regimen": "O-13",
  "ambiente_dian": "2",
  "prefijo": "SETP"
}
```

---

### `POST /facturas`

Genera, firma y envía una factura electrónica a la DIAN.

**Request body:**
```json
{
  "receptor": {
    "tipo_documento": "13",
    "numero_documento": "1234567890",
    "nombre": "Juan Pérez",
    "correo": "juan@email.com",
    "ciudad": "Cali",
    "departamento_codigo": "76"
  },
  "items": [
    {
      "descripcion": "Servicio de desarrollo web",
      "cantidad": 1,
      "precio_unitario": 500000,
      "impuesto": { "codigo": "01", "porcentaje": 19 }
    }
  ],
  "forma_pago": "1",
  "medio_pago": "10"
}
```

**Respuesta exitosa (201):**
```json
{
  "numero_factura": "SETP990000001",
  "cufe": "a19c5c4884cfe6f9b2b4ee747be9d441...",
  "fecha_emision": "2024-04-04T10:30:00",
  "estado_dian": "VALIDADA",
  "mensaje_dian": "Documento validado exitosamente por la DIAN",
  "totales": {
    "subtotal": "500,000.00",
    "total_iva": "95,000.00",
    "total_a_pagar": "595,000.00",
    "moneda": "COP"
  },
  "xml_bytes": 9967
}
```

**Errores posibles:**

| HTTP | Causa |
|------|-------|
| `422` | Datos inválidos (Pydantic) |
| `500` | Error generando o firmando el XML |
| `502` | Error comunicándose con la DIAN |

---

### `GET /facturas/{numero_factura}`

Consulta el estado de una factura por su número.

```
GET /facturas/SETP990000001
```

---

## 14. Ejemplos de uso

### cURL

```bash
curl -X POST http://localhost:8000/facturas \
  -H "Content-Type: application/json" \
  -d '{
    "receptor": {
      "tipo_documento": "13",
      "numero_documento": "1234567890",
      "nombre": "Juan Pérez",
      "correo": "juan@email.com",
      "ciudad": "Cali",
      "departamento_codigo": "76"
    },
    "items": [
      {
        "descripcion": "Consultoría tecnológica",
        "cantidad": 2,
        "precio_unitario": 50000,
        "impuesto": {"codigo": "01", "porcentaje": 19}
      }
    ],
    "nota": "Gracias por su compra"
  }'
```

### Python (httpx)

```python
import httpx

payload = {
    "receptor": {
        "tipo_documento": "13",
        "numero_documento": "1234567890",
        "nombre": "Juan Pérez",
        "correo": "juan@email.com",
        "ciudad": "Cali",
        "departamento_codigo": "76",
    },
    "items": [
        {
            "descripcion": "Servicio de hosting",
            "cantidad": 3,
            "precio_unitario": 80000,
            "impuesto": {"codigo": "01", "porcentaje": 19},
        }
    ],
}

with httpx.Client() as client:
    r = client.post("http://localhost:8000/facturas", json=payload)
    print(r.json())
```

### JavaScript (fetch)

```javascript
const response = await fetch("http://localhost:8000/facturas", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    receptor: {
      tipo_documento: "31",
      numero_documento: "900987654",
      nombre: "Empresa Cliente SAS",
      correo: "admin@cliente.com",
      ciudad: "Bogotá",
      departamento_codigo: "11",
    },
    items: [
      {
        descripcion: "Licencia de software anual",
        cantidad: 1,
        precio_unitario: 2000000,
        impuesto: { codigo: "01", porcentaje: 19 },
      },
    ],
    forma_pago: "2",   // crédito
    medio_pago: "48",  // tarjeta crédito
  }),
});

const factura = await response.json();
console.log(factura.numero_factura, factura.estado_dian);
```

---

## 15. Proceso de habilitación ante la DIAN

Para que tu software funcione en producción, debes completar este proceso con la DIAN:

### Paso 1 — Prerrequisitos

- RUT activo con responsabilidad como facturador electrónico
- Certificado digital X.509 de una ECD autorizada por la ONAC:
  - **Certicámara** — [certicamara.com](https://www.certicamara.com)
  - **GSE** — [gse.com.co](https://www.gse.com.co)
  - **Andes SCD** — [andesscd.com.co](https://www.andesscd.com.co)

### Paso 2 — Registrar el software

1. Ingresar al portal: [catalogo-vpfe-hab.dian.gov.co](https://catalogo-vpfe-hab.dian.gov.co)
2. Seleccionar tipo de tercero (natural o jurídica)
3. Ingresar NIT y contraseña del portal MUISCA
4. Seleccionar modo: **Desarrollo informático propio**
5. Registrar el ID del software → la DIAN entrega la **clave técnica**

### Paso 3 — Solicitar rango de numeración

En el sistema MUISCA:
- Solicitar rango de numeración de Factura Electrónica
- Solicitar rango de Talonario para contingencias
- Asociar prefijos en el portal de facturación

### Paso 4 — Set de pruebas

Enviar el set de documentos de prueba que exige la DIAN:
- Facturas de venta
- Notas crédito
- Notas débito

Solo si el software supera todas las validaciones, la DIAN otorga el estado **habilitado**.

### Paso 5 — Producción

- Cambiar `ambiente` de `"2"` a `"1"` en `CONFIG_DIAN`
- Reemplazar URL por la de producción: `https://vpfe.dian.gov.co/...`
- Reemplazar certificado de prueba por el certificado real

---

## 16. Pasos siguientes

El sistema está listo para desarrollo y pruebas. Los módulos pendientes para completar el flujo de producción son:

### Pendiente — Módulo de envío SOAP real

```python
# envio_soap.py (por implementar)
def construir_soap_envelope(xml_firmado: bytes) -> bytes:
    """Empaqueta el XML en un AttachedDocument y lo envuelve en SOAP."""
    ...

def parsear_application_response(respuesta_xml: bytes) -> dict:
    """Lee el ApplicationResponse de la DIAN y extrae código y descripción."""
    ...
```

### Pendiente — Generación de PDF

```python
# pdf_generator.py (por implementar)
# Usar WeasyPrint: HTML/CSS → PDF con código QR del CUFE
def generar_pdf_factura(factura: Factura, cufe: str) -> bytes:
    ...
```

### Pendiente — Persistencia en base de datos

```python
# database.py (por implementar)
# SQLAlchemy + PostgreSQL
# Tablas: facturas, items, receptores, logs_dian
```

### Pendiente — Notas crédito y débito

Documentos `CreditNote` y `DebitNote` con la misma estructura pero referenciando el UUID de la factura original.

### Pendiente — Notificación por correo

Enviar el PDF y el XML firmado al correo del receptor usando FastMail o AWS SES.

---

*Documentación generada el 5 de abril de 2026*
*Normativa base: Resolución DIAN 000165/2023 · Anexo Técnico FE v1.9 · Concepto 013246/2025*