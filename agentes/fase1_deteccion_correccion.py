"""FASE 1 - Agente detector de dialecto y agente corrector SQL.

1. Limpia comentarios y literales y puntúa patrones ponderados por motor.
2. Valida la sintaxis de forma estática con sqlglot.
3. Ejecuta el script real contra el contenedor Docker dentro de una
   transacción que termina en ROLLBACK.
4. Si hay errores, Gemini corrige el script en un ciclo iterativo de
   reintentos hasta que pase ambas validaciones.
"""
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import sqlglot
from sqlglot.errors import ParseError, TokenError

from conexiones import sql as capa_sql
from conexiones.config import MAX_REINTENTOS_CORRECCION
from conexiones.sql import Dialecto

from . import gemini
from .patrones import PATRONES_MYSQL, PATRONES_POSTGRES
from .utilidades_sql import (
    dividir_sentencias,
    es_rutina,
    limpiar_para_deteccion,
    nombres_tablas_creadas,
    resumen_sentencia,
    sanear_para_sandbox,
)

Log = Callable[..., None]
BD_VALIDACION_MYSQL = "sandbox_validacion"
logging.getLogger("sqlglot").setLevel(logging.ERROR)  # sus avisos de "fallback" no son errores


# ------------------------------------------------------------------ detección
def validar_sintaxis_estatica(sql: str, dialecto: Dialecto) -> Tuple[bool, Optional[str]]:
    sentencias = dividir_sentencias(sql, dialecto)
    if not sentencias:
        return False, "El script está vacío."
    for idx, stmt in enumerate(sentencias, 1):
        if es_rutina(stmt):
            continue  # cuerpos procedurales: los valida el motor real
        try:
            sqlglot.parse(stmt, read=dialecto)
        except (ParseError, TokenError) as e:
            detalle = str(e).splitlines()[0][:300]
            return False, f"sqlglot ({dialecto}) sentencia #{idx} «{resumen_sentencia(stmt, 70)}»: {detalle}"
    return True, None


def detectar_dialecto(sql: str) -> Dict[str, Any]:
    limpio = limpiar_para_deteccion(sql)
    resultado: Dict[str, Any] = {"patrones_mysql": [], "patrones_postgres": []}
    puntos = {"mysql": 0, "postgres": 0}
    for motor, patrones in (("mysql", PATRONES_MYSQL), ("postgres", PATRONES_POSTGRES)):
        for regex, peso, etiqueta in patrones:
            coincidencias = re.findall(regex, limpio, re.I | re.M)
            if coincidencias:
                puntos[motor] += peso
                resultado[f"patrones_{motor}"].append(
                    {"patron": etiqueta, "peso": peso, "apariciones": len(coincidencias)}
                )

    ok_my, _ = validar_sintaxis_estatica(sql, "mysql")
    ok_pg, _ = validar_sintaxis_estatica(sql, "postgres")
    if ok_my and not ok_pg:
        puntos["mysql"] += 4
        resultado["patrones_mysql"].append({"patron": "solo parsea con sqlglot dialecto MySQL", "peso": 4, "apariciones": 1})
    elif ok_pg and not ok_my:
        puntos["postgres"] += 4
        resultado["patrones_postgres"].append({"patron": "solo parsea con sqlglot dialecto PostgreSQL", "peso": 4, "apariciones": 1})

    if puntos["postgres"] > puntos["mysql"]:
        dialecto = "postgres"
    elif puntos["mysql"] > puntos["postgres"]:
        dialecto = "mysql"
    else:
        dialecto = "mysql"  # empate: SQL ANSI genérico, MySQL es el motor por defecto
    total = puntos["mysql"] + puntos["postgres"]
    resultado.update({
        "dialecto": dialecto,
        "nombre_motor": "PostgreSQL" if dialecto == "postgres" else "MySQL",
        "puntos_mysql": puntos["mysql"],
        "puntos_postgres": puntos["postgres"],
        "confianza": round(100 * max(puntos.values()) / total) if total else 50,
        "empate": puntos["mysql"] == puntos["postgres"],
    })
    return resultado


