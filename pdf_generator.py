"""
Generador de PDF para factura electronica DIAN.
Usa WeasyPrint para convertir HTML a PDF, con codigo QR del CUFE.
"""

import base64
import html
import io
import logging
from datetime import datetime
from typing import Optional

import qrcode
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers import RoundedModuleDrawer

from weasyprint import HTML

log = logging.getLogger("facturacion.pdf")


def generar_qr_base64(cufe: str, size: int = 220) -> str:
    """Genera QR del CUFE como imagen PNG en base64 para embeber en HTML."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    url_consulta = f"https://catalogo-vpfe.dian.gov.co/document/searchqr?documentkey={cufe}"
    qr.add_data(url_consulta)
    qr.make(fit=True)

    img = qr.make_image(
        image_factory=StyledPilImage,
        module_drawer=RoundedModuleDrawer(),
        fill_color="#1a1a1a",
        back_color="#ffffff",
    )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _format_money(valor: str) -> str:
    """Formatea un valor monetario con separadores de miles."""
    try:
        n = float(valor)
        return f"${n:,.2f}"
    except (ValueError, TypeError):
        return f"${valor}"


def generar_html_factura(
    numero_factura: str,
    cufe: str,
    fecha_emision: str,
    emisor_nombre: str,
    emisor_nit: str,
    emisor_direccion: str,
    emisor_ciudad: str,
    emisor_telefono: str,
    emisor_correo: str,
    receptor_nombre: str,
    receptor_nit: str,
    receptor_direccion: str,
    receptor_ciudad: str,
    receptor_correo: Optional[str],
    items: list[dict],
    subtotal: str,
    total_iva: str,
    total_a_pagar: str,
    moneda: str = "COP",
    nota: Optional[str] = None,
    qr_base64: str = "",
    forma_pago: str = "1",
    medio_pago: str = "10",
) -> str:
    """Genera el HTML de la factura con estilo profesional."""

    formas_pago = {"1": "Contado", "2": "Credito"}
    medios_pago = {
        "10": "Efectivo",
        "42": "Consignacion",
        "48": "Tarjeta credito",
        "49": "Tarjeta debito",
        "ZZ": "Otro",
    }

    esc = lambda v: html.escape(str(v) if v is not None else "", quote=True)

    filas_items = ""
    for item in items:
        subtotal_linea = float(item["cantidad"]) * float(item["precio_unitario"])
        filas_items += f"""
        <tr>
            <td>{esc(item['numero_linea'])}</td>
            <td>{esc(item['descripcion'])}</td>
            <td>{esc(item['cantidad'])} {esc(item.get('unidad', 'EA'))}</td>
            <td class="num">${float(item['precio_unitario']):,.2f}</td>
            <td class="num">{esc(item.get('impuesto_porcentaje', '0'))}%</td>
            <td class="num">${float(item.get('impuesto_valor', '0')):,.2f}</td>
            <td class="num">${subtotal_linea:,.2f}</td>
        </tr>"""

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<style>
  @page {{ size: A4; margin: 12mm 10mm; }}
  body {{ font-family: 'DejaVu Sans', Arial, sans-serif; font-size: 10pt; color: #222; }}
  .header {{ display: flex; justify-content: space-between; border-bottom: 3px solid #1a5276; padding-bottom: 6mm; margin-bottom: 6mm; }}
  .header h1 {{ color: #1a5276; font-size: 18pt; margin: 0; }}
  .header .num {{ text-align: right; font-size: 9pt; color: #555; }}
  .info-box {{ display: flex; gap: 6mm; margin-bottom: 6mm; }}
  .info-box .box {{ flex: 1; border: 1px solid #ccc; border-radius: 4px; padding: 4mm; }}
  .info-box .box h3 {{ margin: 0 0 2mm 0; font-size: 9pt; color: #1a5276; text-transform: uppercase; letter-spacing: 1px; }}
  .info-box .box p {{ margin: 1mm 0; font-size: 9pt; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 6mm; }}
  th {{ background: #1a5276; color: #fff; padding: 2mm 3mm; text-align: left; font-size: 8pt; text-transform: uppercase; }}
  td {{ padding: 2mm 3mm; border-bottom: 1px solid #eee; font-size: 9pt; }}
  .num {{ text-align: right; }}
  .totals {{ margin-left: auto; width: 55%; }}
  .totals td {{ padding: 1.5mm 3mm; }}
  .totals .label {{ text-align: right; font-weight: bold; }}
  .totals .total-final {{ font-size: 12pt; font-weight: bold; color: #1a5276; }}
  .footer {{ display: flex; justify-content: space-between; margin-top: 8mm; padding-top: 4mm; border-top: 1px solid #ccc; font-size: 8pt; color: #888; }}
  .qr-section {{ text-align: center; }}
  .qr-section img {{ width: 35mm; }}
  .qr-section p {{ font-size: 7pt; color: #888; }}
  .cufe {{ font-size: 7pt; color: #888; word-break: break-all; margin-top: 2mm; }}
  .nota {{ margin-top: 4mm; padding: 3mm; background: #f9f9f9; border-left: 3px solid #1a5276; font-size: 9pt; }}
</style>
</head>
<body>

<div class="header">
  <div>
    <h1>FACTURA ELECTRONICA</h1>
    <p style="margin:1mm 0;font-size:9pt;">{esc(emisor_nombre)} | NIT {esc(emisor_nit)}</p>
  </div>
  <div class="num">
    <p style="font-size:12pt;font-weight:bold;margin:0;">{esc(numero_factura)}</p>
    <p style="margin:1mm 0;">Fecha: {esc(fecha_emision[:10])}</p>
    <p style="margin:1mm 0;">{esc(formas_pago.get(forma_pago, forma_pago))}</p>
  </div>
</div>

<div class="info-box">
  <div class="box">
    <h3>Emisor</h3>
    <p><strong>{esc(emisor_nombre)}</strong></p>
    <p>NIT: {esc(emisor_nit)}</p>
    <p>{esc(emisor_direccion)}</p>
    <p>{esc(emisor_ciudad)}, Colombia</p>
    <p>Tel: {esc(emisor_telefono)}</p>
    <p>{esc(emisor_correo)}</p>
  </div>
  <div class="box">
    <h3>Receptor</h3>
    <p><strong>{esc(receptor_nombre)}</strong></p>
    <p>NIT/CC: {esc(receptor_nit)}</p>
    <p>{esc(receptor_direccion)}</p>
    <p>{esc(receptor_ciudad)}, Colombia</p>
    <p>{esc(receptor_correo or '')}</p>
    <p>Medio de pago: {esc(medios_pago.get(medio_pago, medio_pago))}</p>
  </div>
</div>

<table>
  <thead>
    <tr>
      <th>#</th>
      <th>Descripcion</th>
      <th>Cantidad</th>
      <th class="num">Vr. Unitario</th>
      <th class="num">Impuesto</th>
      <th class="num">Vr. Impuesto</th>
      <th class="num">Subtotal</th>
    </tr>
  </thead>
  <tbody>
    {filas_items}
  </tbody>
</table>

<table class="totals">
  <tr><td class="label">Subtotal:</td><td class="num">{_format_money(subtotal)}</td></tr>
  <tr><td class="label">IVA:</td><td class="num">{_format_money(total_iva)}</td></tr>
  <tr><td class="label total-final">TOTAL A PAGAR:</td><td class="num total-final">{_format_money(total_a_pagar)} {esc(moneda)}</td></tr>
</table>

{f'<div class="nota"><strong>Nota:</strong> {esc(nota)}</div>' if nota else ''}

<div class="footer">
  <div>
    <p>Factura electronica generada conforme a la Resolucion DIAN 000165 de 2023</p>
    <p>Software propio registrado ante la DIAN | UBL 2.1 | XAdES-EPES</p>
    <p class="cufe">CUFE: {esc(cufe)}</p>
  </div>
  <div class="qr-section">
    <img src="data:image/png;base64,{qr_base64}" alt="QR CUFE">
    <p>Escanee para verificar en la DIAN</p>
  </div>
</div>

</body>
</html>"""


