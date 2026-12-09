"""FASE 2 - Agente de materialización e inspección de relaciones.

Aplica el DDL corregido en la base sandbox y lee el catálogo del sistema
(information_schema) para obtener tablas, tipos, PK, UNIQUE, CHECK y FK reales.
"""
import re
from collections import defaultdict
from typing import Any, Callable, Dict, List

from conexiones import sql as capa_sql
from conexiones.sql import Dialecto

from .fase1_deteccion_correccion import consumir_resultados_mysql
from .utilidades_sql import es_consulta, es_dml, resumen_sentencia, sanear_para_sandbox

Log = Callable[..., None]


def materializar(sql_corregido: str, dialecto: Dialecto, log: Log) -> Dict[str, List[str]]:
    """Crea el esquema real. Las consultas (SELECT/CALL) se guardan para después del poblado
    y el DML del script (INSERT/UPDATE...) se omite para que el poblado sea EXACTO."""
    capa_sql.reiniciar_sandbox(dialecto)
    sentencias, _ = sanear_para_sandbox(sql_corregido, dialecto)
    consultas, omitidas, aplicadas = [], [], 0
    with capa_sql.conexion(dialecto) as conn:
        cur = conn.cursor()
        try:
            for stmt in sentencias:
                if es_consulta(stmt):
                    consultas.append(stmt)
                    continue
                if es_dml(stmt):
                    omitidas.append(stmt)
                    continue
                cur.execute(stmt)
                if dialecto == "mysql":
                    consumir_resultados_mysql(cur)
                aplicadas += 1
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise RuntimeError(f"Error al materializar «{resumen_sentencia(stmt)}»: {e}")
        finally:
            cur.close()
    log(f"Materializadas {aplicadas} sentencias DDL/rutinas en la base sandbox.", "ok")
    if omitidas:
        log(f"Se omitieron {len(omitidas)} sentencias DML del script original para que el poblado tenga la cantidad exacta pedida.", "aviso")
    if consultas:
        log(f"{len(consultas)} consultas SELECT/CALL del script se ejecutarán después del poblado.")
    return {"consultas": consultas, "dml_omitido": omitidas}


# ---------------------------------------------------------------- inspección
SQL_PG = {
    "columnas": """
        SELECT c.table_name, c.column_name, c.data_type, c.udt_name, c.is_nullable,
               c.character_maximum_length, c.numeric_precision, c.numeric_scale,
               c.column_default, c.is_identity, c.identity_generation, c.is_generated
        FROM information_schema.columns c
        JOIN information_schema.tables t
          ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position""",
    "restricciones": """
        SELECT tc.table_name, tc.constraint_name, tc.constraint_type, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
         AND kcu.table_name = tc.table_name
        WHERE tc.table_schema = 'public' AND tc.constraint_type IN ('PRIMARY KEY', 'UNIQUE')
        ORDER BY tc.table_name, tc.constraint_name, kcu.ordinal_position""",
    "fks": """
        SELECT kcu.constraint_name, kcu.table_name, kcu.column_name,
               kcu2.table_name, kcu2.column_name, rc.delete_rule
        FROM information_schema.referential_constraints rc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_name = rc.constraint_name AND kcu.constraint_schema = rc.constraint_schema
        JOIN information_schema.key_column_usage kcu2
          ON kcu2.constraint_name = rc.unique_constraint_name
         AND kcu2.constraint_schema = rc.unique_constraint_schema
         AND kcu2.ordinal_position = kcu.position_in_unique_constraint
        WHERE kcu.table_schema = 'public'
        ORDER BY kcu.table_name, kcu.constraint_name, kcu.ordinal_position""",
    "checks": """
        SELECT tc.table_name, cc.check_clause
        FROM information_schema.table_constraints tc
        JOIN information_schema.check_constraints cc
          ON cc.constraint_name = tc.constraint_name AND cc.constraint_schema = tc.constraint_schema
        WHERE tc.table_schema = 'public' AND tc.constraint_type = 'CHECK'
          AND cc.check_clause NOT LIKE '%IS NOT NULL'""",
    "rutinas": """
        SELECT routine_name, routine_type FROM information_schema.routines
        WHERE specific_schema = 'public' ORDER BY routine_name""",
    "enums": """
        SELECT t.typname, e.enumlabel FROM pg_type t
        JOIN pg_enum e ON e.enumtypid = t.oid ORDER BY t.typname, e.enumsortorder""",
}

