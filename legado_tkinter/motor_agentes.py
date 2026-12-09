import json
import os
import re
import subprocess
from typing import Any, Callable, Dict, List, Optional, Tuple

import mysql.connector
import psycopg2
import sqlglot
from google import genai
from google.genai import types
from neo4j import GraphDatabase
from pymongo import MongoClient
from sqlglot.errors import ParseError

from config import (
    CASSANDRA_CONTAINER,
    CASSANDRA_KEYSPACE,
    Dialecto,
    MODELO_GEMINI,
    MONGO_DB,
    MONGO_URI,
    NEO4J_AUTH,
    NEO4J_URI,
    PATRONES_MYSQL,
    PATRONES_POSTGRES,
    SQL_CONFIG,
)

LogFn = Callable[[str], None]


def obtener_cliente_gemini() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Falta GEMINI_API_KEY en el archivo .env o variables de entorno.")
    return genai.Client(api_key=api_key)


def conectar_sql(dialecto: Dialecto, database_override: Optional[str] = None):
    cfg = dict(SQL_CONFIG[dialecto])
    if database_override:
        key = "dbname" if dialecto == "postgres" else "database"
        cfg[key] = database_override
    if dialecto == "postgres":
        return psycopg2.connect(**cfg)
    return mysql.connector.connect(**cfg)


def limpiar_bloques_codigo(texto: str) -> str:
    match = re.search(r"```(?:\w+)?\s*(.*?)```", texto, re.I | re.S)
    return match.group(1).strip() if match else texto.strip()


def limpiar_sql_para_deteccion(sql: str) -> str:
    limpio = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    limpio = re.sub(r"(?:--|#)[^\n]*", " ", limpio)
    limpio = re.sub(r"'(?:''|[^'])*'", "''", limpio)
    return limpio


# ==============================================================================
# PARSER DE SENTENCIAS CON SOPORTE PARA PROCEDIMIENTOS ALMACENADOS
# ==============================================================================
def dividir_sentencias_sql(sql: str, dialecto: Dialecto) -> List[str]:
    """
    Divide sentencias SQL respetando bloques de procedimientos almacenados:
    - En MySQL: respeta directivas DELIMITER // ... //
    - En PostgreSQL: respeta bloques dollar-quoted $$ ... $$
    """
    if dialecto == "mysql":
        sentencias: List[str] = []
        delimitador = ";"
        buffer: List[str] = []
        for linea in sql.splitlines():
            m = re.match(r"^\s*DELIMITER\s+(\S+)\s*$", linea, re.IGNORECASE)
            if m:
                delimitador = m.group(1)
                continue
            buffer.append(linea)
            acumulado = "\n".join(buffer).strip()
            if acumulado.endswith(delimitador):
                stmt = acumulado[: -len(delimitador)].strip()
                if stmt:
                    sentencias.append(stmt)
                buffer = []
        resto = "\n".join(buffer).strip()
        if resto:
            sentencias.append(resto)
        return sentencias

    # PostgreSQL: escaneo respetando comillas y bloques $tag$...$tag$
    sentencias = []
    actual: List[str] = []
    i, n = 0, len(sql)
    en_comilla_simple = False
    tag_dolar: Optional[str] = None

    while i < n:
        ch = sql[i]
        # Comentario de línea --
        if not en_comilla_simple and not tag_dolar and sql[i : i + 2] == "--":
            fin = sql.find("\n", i)
            i = n if fin == -1 else fin + 1
            continue
        # Comentario de bloque /* */
        if not en_comilla_simple and not tag_dolar and sql[i : i + 2] == "/*":
            fin = sql.find("*/", i + 2)
            i = n if fin == -1 else fin + 2
            continue
        # Comilla simple
        if not tag_dolar and ch == "'":
            en_comilla_simple = not en_comilla_simple
            actual.append(ch)
            i += 1
            continue
        # Bloque dollar-quoted ($tag$ o $$)
        if not en_comilla_simple and ch == "$":
            m = re.match(r"\$[a-zA-Z_]*\$", sql[i:])
            if m:
                etiqueta = m.group(0)
                if tag_dolar is None:
                    tag_dolar = etiqueta
                elif tag_dolar == etiqueta:
                    tag_dolar = None
                actual.append(etiqueta)
                i += len(etiqueta)
                continue
        # Fin de sentencia
        if not en_comilla_simple and not tag_dolar and ch == ";":
            stmt = "".join(actual).strip()
            if stmt:
                sentencias.append(stmt)
            actual = []
            i += 1
            continue

        actual.append(ch)
        i += 1

    resto = "".join(actual).strip()
    if resto:
        sentencias.append(resto)
    return sentencias


