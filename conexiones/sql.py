"""Capa de acceso a PostgreSQL y MySQL (contenedores sandbox)."""
from contextlib import contextmanager
from typing import Literal, Optional

import mysql.connector
import psycopg2

from .config import SQL_CONFIG

Dialecto = Literal["mysql", "postgres"]


def nombre_bd(dialecto: Dialecto) -> str:
    cfg = SQL_CONFIG[dialecto]
    return cfg["dbname"] if dialecto == "postgres" else cfg["database"]


def conectar(dialecto: Dialecto, database: Optional[str] = None, autocommit: bool = False):
    cfg = dict(SQL_CONFIG[dialecto])
    if dialecto == "postgres":
        if database:
            cfg["dbname"] = database
        conn = psycopg2.connect(connect_timeout=10, **cfg)
    else:
        if database is not None:
            cfg["database"] = database
        conn = mysql.connector.connect(connection_timeout=10, use_pure=True, **cfg)
    conn.autocommit = autocommit
    return conn


@contextmanager
def conexion(dialecto: Dialecto, database: Optional[str] = None, autocommit: bool = False):
    conn = conectar(dialecto, database, autocommit)
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass


def citar(dialecto: Dialecto, identificador: str) -> str:
    """Cita un identificador según el motor (\"x\" en Postgres, `x` en MySQL)."""
    if dialecto == "postgres":
        return '"' + identificador.replace('"', '""') + '"'
    return "`" + identificador.replace("`", "``") + "`"


def reiniciar_sandbox(dialecto: Dialecto) -> None:
    """Deja la base sandbox vacía antes de materializar un nuevo esquema."""
    if dialecto == "postgres":
        with conexion("postgres", autocommit=True) as conn, conn.cursor() as cur:
            cur.execute("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
    else:
        db = nombre_bd("mysql")
        with conexion("mysql", database="", autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute(f"DROP DATABASE IF EXISTS `{db}`")
            cur.execute(f"CREATE DATABASE `{db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            cur.close()


def probar_conexion(dialecto: Dialecto) -> bool:
    try:
        with conexion(dialecto, database=None if dialecto == "postgres" else "") as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchall()
            cur.close()
        return True
    except Exception:
        return False