SQL_MY = {
    "columnas": """
        SELECT c.TABLE_NAME, c.COLUMN_NAME, c.DATA_TYPE, c.COLUMN_TYPE, c.IS_NULLABLE,
               c.CHARACTER_MAXIMUM_LENGTH, c.NUMERIC_PRECISION, c.NUMERIC_SCALE,
               c.COLUMN_DEFAULT, c.EXTRA
        FROM information_schema.COLUMNS c
        JOIN information_schema.TABLES t
          ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
        WHERE c.TABLE_SCHEMA = %s AND t.TABLE_TYPE = 'BASE TABLE'
        ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION""",
    "restricciones": """
        SELECT tc.TABLE_NAME, tc.CONSTRAINT_NAME, tc.CONSTRAINT_TYPE, kcu.COLUMN_NAME
        FROM information_schema.TABLE_CONSTRAINTS tc
        JOIN information_schema.KEY_COLUMN_USAGE kcu
          ON kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME AND kcu.TABLE_SCHEMA = tc.TABLE_SCHEMA
         AND kcu.TABLE_NAME = tc.TABLE_NAME
        WHERE tc.TABLE_SCHEMA = %s AND tc.CONSTRAINT_TYPE IN ('PRIMARY KEY', 'UNIQUE')
        ORDER BY tc.TABLE_NAME, tc.CONSTRAINT_NAME, kcu.ORDINAL_POSITION""",
    "fks": """
        SELECT k.CONSTRAINT_NAME, k.TABLE_NAME, k.COLUMN_NAME,
               k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME, r.DELETE_RULE
        FROM information_schema.KEY_COLUMN_USAGE k
        JOIN information_schema.REFERENTIAL_CONSTRAINTS r
          ON r.CONSTRAINT_NAME = k.CONSTRAINT_NAME AND r.CONSTRAINT_SCHEMA = k.TABLE_SCHEMA
         AND r.TABLE_NAME = k.TABLE_NAME
        WHERE k.TABLE_SCHEMA = %s AND k.REFERENCED_TABLE_NAME IS NOT NULL
        ORDER BY k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION""",
    "checks": """
        SELECT tc.TABLE_NAME, cc.CHECK_CLAUSE
        FROM information_schema.TABLE_CONSTRAINTS tc
        JOIN information_schema.CHECK_CONSTRAINTS cc
          ON cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME AND cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA
        WHERE tc.TABLE_SCHEMA = %s AND tc.CONSTRAINT_TYPE = 'CHECK'""",
    "rutinas": """
        SELECT ROUTINE_NAME, ROUTINE_TYPE FROM information_schema.ROUTINES
        WHERE ROUTINE_SCHEMA = %s ORDER BY ROUTINE_NAME""",
}


def _texto(v):
    return v.decode() if isinstance(v, (bytes, bytearray)) else v