# ---------------------------------------------------- validación real en Docker
def consumir_resultados_mysql(cur) -> None:
    """Lee todos los conjuntos de resultados pendientes (SELECT/CALL) para no desincronizar la conexión."""
    if cur.with_rows:
        cur.fetchall()
    nextset = getattr(cur, "nextset", None)
    while nextset:
        try:
            if not nextset():
                break
        except Exception:
            break
        if cur.with_rows:
            cur.fetchall()


def validar_en_docker(sql: str, dialecto: Dialecto) -> Tuple[bool, Optional[str], List[str]]:
    """Ejecuta el script completo en el motor real y termina con ROLLBACK.

    PostgreSQL: todo (incluido el DDL) es transaccional, así que el ROLLBACK
    deshace absolutamente todo.
    MySQL: el DDL provoca COMMIT implícito, por eso la prueba se hace en una
    base efímera (sandbox_validacion) que se elimina al terminar; el DML sí
    queda dentro de START TRANSACTION ... ROLLBACK.
    """
    sentencias, avisos = sanear_para_sandbox(sql, dialecto)
    if not sentencias:
        return False, "No hay sentencias ejecutables en el script.", avisos

    if dialecto == "postgres":
        conn = capa_sql.conectar("postgres")
        idx = 0
        try:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '30s'")
                cur.execute("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")
                for idx, stmt in enumerate(sentencias, 1):
                    cur.execute(stmt)
            return True, None, avisos
        except Exception as e:
            msg = str(e).strip().replace("\n", " | ")
            return False, f"PostgreSQL rechazó la sentencia #{idx} «{resumen_sentencia(sentencias[idx-1] if idx else '', 80)}»: {msg}", avisos
        finally:
            conn.rollback()  # <- nada de la prueba persiste
            conn.close()

    conn = capa_sql.conectar("mysql", database="", autocommit=True)
    cur = conn.cursor()
    idx = 0
    try:
        cur.execute(f"DROP DATABASE IF EXISTS `{BD_VALIDACION_MYSQL}`")
        cur.execute(f"CREATE DATABASE `{BD_VALIDACION_MYSQL}`")
        cur.execute(f"USE `{BD_VALIDACION_MYSQL}`")
        conn.autocommit = False
        conn.start_transaction()
        for idx, stmt in enumerate(sentencias, 1):
            cur.execute(stmt)
            consumir_resultados_mysql(cur)
        return True, None, avisos
    except Exception as e:
        return False, f"MySQL rechazó la sentencia #{idx} «{resumen_sentencia(sentencias[idx-1] if idx else '', 80)}»: {e}", avisos
    finally:
        try:
            conn.rollback()
            conn.autocommit = True
            cur.execute(f"DROP DATABASE IF EXISTS `{BD_VALIDACION_MYSQL}`")
        except Exception:
            pass
        cur.close()
        conn.close()


def validar_completo(sql: str, dialecto: Dialecto, log: Log) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    ok_est, err_est = validar_sintaxis_estatica(sql, dialecto)
    ok_doc, err_doc, avisos = validar_en_docker(sql, dialecto)
    detalle = {"sqlglot_ok": ok_est, "sqlglot_error": err_est, "docker_ok": ok_doc, "docker_error": err_doc, "avisos": avisos}
    if ok_doc and not ok_est:
        # sqlglot no soporta algunas construcciones válidas; manda el motor real
        log(f"sqlglot advirtió: {err_est}. El motor real sí lo acepta, se da por válido.", "aviso")
        return True, None, detalle
    if ok_doc and ok_est:
        return True, None, detalle
    errores = [e for e in (err_est, err_doc) if e]
    return False, " || ".join(errores), detalle


