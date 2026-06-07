"""
Persistencia en SQLite para facturas electronicas.
Guarda factura completa, items, XML firmado y PDF.
"""

import sqlite3
import json
import os
from datetime import datetime
from typing import Optional


class FacturaDB:
    def __init__(self, db_path: str = "facturas.db"):
        self.db_path = db_path
        self._init_db()

    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self):
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS facturas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    numero_factura TEXT UNIQUE NOT NULL,
                    cufe TEXT NOT NULL,
                    fecha_emision TEXT NOT NULL,
                    emisor_nit TEXT NOT NULL,
                    emisor_nombre TEXT NOT NULL,
                    receptor_tipo_doc TEXT DEFAULT '13',
                    receptor_nit TEXT NOT NULL,
                    receptor_nombre TEXT NOT NULL,
                    receptor_correo TEXT,
                    total_sin_iva TEXT NOT NULL,
                    total_iva TEXT NOT NULL,
                    total_a_pagar TEXT NOT NULL,
                    moneda TEXT DEFAULT 'COP',
                    forma_pago TEXT,
                    medio_pago TEXT,
                    nota TEXT,
                    estado_dian TEXT NOT NULL DEFAULT 'pendiente',
                    mensaje_dian TEXT,
                    track_id TEXT,
                    xml_firmado BLOB,
                    pdf BLOB,
                    pdf_enviado INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now','localtime')),
                    updated_at TEXT DEFAULT (datetime('now','localtime'))
                );

                CREATE TABLE IF NOT EXISTS factura_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    factura_id INTEGER NOT NULL,
                    numero_linea INTEGER NOT NULL,
                    descripcion TEXT NOT NULL,
                    cantidad TEXT NOT NULL,
                    precio_unitario TEXT NOT NULL,
                    unidad TEXT DEFAULT 'EA',
                    impuesto_codigo TEXT,
                    impuesto_porcentaje TEXT,
                    impuesto_base TEXT,
                    impuesto_valor TEXT,
                    FOREIGN KEY (factura_id) REFERENCES facturas(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS consecutivos (
                    prefijo TEXT PRIMARY KEY,
                    ultimo_consecutivo INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_facturas_numero ON facturas(numero_factura);
                CREATE INDEX IF NOT EXISTS idx_facturas_receptor ON facturas(receptor_nit);
                CREATE INDEX IF NOT EXISTS idx_facturas_fecha ON facturas(fecha_emision);
                CREATE INDEX IF NOT EXISTS idx_items_factura ON factura_items(factura_id);
            """)
            try:
                conn.execute("ALTER TABLE facturas ADD COLUMN track_id TEXT")
            except sqlite3.OperationalError:
                pass

    # ── Consecutivo ─────────────────────────────────

    def obtener_consecutivo(self, prefijo: str, inicial: int = 990000000) -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT ultimo_consecutivo FROM consecutivos WHERE prefijo = ?",
                (prefijo,)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO consecutivos (prefijo, ultimo_consecutivo) VALUES (?, ?)",
                    (prefijo, inicial)
                )
                conn.commit()
                return str(inicial)
            nuevo = row["ultimo_consecutivo"] + 1
            conn.execute(
                "UPDATE consecutivos SET ultimo_consecutivo = ? WHERE prefijo = ?",
                (nuevo, prefijo)
            )
            conn.commit()
            return str(nuevo)

    # ── Guardar factura ─────────────────────────────

    def guardar_factura(
        self,
        numero_factura: str,
        cufe: str,
        fecha_emision: str,
        emisor_nit: str,
        emisor_nombre: str,
        receptor_tipo_doc: str,
        receptor_nit: str,
        receptor_nombre: str,
        receptor_correo: Optional[str],
        total_sin_iva: str,
        total_iva: str,
        total_a_pagar: str,
        moneda: str,
        forma_pago: Optional[str],
        medio_pago: Optional[str],
        nota: Optional[str],
        estado_dian: str,
        mensaje_dian: Optional[str],
        track_id: Optional[str],
        xml_firmado: bytes,
        items: list[dict],
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO facturas (
                    numero_factura, cufe, fecha_emision,
                    emisor_nit, emisor_nombre,
                    receptor_tipo_doc, receptor_nit, receptor_nombre, receptor_correo,
                    total_sin_iva, total_iva, total_a_pagar, moneda,
                    forma_pago, medio_pago, nota,
                    estado_dian, mensaje_dian, track_id, xml_firmado
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    numero_factura, cufe, fecha_emision,
                    emisor_nit, emisor_nombre,
                    receptor_tipo_doc, receptor_nit, receptor_nombre, receptor_correo,
                    total_sin_iva, total_iva, total_a_pagar, moneda,
                    forma_pago, medio_pago, nota,
                    estado_dian, mensaje_dian, track_id, xml_firmado,
                ),
            )
            factura_id = cur.lastrowid

            for item in items:
                conn.execute(
                    """INSERT INTO factura_items (
                        factura_id, numero_linea, descripcion,
                        cantidad, precio_unitario, unidad,
                        impuesto_codigo, impuesto_porcentaje, impuesto_base, impuesto_valor
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        factura_id,
                        item["numero_linea"],
                        item["descripcion"],
                        str(item["cantidad"]),
                        str(item["precio_unitario"]),
                        item.get("unidad", "EA"),
                        item.get("impuesto_codigo"),
                        str(item.get("impuesto_porcentaje", "0")),
                        str(item.get("impuesto_base", "0")),
                        str(item.get("impuesto_valor", "0")),
                    ),
                )
            conn.commit()
            return factura_id

    def guardar_pdf(self, numero_factura: str, pdf_bytes: bytes):
        with self._conn() as conn:
            conn.execute(
                "UPDATE facturas SET pdf = ?, pdf_enviado = ? WHERE numero_factura = ?",
                (pdf_bytes, 1, numero_factura),
            )
            conn.commit()

    # ── Consultar factura ───────────────────────────

    def obtener_factura(self, numero_factura: str) -> Optional[dict]:
        with self._conn() as conn:
            factura = conn.execute(
                "SELECT * FROM facturas WHERE numero_factura = ?",
                (numero_factura,),
            ).fetchone()
            if not factura:
                return None
            result = dict(factura)
            items = conn.execute(
                "SELECT * FROM factura_items WHERE factura_id = ? ORDER BY numero_linea",
                (result["id"],),
            ).fetchall()
            result["items"] = [dict(i) for i in items]
            return result

    def listar_facturas(self, limit: int = 50, offset: int = 0) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT numero_factura, cufe, fecha_emision,
                   receptor_nit, receptor_nombre, total_a_pagar, estado_dian,
                   pdf_enviado, created_at
                FROM facturas ORDER BY id DESC LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]

    def obtener_pdf(self, numero_factura: str) -> Optional[bytes]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT pdf FROM facturas WHERE numero_factura = ?",
                (numero_factura,),
            ).fetchone()
            return row["pdf"] if row and row["pdf"] else None

    def obtener_xml(self, numero_factura: str) -> Optional[bytes]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT xml_firmado FROM facturas WHERE numero_factura = ?",
                (numero_factura,),
            ).fetchone()
            return row["xml_firmado"] if row and row["xml_firmado"] else None

    def total_facturas(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) as c FROM facturas").fetchone()["c"]

    def facturas_por_dia(self, fecha: str) -> int:
        with self._conn() as conn:
            return conn.execute(
                "SELECT COUNT(*) as c FROM facturas WHERE date(fecha_emision) = ?",
                (fecha,),
            ).fetchone()["c"]