def inspeccionar(dialecto: Dialecto, log: Log) -> Dict[str, Any]:
    tablas: Dict[str, Dict[str, Any]] = {}
    relaciones: List[Dict[str, Any]] = []
    rutinas: List[Dict[str, str]] = []
    consultas = SQL_PG if dialecto == "postgres" else SQL_MY
    params = None if dialecto == "postgres" else (capa_sql.nombre_bd("mysql"),)

    with capa_sql.conexion(dialecto) as conn:
        cur = conn.cursor()

        enums: Dict[str, List[str]] = defaultdict(list)
        if dialecto == "postgres":
            cur.execute(consultas["enums"])
            for tipo, etiqueta in cur.fetchall():
                enums[tipo].append(etiqueta)

        cur.execute(consultas["columnas"], params)
        for fila in cur.fetchall():
            fila = [_texto(v) for v in fila]
            if dialecto == "postgres":
                (t, col, tipo, udt, nulo, largo, prec, esc, defecto, identidad, gen_ident, generada) = fila
                autoinc = identidad == "YES" or (defecto or "").startswith("nextval(")
                columna = {
                    "nombre": col, "tipo": tipo, "tipo_completo": udt if tipo in ("USER-DEFINED", "ARRAY") else tipo,
                    "udt": udt, "valores_enum": enums.get(udt, []),
                    "identidad_always": gen_ident == "ALWAYS", "generada": generada == "ALWAYS",
                }
            else:
                (t, col, tipo, tipo_col, nulo, largo, prec, esc, defecto, extra) = fila
                extra = (extra or "").lower()
                autoinc = "auto_increment" in extra
                enum_vals = re.findall(r"'((?:[^']|'')*)'", tipo_col or "") if (tipo or "").lower() in ("enum", "set") else []
                columna = {
                    "nombre": col, "tipo": (tipo or "").lower(), "tipo_completo": tipo_col,
                    "valores_enum": enum_vals, "unsigned": "unsigned" in (tipo_col or ""),
                    "identidad_always": False, "generada": "generated" in extra,
                }
            columna.update({
                "nullable": nulo == "YES",
                "longitud": int(largo) if largo is not None else None,
                "precision": int(prec) if prec is not None else None,
                "escala": int(esc) if esc is not None else None,
                "por_defecto": defecto,
                "autoincremental": autoinc,
            })
            tablas.setdefault(t, {"columnas": [], "pk": [], "unicos": [], "checks": []})["columnas"].append(columna)

        cur.execute(consultas["restricciones"], params)
        grupos: Dict[tuple, List[str]] = defaultdict(list)
        for t, nombre, tipo, col in cur.fetchall():
            grupos[(_texto(t), _texto(nombre), _texto(tipo))].append(_texto(col))
        for (t, _, tipo), cols in grupos.items():
            if t not in tablas:
                continue
            if tipo == "PRIMARY KEY":
                tablas[t]["pk"] = cols
            else:
                tablas[t]["unicos"].append(cols)

        cur.execute(consultas["fks"], params)
        fks: Dict[tuple, Dict[str, Any]] = {}
        for nombre, t, col, t_ref, col_ref, regla in cur.fetchall():
            nombre, t, col, t_ref, col_ref = map(_texto, (nombre, t, col, t_ref, col_ref))
            fk = fks.setdefault((t, nombre), {
                "nombre": nombre, "desde_tabla": t, "desde_columnas": [],
                "hacia_tabla": t_ref, "hacia_columnas": [], "on_delete": _texto(regla),
            })
            fk["desde_columnas"].append(col)
            fk["hacia_columnas"].append(col_ref)
        relaciones = list(fks.values())

        try:
            cur.execute(consultas["checks"], params)
            for t, clausula in cur.fetchall():
                t = _texto(t)
                if t in tablas:
                    tablas[t]["checks"].append(_texto(clausula))
        except Exception:  # MySQL < 8.0.16 no expone CHECK_CONSTRAINTS
            conn.rollback()

        cur.execute(consultas["rutinas"], params)
        rutinas = [{"nombre": _texto(n), "tipo": _texto(tp)} for n, tp in cur.fetchall()]
        cur.close()

    for t, info in tablas.items():
        posicion = {c["nombre"]: i for i, c in enumerate(info["columnas"])}
        info["fks"] = sorted((r for r in relaciones if r["desde_tabla"] == t), key=lambda r: posicion.get(r["desde_columnas"][0], 0))
        cols_fk = {c for r in info["fks"] for c in r["desde_columnas"]}
        info["es_puente"] = es_tabla_puente(info, relaciones, t, cols_fk)

    esquema = {
        "dialecto": dialecto,
        "tablas": tablas,
        "relaciones": relaciones,
        "rutinas": rutinas,
        "orden_topologico": orden_topologico(tablas, relaciones),
    }
    log(
        f"information_schema: {len(tablas)} tablas, {sum(len(i['columnas']) for i in tablas.values())} columnas, "
        f"{sum(1 for i in tablas.values() if i['pk'])} PK, {len(relaciones)} FK, {len(rutinas)} rutinas.", "ok")
    sin_pk = [t for t, i in tablas.items() if not i["pk"]]
    if sin_pk:
        log(f"Tablas sin PRIMARY KEY: {', '.join(sin_pk)}", "aviso")
    return esquema


def es_tabla_puente(info: Dict[str, Any], relaciones: List[Dict[str, Any]], tabla: str, cols_fk: set) -> bool:
    """Tabla puente N:M: ≥2 FK hacia tablas distintas, nadie la referencia y su PK
    está formada por las FK (o casi todas sus columnas son FK)."""
    destinos = {r["hacia_tabla"] for r in info["fks"] if r["hacia_tabla"] != tabla}
    if len(destinos) < 2:
        return False
    if any(r["hacia_tabla"] == tabla and r["desde_tabla"] != tabla for r in relaciones):
        return False
    pk = set(info["pk"])
    otras = [c["nombre"] for c in info["columnas"] if c["nombre"] not in cols_fk and c["nombre"] not in pk]
    unico_compuesto_fk = any(len(u) >= 2 and set(u) <= cols_fk for u in info["unicos"])
    return (bool(pk) and pk <= cols_fk) or unico_compuesto_fk or not otras


def orden_topologico(tablas: Dict[str, Any], relaciones: List[Dict[str, Any]]) -> List[str]:
    """Padres antes que hijos (Kahn). Los ciclos se rompen eligiendo la tabla con menos dependencias pendientes."""
    deps = {t: set() for t in tablas}
    for r in relaciones:
        if r["desde_tabla"] in deps and r["hacia_tabla"] in deps and r["desde_tabla"] != r["hacia_tabla"]:
            deps[r["desde_tabla"]].add(r["hacia_tabla"])
    orden: List[str] = []
    pendientes = dict(deps)
    while pendientes:
        listas = sorted(t for t, d in pendientes.items() if not (d - set(orden)))
        if not listas:
            listas = [min(pendientes, key=lambda t: (len(pendientes[t] - set(orden)), t))]
        for t in listas:
            orden.append(t)
            pendientes.pop(t)
    return orden