# ------------------------------------------------------------------ corrección
PROMPT_CORRECTOR = """Eres un DBA experto en {motor}. Corrige el script SQL para que se ejecute SIN errores en {motor} 8/16.
Reglas obligatorias:
- Conserva el dialecto {motor}; no lo conviertas a otro motor.
- Conserva TODAS las tablas ({tablas}), sus columnas, llaves primarias y llaves foráneas. Corrige nombres de tablas/columnas mal referenciados en vez de borrarlos.
- Corrige errores de sintaxis (comas, paréntesis, tipos mal escritos) y semánticos (FK hacia columnas inexistentes, orden de creación padre→hijo, tipos incompatibles entre FK y PK).
- Si hay rutinas en MySQL usa DELIMITER // ... // y DELIMITER ; ; en PostgreSQL usa $$ ... $$ con LANGUAGE plpgsql.
- No agregues CREATE DATABASE ni USE.
- Devuelve ÚNICAMENTE el script SQL corregido dentro de un bloque ```sql```, sin explicaciones.

Errores reportados por sqlglot y por el motor real en Docker:
{error}

Script SQL actual:
```sql
{sql}
```"""


def corregir_script(sql_original: str, dialecto: Dialecto, log: Log) -> Dict[str, Any]:
    motor = "PostgreSQL" if dialecto == "postgres" else "MySQL"
    historial: List[Dict[str, Any]] = []

    ok, error, detalle = validar_completo(sql_original, dialecto, log)
    for aviso in detalle["avisos"]:
        log(aviso, "aviso")
    historial.append({"intento": 0, "origen": "script original", "valido": ok, "error": error})
    if ok:
        log(f"Script válido en sqlglot y en {motor} (Docker, con ROLLBACK). No requiere corrección.", "ok")
        return {"sql_corregido": sql_original.strip(), "fue_corregido": False, "historial": historial, "intentos": 0}

    log(f"Error detectado: {error}", "error")
    if not gemini.disponible():
        raise RuntimeError("El script tiene errores y no hay GEMINI_API_KEY configurada para corregirlo automáticamente.")

    tablas = nombres_tablas_creadas(sql_original)
    sql_actual, ultimo_error = sql_original, error
    for intento in range(1, MAX_REINTENTOS_CORRECCION + 1):
        log(f"Agente corrector (Gemini) intento {intento}/{MAX_REINTENTOS_CORRECCION}...")
        try:
            respuesta = gemini.generar_texto(PROMPT_CORRECTOR.format(
                motor=motor, tablas=", ".join(tablas) or "las del script", error=ultimo_error, sql=sql_actual))
        except Exception as e:
            log(f"Fallo al llamar a Gemini: {e}", "error")
            historial.append({"intento": intento, "origen": "gemini", "valido": False, "error": str(e)})
            continue
        candidato = gemini.extraer_bloque_codigo(respuesta)
        if not candidato:
            ultimo_error = "La respuesta anterior llegó vacía; devuelve el script completo."
            continue

        faltantes = [t for t in tablas if t not in nombres_tablas_creadas(candidato)]
        if faltantes:
            ultimo_error = f"Eliminaste tablas que deben conservarse: {', '.join(faltantes)}. Corrígelas en lugar de quitarlas."
            log(f"  Rechazado: el candidato eliminó tablas ({', '.join(faltantes)}).", "aviso")
            historial.append({"intento": intento, "origen": "gemini", "valido": False, "error": ultimo_error})
            sql_actual = sql_original
            continue

        ok, error, _ = validar_completo(candidato, dialecto, log)
        historial.append({"intento": intento, "origen": "gemini", "valido": ok, "error": error})
        if ok:
            log(f"Script corregido y verificado en sqlglot + {motor} Docker (intento {intento}).", "ok")
            return {"sql_corregido": candidato.strip(), "fue_corregido": True, "historial": historial, "intentos": intento}
        log(f"  Aún con errores: {error}", "aviso")
        sql_actual, ultimo_error = candidato, error

    raise RuntimeError(f"No se logró corregir el script tras {MAX_REINTENTOS_CORRECCION} intentos. Último error: {ultimo_error}")
