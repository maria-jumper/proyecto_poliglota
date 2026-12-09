"""Utilidades léxicas para scripts SQL: limpieza, división y clasificación de sentencias."""
import re
from typing import List, Tuple

from conexiones.sql import Dialecto

_RE_LITERALES_Y_COMENTARIOS = re.compile(
    r"'(?:''|\\.|[^'\\])*'"      # literal de texto
    r"|--[^\n]*"                  # comentario de línea
    r"|#[^\n]*"                   # comentario MySQL
    r"|/\*.*?\*/",                # comentario de bloque
    re.S,
)


def limpiar_para_deteccion(sql: str) -> str:
    """Quita comentarios y reemplaza literales de texto por '' antes de buscar patrones."""
    def _sustituir(m):
        t = m.group(0)
        return "''" if t.startswith("'") else " "

    return _RE_LITERALES_Y_COMENTARIOS.sub(_sustituir, sql)


def dividir_sentencias(sql: str, dialecto: Dialecto) -> List[str]:
    """Divide un script en sentencias respetando comillas, comentarios,
    bloques $$...$$ (PostgreSQL) y la directiva DELIMITER (MySQL)."""
    sentencias: List[str] = []
    buf: List[str] = []
    delim = ";"
    i, n = 0, len(sql)
    inicio_linea = True

    def volcar():
        s = "".join(buf).strip()
        if s:
            sentencias.append(s)
        buf.clear()

    while i < n:
        if dialecto == "mysql" and inicio_linea:
            m = re.match(r"[ \t]*DELIMITER[ \t]+(\S+)[ \t]*(?:\r?\n|$)", sql[i:], re.I)
            if m:
                volcar()
                delim = m.group(1)
                i += m.end()
                continue
        ch = sql[i]
        # comentarios
        if sql.startswith("--", i) and (dialecto == "postgres" or i + 2 >= n or sql[i + 2] in " \t\r\n"):
            fin = sql.find("\n", i)
            i = n if fin == -1 else fin
            continue
        if dialecto == "mysql" and ch == "#":
            fin = sql.find("\n", i)
            i = n if fin == -1 else fin
            continue
        if sql.startswith("/*", i):
            fin = sql.find("*/", i + 2)
            i = n if fin == -1 else fin + 2
            buf.append(" ")
            continue
        # literales e identificadores citados
        if ch in ("'", '"', "`"):
            j = i + 1
            while j < n:
                if dialecto == "mysql" and sql[j] == "\\" and ch != "`":
                    j += 2
                    continue
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            buf.append(sql[i : j + 1])
            i = j + 1
            inicio_linea = False
            continue
        if dialecto == "postgres" and ch == "$":
            m = re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])
            if m:
                tag = m.group(0)
                fin = sql.find(tag, i + len(tag))
                fin = n if fin == -1 else fin + len(tag)
                buf.append(sql[i:fin])
                i = fin
                inicio_linea = False
                continue
        if sql.startswith(delim, i):
            volcar()
            i += len(delim)
            continue
        buf.append(ch)
        if ch == "\n":
            inicio_linea = True
        elif not ch.isspace():
            inicio_linea = False
        i += 1
    volcar()
    return sentencias


def es_rutina(stmt: str) -> bool:
    return bool(re.match(
        r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:DEFINER\s*=\s*\S+\s+)?"
        r"(?:PROCEDURE|FUNCTION|TRIGGER|EVENT)\b", stmt, re.I))


def es_consulta(stmt: str) -> bool:
    return bool(re.match(r"^\s*(?:\(?\s*SELECT|WITH|CALL|SHOW|EXPLAIN|DESCRIBE|DESC)\b", stmt, re.I))


def es_dml(stmt: str) -> bool:
    return bool(re.match(r"^\s*(?:INSERT|UPDATE|DELETE|REPLACE|MERGE|TRUNCATE|COPY)\b", stmt, re.I))


def es_sentencia_de_base(stmt: str) -> bool:
    """Sentencias que cambiarían de base/esquema o controlan transacciones: no se ejecutan en el sandbox."""
    return bool(re.match(
        r"^\s*(?:CREATE\s+(?:DATABASE|SCHEMA)|DROP\s+(?:DATABASE|SCHEMA)|USE\s|"
        r"BEGIN\s*$|BEGIN\s+TRANSACTION|START\s+TRANSACTION|COMMIT|ROLLBACK|"
        r"ALTER\s+DATABASE|SET\s+(?:NAMES|AUTOCOMMIT|SQL_MODE|search_path|client_encoding))",
        stmt, re.I))


def sanear_para_sandbox(sql: str, dialecto: Dialecto) -> Tuple[List[str], List[str]]:
    """Devuelve (sentencias ejecutables, avisos). Quita meta-comandos psql y
    sentencias que saldrían de la base sandbox o romperían la transacción."""
    avisos: List[str] = []
    if dialecto == "postgres":
        lineas = sql.splitlines()
        meta = [l for l in lineas if l.lstrip().startswith("\\")]
        if meta:
            avisos.append(f"Se omitieron {len(meta)} meta-comandos de psql (\\c, \\connect...).")
            sql = "\n".join(l for l in lineas if not l.lstrip().startswith("\\"))
    utiles = []
    for s in dividir_sentencias(sql, dialecto):
        if es_sentencia_de_base(s):
            avisos.append(f"Se omitió en el sandbox: {s.splitlines()[0][:80]}")
            continue
        utiles.append(s)
    return utiles, avisos


def nombres_tablas_creadas(sql: str) -> List[str]:
    patron = re.compile(
        r"CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"((?:[`\"]?\w+[`\"]?\.)?[`\"]?\w+[`\"]?)", re.I)
    nombres = []
    for m in patron.finditer(limpiar_para_deteccion(sql)):
        nombre = m.group(1).split(".")[-1].strip('`"').lower()
        if nombre not in nombres:
            nombres.append(nombre)
    return nombres


def resumen_sentencia(stmt: str, largo: int = 90) -> str:
    plano = " ".join(stmt.split())
    return plano if len(plano) <= largo else plano[: largo - 3] + "..."