def es_procedimiento_o_funcion(stmt: str) -> bool:
    return bool(re.match(r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:PROCEDURE|FUNCTION|TRIGGER)\b", stmt, re.I))


def es_consulta_o_llamada(stmt: str) -> bool:
    return bool(re.match(r"^\s*(?:SELECT|WITH|CALL|SHOW)\b", stmt, re.I))




# ==============================================================================
# FASE 1: DETECCIÓN ESTRICTA, VALIDACIÓN EN DOCKER Y AUTOCORRECCIÓN
# ==============================================================================
def validar_sintaxis_estatica(sql: str, dialecto: Dialecto) -> Tuple[bool, Optional[str]]:
    sentencias = dividir_sentencias_sql(sql, dialecto)
    if not sentencias:
        return False, "El script está vacío."
    for stmt in sentencias:
        # Los procedimientos almacenados se validan directamente en el motor Docker
        if es_procedimiento_o_funcion(stmt):
            continue
        try:
            sqlglot.parse(stmt, read=dialecto)
        except ParseError as e:
            return False, f"[Sintaxis] {e}"
    return True, None


def detectar_dialecto(sql: str) -> Tuple[Dialecto, Dict[str, Any]]:
    limpio = limpiar_sql_para_deteccion(sql)
    p_mysql, p_pg = 0, 0
    h_mysql, h_pg = [], []

    for patron, peso, etq in PATRONES_MYSQL:
        if re.search(patron, limpio, re.I | re.S):
            p_mysql += peso
            h_mysql.append(f"{etq} (+{peso})")

    for patron, peso, etq in PATRONES_POSTGRES:
        if re.search(patron, limpio, re.I | re.S):
            p_pg += peso
            h_pg.append(f"{etq} (+{peso})")

    val_my, _ = validar_sintaxis_estatica(sql, "mysql")
    val_pg, _ = validar_sintaxis_estatica(sql, "postgres")
    if val_my and not val_pg:
        p_mysql += 4
        h_mysql.append("parseo exclusivo sqlglot (+4)")
    elif val_pg and not val_my:
        p_pg += 4
        h_pg.append("parseo exclusivo sqlglot (+4)")

    dialecto: Dialecto = "postgres" if p_pg > p_mysql else "mysql"
    return dialecto, {
        "dialecto": dialecto,
        "puntos_mysql": p_mysql,
        "puntos_postgres": p_pg,
        "hallazgos_mysql": h_mysql,
        "hallazgos_postgres": h_pg,
    }


def limpiar_sandbox_sql(dialecto: Dialecto) -> None:
    conn = conectar_sql(dialecto)
    try:
        conn.autocommit = True
        cur = conn.cursor()
        if dialecto == "postgres":
            cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        else:
            db = SQL_CONFIG["mysql"]["database"]
            cur.execute(f"DROP DATABASE IF EXISTS `{db}`;")
            cur.execute(f"CREATE DATABASE `{db}`;")
        cur.close()
    finally:
        conn.close()


def validar_en_docker(sql: str, dialecto: Dialecto) -> Tuple[bool, Optional[str]]:
    """Valida DDL, procedimientos almacenados y consultas contra el motor real en Docker."""
    sentencias = dividir_sentencias_sql(sql, dialecto)
    if dialecto == "postgres":
        conn = None
        try:
            conn = conectar_sql("postgres")
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
                for stmt in sentencias:
                    cur.execute(stmt)
            conn.rollback()
            return True, None
        except Exception as e:
            if conn:
                conn.rollback()
            return False, f"[PostgreSQL Docker] {e}"
        finally:
            if conn:
                conn.close()
    else:
        # En MySQL usamos una BD temporal de verificación porque los DDL hacen commit implícito
        conn = None
        try:
            conn = conectar_sql("mysql")
            conn.autocommit = True
            cur = conn.cursor()
            cur.execute("DROP DATABASE IF EXISTS sandbox_check;")
            cur.execute("CREATE DATABASE sandbox_check;")
            cur.execute("USE sandbox_check;")
            for stmt in sentencias:
                cur.execute(stmt)
                if cur.with_rows:
                    cur.fetchall()
            cur.execute("DROP DATABASE IF EXISTS sandbox_check;")
            cur.close()
            return True, None
        except Exception as e:
            return False, f"[MySQL Docker] {e}"
        finally:
            if conn and conn.is_connected():
                conn.close()


def agente_revisar_y_corregir(
    client: genai.Client,
    sql_original: str,
    dialecto: Dialecto,
    log: LogFn,
    max_reintentos: int = 3,
) -> str:
    ok, error = validar_sintaxis_estatica(sql_original, dialecto)
    if ok:
        ok, error = validar_en_docker(sql_original, dialecto)

    if ok:
        log(f"[Fase 1] Script válido en sintaxis y en {dialecto.upper()} Docker.")
        return sql_original.strip()

    log(f"[Fase 1] Error detectado: {error}")
    log("[Fase 1] Enviando error al Agente Corrector Gemini...")

    sql_actual = sql_original
    ultimo_error = error or ""

    for intento in range(1, max_reintentos + 1):
        prompt = f"""Eres un DBA experto en {dialecto.upper()}.
Corrige el siguiente script SQL (incluyendo tablas, llaves foráneas, procedimientos almacenados y consultas) para que ejecute sin errores en {dialecto.upper()}.
Si es MySQL con procedimientos almacenados, usa DELIMITER // antes del CREATE PROCEDURE y DELIMITER ; al final.
Si es PostgreSQL con procedimientos/funciones, usa bloques $$ ... $$ y LANGUAGE plpgsql.
Devuelve ÚNICAMENTE el código SQL corregido, sin explicaciones.

Error reportado:
{ultimo_error}

Script SQL:
```sql
{sql_actual}
```"""
        resp = client.models.generate_content(model=MODELO_GEMINI, contents=prompt)
        candidato = limpiar_bloques_codigo(resp.text or "")

        ok_sin, err_sin = validar_sintaxis_estatica(candidato, dialecto)
        if not ok_sin:
            sql_actual, ultimo_error = candidato, err_sin or ""
            log(f"  [Reintento {intento}/{max_reintentos}] Falló sintaxis: {err_sin}")
            continue

        ok_doc, err_doc = validar_en_docker(candidato, dialecto)
        if ok_doc:
            log(f"[Fase 1] Script corregido y verificado en Docker (intento {intento}).")
            return candidato

        sql_actual, ultimo_error = candidato, err_doc or ""
        log(f"  [Reintento {intento}/{max_reintentos}] Falló en Docker: {err_doc}")

    raise RuntimeError(f"No se pudo corregir el script tras {max_reintentos} intentos: {ultimo_error}")


# ==============================================================================
# FASE 2: MATERIALIZAR DDL/PROCEDIMIENTOS E INSPECCIONAR ESQUEMA
# ==============================================================================
def materializar_ddl_y_rutinas(sql_corregido: str, dialecto: Dialecto, log: LogFn) -> List[str]:
    """
    Aplica DDL y procedimientos almacenados en el sandbox limpio.
    Retorna la lista de consultas SELECT / CALL presentes en el script para ejecutarlas tras poblar.
    """
    limpiar_sandbox_sql(dialecto)
    sentencias = dividir_sentencias_sql(sql_corregido, dialecto)
    consultas_usuario: List[str] = []

    conn = conectar_sql(dialecto)
    try:
        cur = conn.cursor()
        aplicadas = 0
        for stmt in sentencias:
            if es_consulta_o_llamada(stmt):
                consultas_usuario.append(stmt)
                continue
            cur.execute(stmt)
            aplicadas += 1
        conn.commit()
        cur.close()
        log(f"[Fase 2] Materializadas {aplicadas} sentencias DDL/Procedimientos en {dialecto.upper()}.")
        log(f"[Fase 2] Consultas/CALL detectadas en el script: {len(consultas_usuario)}")
    except Exception as e:
        conn.rollback()
        raise RuntimeError(f"Error al materializar DDL/Procedimientos: {e}")
    finally:
        conn.close()

    return consultas_usuario


def inspeccionar_esquema(dialecto: Dialecto, log: LogFn) -> Dict[str, Any]:
    conn = conectar_sql(dialecto)
    esquema: Dict[str, Any] = {"tablas": {}, "relaciones": [], "procedimientos": []}
    try:
        cur = conn.cursor()
        if dialecto == "postgres":
            cur.execute("""
                SELECT table_name, column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name, ordinal_position;
            """)
            for tabla, col, tipo, nulo in cur.fetchall():
                esquema["tablas"].setdefault(tabla, {"columnas": [], "pk": []})
                esquema["tablas"][tabla]["columnas"].append(
                    {"nombre": col, "tipo": tipo, "nullable": nulo == "YES"}
                )
            cur.execute("""
                SELECT tc.table_name, kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                  ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = 'public';
            """)
            for tabla, col in cur.fetchall():
                if tabla in esquema["tablas"]:
                    esquema["tablas"][tabla]["pk"].append(col)
            cur.execute("""
                SELECT tc.table_name, kcu.column_name, ccu.table_name, ccu.column_name
                FROM information_schema.table_constraints AS tc
                JOIN information_schema.key_column_usage AS kcu
                  ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                JOIN information_schema.constraint_column_usage AS ccu
                  ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
                WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public';
            """)
            for t_o, c_o, t_d, c_d in cur.fetchall():
                esquema["relaciones"].append({
                    "desde_tabla": t_o, "desde_columna": c_o,
                    "hacia_tabla": t_d, "hacia_columna": c_d,
                })
            cur.execute("""
                SELECT routine_name, routine_type
                FROM information_schema.routines
                WHERE specific_schema = 'public';
            """)
            for nom, tipo in cur.fetchall():
                esquema["procedimientos"].append({"nombre": nom, "tipo": tipo})
        else:
            db = SQL_CONFIG["mysql"]["database"]
            cur.execute("""
                SELECT TABLE_NAME, COLUMN_NAME, DATA_TYPE, IS_NULLABLE, COLUMN_KEY
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = %s
                ORDER BY TABLE_NAME, ORDINAL_POSITION;
            """, (db,))
            for tabla, col, tipo, nulo, key in cur.fetchall():
                esquema["tablas"].setdefault(tabla, {"columnas": [], "pk": []})
                esquema["tablas"][tabla]["columnas"].append(
                    {"nombre": col, "tipo": tipo, "nullable": nulo == "YES"}
                )
                if key == "PRI":
                    esquema["tablas"][tabla]["pk"].append(col)
            cur.execute("""
                SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
                FROM information_schema.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL;
            """, (db,))
            for t_o, c_o, t_d, c_d in cur.fetchall():
                esquema["relaciones"].append({
                    "desde_tabla": t_o, "desde_columna": c_o,
                    "hacia_tabla": t_d, "hacia_columna": c_d,
                })
            cur.execute("""
                SELECT ROUTINE_NAME, ROUTINE_TYPE
                FROM information_schema.ROUTINES
                WHERE ROUTINE_SCHEMA = %s;
            """, (db,))
            for nom, tipo in cur.fetchall():
                esquema["procedimientos"].append({"nombre": nom, "tipo": tipo})
        cur.close()
    finally:
        conn.close()

    log(
        f"[Fase 2] Inspección: {len(esquema['tablas'])} tablas | "
        f"{len(esquema['relaciones'])} FKs | {len(esquema['procedimientos'])} procedimientos/funciones."
    )
    return esquema




# ==============================================================================
# FASE 3: POBLAR SQL Y EJECUTAR LAS CONSULTAS DEL SCRIPT
# ==============================================================================
def agente_poblar_sql(
    client: genai.Client,
    esquema: Dict[str, Any],
    dialecto: Dialecto,
    registros_por_tabla: int,
    log: LogFn,
    max_reintentos: int = 3,
) -> Dict[str, List[Dict[str, Any]]]:
    ultimo_error = ""
    for intento in range(1, max_reintentos + 1):
        prompt = f"""Eres un ingeniero de datos experto en {dialecto.upper()}.
Genera sentencias INSERT para poblar TODAS las tablas del esquema con {registros_por_tabla} registros realistas por tabla.
REGLAS:
1. Inserta primero tablas padre y luego tablas hijo respetando todas las llaves foráneas.
2. Usa IDs explícitos 1..{registros_por_tabla} para garantizar integridad referencial.
3. Si ya existen datos previos en el script, no dupliques llaves primarias.
4. Devuelve ÚNICAMENTE sentencias INSERT válidas para {dialecto.upper()}, sin explicaciones.

Esquema:
{json.dumps(esquema, indent=2, ensure_ascii=False)}

{f'Error anterior (corrígelo): {ultimo_error}' if ultimo_error else ''}
"""
        resp = client.models.generate_content(model=MODELO_GEMINI, contents=prompt)
        sql_inserts = limpiar_bloques_codigo(resp.text or "")

        conn = conectar_sql(dialecto)
        try:
            sentencias = dividir_sentencias_sql(sql_inserts, dialecto)
            cur = conn.cursor()
            for stmt in sentencias:
                cur.execute(stmt)
            conn.commit()
            cur.close()
            log(f"[Fase 3] {registros_por_tabla} registros/tabla insertados en {dialecto.upper()} (intento {intento}).")
            break
        except Exception as e:
            conn.rollback()
            ultimo_error = str(e)
            log(f"  [Poblador Reintento {intento}/{max_reintentos}] Error: {ultimo_error}")
            if intento == max_reintentos:
                raise RuntimeError(f"Error al poblar SQL: {ultimo_error}")
        finally:
            conn.close()

    datos: Dict[str, List[Dict[str, Any]]] = {}
    conn = conectar_sql(dialecto)
    try:
        cur = conn.cursor()
        for tabla in esquema["tablas"]:
            cur.execute(f"SELECT * FROM {tabla};")
            cols = [d[0] for d in cur.description]
            filas = [dict(zip(cols, fila)) for fila in cur.fetchall()]
            datos[tabla] = json.loads(json.dumps(filas, default=str))
        cur.close()
    finally:
        conn.close()
    return datos


def ejecutar_consultas_sql(
    consultas: List[str],
    esquema: Dict[str, Any],
    dialecto: Dialecto,
    log: LogFn,
) -> List[Dict[str, Any]]:
    """
    Ejecuta las consultas SELECT / CALL ingresadas en el script.
    Si el script no traía consultas explícitas, ejecuta SELECT * LIMIT 5 por tabla.
    """
    if not consultas:
        consultas = [f"SELECT * FROM {t} LIMIT 5" for t in esquema["tablas"]]

    resultados: List[Dict[str, Any]] = []
    conn = conectar_sql(dialecto)
    try:
        cur = conn.cursor()
        for q in consultas:
            try:
                cur.execute(q)
                if cur.description:
                    cols = [d[0] for d in cur.description]
                    filas = [dict(zip(cols, f)) for f in cur.fetchall()]
                    filas = json.loads(json.dumps(filas, default=str))
                else:
                    conn.commit()
                    filas = [{"mensaje": "Procedimiento/sentencia ejecutada correctamente (sin filas de retorno)."}]
                resultados.append({"consulta": q, "filas": filas})
            except Exception as e:
                conn.rollback()
                resultados.append({"consulta": q, "error": str(e), "filas": []})
        cur.close()
    finally:
        conn.close()

    log(f"[Fase 3] Ejecutadas {len(resultados)} consultas/procedimientos en {dialecto.upper()}.")
    return resultados


# ==============================================================================
# FASE 4: MONGODB (MIGRACIÓN + CONSULTAS EQUIVALENTES)
# ==============================================================================
def agente_migrar_y_consultar_mongodb(
    client: genai.Client,
    esquema: Dict[str, Any],
    datos_sql: Dict[str, List[Dict[str, Any]]],
    consultas_sql: List[str],
    log: LogFn,
) -> Dict[str, Any]:
    prompt = f"""Eres un arquitecto experto en MongoDB.
1. Diseña colecciones de MongoDB a partir del esquema y datos SQL (embebe relaciones 1:N fuertes y referencia N:M).
2. Traduce cada una de las consultas SQL dadas a su consulta equivalente en MongoDB (usando una colección y un pipeline de agregación de MongoDB válido en JSON).

Devuelve ÚNICAMENTE un JSON con esta estructura exacta:
{{
  "justificacion_modelado": "Breve explicación de qué se embebió y por qué",
  "colecciones": {{
    "nombre_coleccion": [ {{ ...documentos... }} ]
  }},
  "consultas_equivalentes": [
    {{
      "sql_original": "...",
      "coleccion": "nombre_coleccion",
      "pipeline": [ {{ "$match": {{}} }}, {{ "$limit": 5 }} ]
    }}
  ]
}}

Esquema SQL:
{json.dumps(esquema, indent=2, ensure_ascii=False)}

Datos SQL:
{json.dumps(datos_sql, indent=2, ensure_ascii=False)}

Consultas SQL a traducir:
{json.dumps(consultas_sql, indent=2, ensure_ascii=False)}
"""
    resp = client.models.generate_content(
        model=MODELO_GEMINI,
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    plan = json.loads(resp.text)

    mongo_client = MongoClient(MONGO_URI)
    db = mongo_client[MONGO_DB]

    resumen_cols = {}
    for nombre_col, docs in plan["colecciones"].items():
        col = db[nombre_col]
        col.drop()
        if docs:
            col.insert_many(docs)
        resumen_cols[nombre_col] = len(docs)

    resultados_consultas = []
    for item in plan.get("consultas_equivalentes", []):
        col_name = item["coleccion"]
        pipeline = item.get("pipeline", [])
        try:
            docs_res = list(db[col_name].aggregate(pipeline))
            docs_res = json.loads(json.dumps(docs_res, default=str))
            resultados_consultas.append({
                "sql_original": item["sql_original"],
                "consulta_mongo": f"db.{col_name}.aggregate({json.dumps(pipeline, ensure_ascii=False)})",
                "resultados": docs_res,
            })
        except Exception as e:
            resultados_consultas.append({
                "sql_original": item["sql_original"],
                "consulta_mongo": f"db.{col_name}.aggregate({json.dumps(pipeline, ensure_ascii=False)})",
                "error": str(e),
                "resultados": [],
            })

    mongo_client.close()
    log(f"[Fase 4 - MongoDB] Creadas {len(resumen_cols)} colecciones y ejecutadas {len(resultados_consultas)} consultas.")
    return {
        "justificacion": plan.get("justificacion_modelado", ""),
        "colecciones": resumen_cols,
        "consultas": resultados_consultas,
    }


# ==============================================================================
# FASE 5: APACHE CASSANDRA (VÍA DOCKER CQLSH + CONSULTAS EQUIVALENTES)
# ==============================================================================
def ejecutar_cql_docker(script_cql: str) -> str:
    res = subprocess.run(
        ["docker", "exec", "-i", CASSANDRA_CONTAINER, "cqlsh"],
        input=script_cql,
        text=True,
        capture_output=True,
    )
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or res.stdout.strip())
    return res.stdout.strip()


def agente_migrar_y_consultar_cassandra(
    client: genai.Client,
    esquema: Dict[str, Any],
    datos_sql: Dict[str, List[Dict[str, Any]]],
    consultas_sql: List[str],
    log: LogFn,
    max_reintentos: int = 3,
) -> Dict[str, Any]:
    ultimo_error = ""
    for intento in range(1, max_reintentos + 1):
        prompt = f"""Eres un arquitecto experto en Apache Cassandra (CQL 3).
1. Diseña tablas CQL desnormalizadas orientadas a consultas (sin JOINs ni FOREIGN KEYs).
2. Usa solo tipos CQL válidos: int, bigint, text, decimal, double, boolean, timestamp, uuid.
3. Traduce las consultas SQL dadas a sentencias SELECT válidas en CQL sobre tus tablas (usa ALLOW FILTERING solo si es estrictamente necesario).

Devuelve ÚNICAMENTE un JSON con esta estructura exacta:
{{
  "justificacion_modelado": "Breve explicación de partition keys y desnormalización",
  "create_tables": ["CREATE TABLE IF NOT EXISTS ...;"],
  "inserts": ["INSERT INTO ... VALUES (...);"],
  "consultas_cql": [
    {{
      "sql_original": "...",
      "cql": "SELECT * FROM ... LIMIT 5;"
    }}
  ]
}}

Esquema SQL:
{json.dumps(esquema, indent=2, ensure_ascii=False)}

Datos SQL:
{json.dumps(datos_sql, indent=2, ensure_ascii=False)}

Consultas SQL a traducir:
{json.dumps(consultas_sql, indent=2, ensure_ascii=False)}

{f'Error CQL anterior (corrígelo): {ultimo_error}' if ultimo_error else ''}
"""
        resp = client.models.generate_content(
            model=MODELO_GEMINI,
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        plan = json.loads(resp.text)

        script_carga = (
            f"DROP KEYSPACE IF EXISTS {CASSANDRA_KEYSPACE};\n"
            f"CREATE KEYSPACE {CASSANDRA_KEYSPACE} "
            f"WITH replication = {{'class': 'SimpleStrategy', 'replication_factor': 1}};\n"
            f"USE {CASSANDRA_KEYSPACE};\n"
            + "\n".join(plan["create_tables"]) + "\n"
            + "\n".join(plan["inserts"]) + "\n"
        )
        try:
            ejecutar_cql_docker(script_carga)
            resultados_cql = []
            for item in plan.get("consultas_cql", []):
                cql_q = item["cql"]
                try:
                    salida = ejecutar_cql_docker(f"USE {CASSANDRA_KEYSPACE};\n{cql_q}\n")
                    resultados_cql.append({
                        "sql_original": item["sql_original"],
                        "cql": cql_q,
                        "salida_cqlsh": salida,
                    })
                except Exception as e:
                    resultados_cql.append({
                        "sql_original": item["sql_original"],
                        "cql": cql_q,
                        "error": str(e),
                    })

            log(
                f"[Fase 5 - Cassandra] Creadas {len(plan['create_tables'])} tablas y "
                f"ejecutadas {len(resultados_cql)} consultas CQL."
            )
            return {
                "justificacion": plan.get("justificacion_modelado", ""),
                "tablas": plan["create_tables"],
                "consultas": resultados_cql,
            }
        except Exception as e:
            ultimo_error = str(e)
            log(f"  [Cassandra Reintento {intento}/{max_reintentos}] Error CQL: {ultimo_error}")
            if intento == max_reintentos:
                raise RuntimeError(f"Error al migrar a Cassandra: {ultimo_error}")
    return {}




# ==============================================================================
# FASE 6: NEO4J (GRAFO EN CYPHER + CONSULTAS EQUIVALENTES)
# ==============================================================================
def agente_migrar_y_consultar_neo4j(
    client: genai.Client,
    esquema: Dict[str, Any],
    datos_sql: Dict[str, List[Dict[str, Any]]],
    consultas_sql: List[str],
    log: LogFn,
    max_reintentos: int = 3,
) -> Dict[str, Any]:
    ultimo_error = ""
    for intento in range(1, max_reintentos + 1):
        prompt = f"""Eres un arquitecto experto en Neo4j (Cypher).
1. Convierte entidades en nodos (:Etiqueta) y llaves foráneas / tablas puente en relaciones dirigidas [:TIPO_RELACION].
2. Traduce las consultas SQL dadas a consultas Cypher (MATCH ... RETURN ...) que devuelvan resultados equivalentes.

REGLAS:
- Cada elemento en 'nodos' y 'relaciones' debe ser una sola sentencia Cypher sin punto y coma.
- Devuelve ÚNICAMENTE un JSON con esta estructura exacta:
{{
  "justificacion_modelado": "Breve explicación de nodos y relaciones",
  "nodos": ["CREATE (:Cliente {{id: 1, nombre: 'Ana'}})", "..."],
  "relaciones": ["MATCH (a:Cliente {{id: 1}}), (b:Pedido {{id: 1}}) CREATE (a)-[:REALIZO]->(b)"],
  "consultas_cypher": [
    {{
      "sql_original": "...",
      "cypher": "MATCH (n) RETURN n LIMIT 5"
    }}
  ]
}}

Esquema SQL:
{json.dumps(esquema, indent=2, ensure_ascii=False)}

Datos SQL:
{json.dumps(datos_sql, indent=2, ensure_ascii=False)}

Consultas SQL a traducir:
{json.dumps(consultas_sql, indent=2, ensure_ascii=False)}

{f'Error Cypher anterior (corrígelo): {ultimo_error}' if ultimo_error else ''}
"""
        resp = client.models.generate_content(
            model=MODELO_GEMINI,
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        plan = json.loads(resp.text)

        driver = GraphDatabase.driver(NEO4J_URI, auth=NEO4J_AUTH)
        try:
            with driver.session() as session:
                session.run("MATCH (n) DETACH DELETE n")
                for stmt in plan["nodos"]:
                    session.run(stmt)
                for stmt in plan["relaciones"]:
                    session.run(stmt)

                resultados_cypher = []
                for item in plan.get("consultas_cypher", []):
                    cypher_q = item["cypher"]
                    try:
                        records = [r.data() for r in session.run(cypher_q)]
                        records = json.loads(json.dumps(records, default=str))
                        resultados_cypher.append({
                            "sql_original": item["sql_original"],
                            "cypher": cypher_q,
                            "resultados": records,
                        })
                    except Exception as e:
                        resultados_cypher.append({
                            "sql_original": item["sql_original"],
                            "cypher": cypher_q,
                            "error": str(e),
                            "resultados": [],
                        })

            log(
                f"[Fase 6 - Neo4j] Creados {len(plan['nodos'])} nodos, "
                f"{len(plan['relaciones'])} relaciones y {len(resultados_cypher)} consultas Cypher."
            )
            return {
                "justificacion": plan.get("justificacion_modelado", ""),
                "nodos": len(plan["nodos"]),
                "relaciones": len(plan["relaciones"]),
                "consultas": resultados_cypher,
            }
        except Exception as e:
            ultimo_error = str(e)
            log(f"  [Neo4j Reintento {intento}/{max_reintentos}] Error Cypher: {ultimo_error}")
            if intento == max_reintentos:
                raise RuntimeError(f"Error al migrar a Neo4j: {ultimo_error}")
        finally:
            driver.close()
    return {}




# ==============================================================================
# ORQUESTADOR COMPLETO PARA INVOCAR DESDE LA INTERFAZ GRÁFICA
# ==============================================================================
def ejecutar_pipeline_completo(
    sql_original: str,
    registros_por_tabla: int,
    log: LogFn,
) -> Dict[str, Any]:
    client = obtener_cliente_gemini()

    # 1. Detectar dialecto
    dialecto, detalles = detectar_dialecto(sql_original)
    log(f"Dialecto detectado: {dialecto.upper()} (MySQL={detalles['puntos_mysql']} pts, Postgres={detalles['puntos_postgres']} pts)")


# 2. Validar y corregir
    sql_corregido = agente_revisar_y_corregir(client, sql_original, dialecto, log)

    # 3. Materializar DDL/Procedimientos e inspeccionar
    consultas_usuario = materializar_ddl_y_rutinas(sql_corregido, dialecto, log)
    esquema = inspeccionar_esquema(dialecto, log)

    # 4. Poblar SQL y ejecutar las consultas del script
    datos_sql = agente_poblar_sql(client, esquema, dialecto, registros_por_tabla, log)
    resultados_sql = ejecutar_consultas_sql(consultas_usuario, esquema, dialecto, log)
    lista_consultas_efectivas = [r["consulta"] for r in resultados_sql]

    # 5. Migrar y consultar en MongoDB, Cassandra y Neo4j
    res_mongo = agente_migrar_y_consultar_mongodb(client, esquema, datos_sql, lista_consultas_efectivas, log)
    res_cassandra = agente_migrar_y_consultar_cassandra(client, esquema, datos_sql, lista_consultas_efectivas, log)
    res_neo4j = agente_migrar_y_consultar_neo4j(client, esquema, datos_sql, lista_consultas_efectivas, log)

    log("\n=== PIPELINE POLÍGLOTA COMPLETADO CON ÉXITO ===")
    return {
        "detalles_dialecto": detalles,
        "sql_corregido": sql_corregido,
        "esquema": esquema,
        "resultados_sql": resultados_sql,
        "mongodb": res_mongo,
        "cassandra": res_cassandra,
        "neo4j": res_neo4j,
    }