def generar_pdf(
    numero_factura: str,
    cufe: str,
    fecha_emision: str,
    emisor_nombre: str,
    emisor_nit: str,
    emisor_direccion: str,
    emisor_ciudad: str,
    emisor_telefono: str = "",
    emisor_correo: str = "",
    receptor_nombre: str = "",
    receptor_nit: str = "",
    receptor_direccion: str = "",
    receptor_ciudad: str = "",
    receptor_correo: Optional[str] = None,
    items: Optional[list[dict]] = None,
    subtotal: str = "0.00",
    total_iva: str = "0.00",
    total_a_pagar: str = "0.00",
    moneda: str = "COP",
    nota: Optional[str] = None,
    forma_pago: str = "1",
    medio_pago: str = "10",
) -> bytes:
    """Genera el PDF de la factura con codigo QR del CUFE."""
    log.info(f"Generando PDF para factura {numero_factura}")

    qr_b64 = generar_qr_base64(cufe)

    html_str = generar_html_factura(
        numero_factura=numero_factura,
        cufe=cufe,
        fecha_emision=fecha_emision,
        emisor_nombre=emisor_nombre,
        emisor_nit=emisor_nit,
        emisor_direccion=emisor_direccion,
        emisor_ciudad=emisor_ciudad,
        emisor_telefono=emisor_telefono,
        emisor_correo=emisor_correo,
        receptor_nombre=receptor_nombre,
        receptor_nit=receptor_nit,
        receptor_direccion=receptor_direccion,
        receptor_ciudad=receptor_ciudad,
        receptor_correo=receptor_correo,
        items=items or [],
        subtotal=subtotal,
        total_iva=total_iva,
        total_a_pagar=total_a_pagar,
        moneda=moneda,
        nota=nota,
        qr_base64=qr_b64,
        forma_pago=forma_pago,
        medio_pago=medio_pago,
    )

    return HTML(string=html_str).write_pdf()
