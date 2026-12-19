"""
Envio de correo electronico con la factura PDF adjunta.
Usa smtplib de la biblioteca estandar (sin dependencias extra).
"""

import html
import logging
import smtplib
import ssl
from urllib.parse import quote
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from typing import Optional

log = logging.getLogger("facturacion.email")


def enviar_factura_email(
    destinatario: str,
    numero_factura: str,
    pdf_bytes: bytes,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_password: str,
    smtp_from: Optional[str] = None,
    cufe: str = "",
) -> bool:
    """
    Envia un correo con la factura PDF adjunta.
    Retorna True si se envio correctamente, False en caso de error.
    """
    if not destinatario:
        log.warning("Sin correo destinatario, omitiendo envio")
        return False

    if not smtp_host or not smtp_user or not smtp_password:
        log.warning("Configuracion SMTP incompleta, omitiendo envio")
        return False

    from_addr = smtp_from or smtp_user

    msg = MIMEMultipart()
    msg["From"] = from_addr
    msg["To"] = destinatario
    msg["Date"] = formatdate(localtime=True)
    msg["Subject"] = f"Factura Electronica {numero_factura}"

    numero_html = html.escape(numero_factura, quote=True)
    cufe_url = quote(cufe, safe="")

    cuerpo = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #333;">
      <h2 style="color: #1a5276;">Factura Electronica {numero_html}</h2>
      <p>Adjunto encontrara la factura electronica en formato PDF.</p>
      <p>Puede verificar su validez en el portal de la DIAN escaneando el codigo QR
         incluido en el PDF o ingresando a:</p>
      <p><a href="https://catalogo-vpfe.dian.gov.co/document/searchqr?documentkey={cufe_url}">
         Consultar factura en la DIAN</a></p>
      <hr>
      <p style="font-size: 11px; color: #888;">
        Factura generada conforme a la Resolucion DIAN 000165 de 2023.<br>
        Este es un mensaje automatico, por favor no responda a este correo.
      </p>
    </body>
    </html>
    """

    msg.attach(MIMEText(cuerpo, "html", "utf-8"))

    part = MIMEApplication(pdf_bytes, _subtype="pdf")
    part.add_header(
        "Content-Disposition",
        "attachment",
        filename=f"{numero_factura}.pdf",
    )
    msg.attach(part)

    try:
        context = ssl.create_default_context()
        if smtp_port == 587:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
                server.starttls(context=context)
                server.login(smtp_user, smtp_password)
                server.sendmail(from_addr, destinatario, msg.as_string())
        else:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30, context=context) as server:
                server.login(smtp_user, smtp_password)
                server.sendmail(from_addr, destinatario, msg.as_string())

        log.info(f"Factura {numero_factura} enviada por email a {destinatario}")
        return True

    except smtplib.SMTPAuthenticationError:
        log.error("Error de autenticacion SMTP: usuario/contraseña incorrectos")
        return False
    except smtplib.SMTPException as e:
        log.error(f"Error SMTP al enviar factura {numero_factura}: {e}")
        return False
    except Exception as e:
        log.error(f"Error inesperado enviando email: {e}")
        return False
