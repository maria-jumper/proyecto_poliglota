"""FASE 5 - Agente de migración columnar (Apache Cassandra).

Modelo query-driven y desnormalizado (sin JOIN ni FK):
- Por cada entidad: tabla <t>_por_<pk> con la PK original como clave de partición
  (consulta: "obtener <t> por su id").
- Por cada llave foránea hijo→padre: tabla <hijo>_por_<padre> cuya clave de
  partición es la FK y cuyas columnas de agrupamiento (clustering) son la PK del
  hijo (consulta: "listar los <hijo> de un <padre>"), copiando columnas del padre
  para no necesitar JOIN.
- Las tablas puente N:M generan dos tablas, una por cada sentido de consulta.
Gemini puede sugerir columnas de agrupamiento adicionales (p. ej. fecha DESC);
el agente valida que existan y que la clave primaria siga siendo única.
"""
import re
from collections import Counter
from typing import Any, Callable, Dict, List, Optional

from conexiones.config import CASSANDRA_KEYSPACE
from conexiones.nosql import ErrorCQL, ejecutar_cqlsh

from . import gemini
from .conversion import literal_cql, tipo_cql
from .generador_valores import singular

Log = Callable[..., None]
KS = CASSANDRA_KEYSPACE


def _id(nombre: str) -> str:
    limpio = re.sub(r"[^a-z0-9_]", "_", nombre.lower()).strip("_") or "t"
    if limpio[0].isdigit():
        limpio = "t_" + limpio
    return limpio[:48]


def _q(nombre: str) -> str:
    return f'"{_id(nombre)}"'


def disenar(esquema: Dict[str, Any], datos: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    tablas = esquema["tablas"]
    disenos: List[Dict[str, Any]] = []
    usados = Counter()

    def nombre_unico(base: str) -> str:
        base = _id(base)
        usados[base] += 1
        return base if usados[base] == 1 else _id(f"{base[:44]}_{usados[base]}")

    for t, info in tablas.items():
        if info["es_puente"]:
            continue
        pk = info["pk"] or [info["columnas"][0]["nombre"]]
        columnas = [{"nombre": _id(c["nombre"]), "origen": ("hijo", c["nombre"]), "tipo": tipo_cql(c)} for c in info["columnas"]]
        disenos.append({
            "nombre": nombre_unico(f"{t}_por_{'_'.join(pk)}"), "origen": t, "tipo": "entidad", "fk": None,
            "consulta": f"Obtener un registro de {t} por {', '.join(pk)}",
            "partition_key": [_id(c) for c in pk],
            "clustering_key": [_id(c["nombre"]) for c in info["columnas"] if c["nombre"] not in pk] if not info["pk"] else [],
            "orden": {}, "columnas": columnas,
        })

    for fk in esquema["relaciones"]:
        hijo, padre = fk["desde_tabla"], fk["hacia_tabla"]
        ih, ip = tablas[hijo], tablas[padre]
        dup = sum(1 for f in ih["fks"] if f["hacia_tabla"] == padre) > 1
        sufijo = "_".join(fk["desde_columnas"]) if (dup or hijo == padre) else singular(padre)
        columnas = [{"nombre": _id(c["nombre"]), "origen": ("hijo", c["nombre"]), "tipo": tipo_cql(c)} for c in ih["columnas"]]
        existentes = {c["nombre"] for c in columnas}
        if hijo != padre:
            pref = _id(singular(padre))
            for c in ip["columnas"]:
                if c["nombre"] in ip["pk"]:
                    continue
                nom = _id(f"{pref}_{c['nombre']}")
                while nom in existentes:
                    nom = _id(nom + "_p")
                existentes.add(nom)
                columnas.append({"nombre": nom, "origen": ("padre", c["nombre"]), "tipo": tipo_cql(c)})
        particion = [_id(c) for c in fk["desde_columnas"]]
        clustering = [_id(c) for c in (ih["pk"] or [x["nombre"] for x in ih["columnas"]]) if _id(c) not in particion]
        disenos.append({
            "nombre": nombre_unico(f"{hijo}_por_{sufijo}"), "origen": hijo, "tipo": "relacion", "fk": fk,
            "consulta": f"Listar {hijo} de un {singular(padre)} dado (sin JOIN: incluye columnas de {padre})",
            "partition_key": particion, "clustering_key": clustering, "orden": {}, "columnas": columnas,
        })
    return disenos


def ajustar_con_gemini(disenos: List[Dict[str, Any]], log: Log) -> str:
    relaciones = [d for d in disenos if d["tipo"] == "relacion"]
    if not relaciones:
        return ""
    resumen = [{"tabla_cql": d["nombre"], "consulta": d["consulta"], "partition_key": d["partition_key"],
                "clustering_key": d["clustering_key"], "columnas": [f"{c['nombre']}:{c['tipo']}" for c in d["columnas"]]} for d in relaciones]
    prompt = f"""Eres experto en modelado query-driven de Apache Cassandra. Estas tablas desnormalizadas responden "listar hijos por padre".
Para cada una puedes proponer UNA columna de agrupamiento adicional (que vaya ANTES de las actuales, p. ej. una fecha para ordenar DESC)
y redactar la consulta de negocio que resuelve. No cambies la clave de partición.
Responde SOLO JSON: {{"justificacion_general": "...", "ajustes": [{{"tabla_cql": "...", "clustering_extra": "columna o null", "orden": "ASC|DESC", "consulta": "..."}}]}}
Tablas: {resumen}"""
    respuesta = gemini.intentar_json(prompt, log)
    if not isinstance(respuesta, dict):
        return ""
    por_nombre = {d["nombre"]: d for d in relaciones}
    for a in respuesta.get("ajustes", []) if isinstance(respuesta.get("ajustes"), list) else []:
        d = por_nombre.get(str(a.get("tabla_cql")))
        if not d:
            continue
        extra = a.get("clustering_extra")
        cols = {c["nombre"]: c for c in d["columnas"]}
        if extra and extra in cols and cols[extra]["origen"][0] == "hijo" and extra not in d["partition_key"] + d["clustering_key"] \
                and cols[extra]["tipo"] in ("date", "timestamp", "int", "bigint", "decimal", "double", "float", "text"):
            d["clustering_key"] = [extra] + d["clustering_key"]
            if str(a.get("orden", "")).upper() == "DESC":
                d["orden"][extra] = "DESC"
        if a.get("consulta"):
            d["consulta"] = str(a["consulta"])[:200]
    return str(respuesta.get("justificacion_general", ""))


def _ddl(d: Dict[str, Any]) -> str:
    cols = ", ".join(f'{_q(c["nombre"])} {c["tipo"]}' for c in d["columnas"])
    pk = "(" + ", ".join(_q(c) for c in d["partition_key"]) + ")"
    if d["clustering_key"]:
        pk += ", " + ", ".join(_q(c) for c in d["clustering_key"])
    sql = f"CREATE TABLE {KS}.{_q(d['nombre'])} ({cols}, PRIMARY KEY ({pk}))"
    if d["orden"]:
        orden = ", ".join(f'{_q(c)} {d["orden"].get(c, "ASC")}' for c in d["clustering_key"])
        sql += f" WITH CLUSTERING ORDER BY ({orden})"
    return sql + ";"


def _filas(d: Dict[str, Any], esquema, datos) -> List[Dict[str, Any]]:
    filas_hijo = datos[d["origen"]]
    if d["tipo"] == "entidad":
        return [{c["nombre"]: f[c["origen"][1]] for c in d["columnas"]} for f in filas_hijo]
    fk = d["fk"]
    indice = {tuple(p[c] for c in fk["hacia_columnas"]): p for p in datos[fk["hacia_tabla"]]}
    salida = []
    for f in filas_hijo:
        clave = tuple(f[c] for c in fk["desde_columnas"])
        if None in clave:
            continue
        padre = indice.get(clave, {})
        salida.append({c["nombre"]: (f[c["origen"][1]] if c["origen"][0] == "hijo" else padre.get(c["origen"][1])) for c in d["columnas"]})
    return salida


def _insert(d: Dict[str, Any], fila: Dict[str, Any]) -> Optional[str]:
    claves = d["partition_key"] + d["clustering_key"]
    if any(fila.get(k) is None for k in claves):
        return None
    cols = [c for c in d["columnas"] if fila.get(c["nombre"]) is not None]
    return (f"INSERT INTO {KS}.{_q(d['nombre'])} ({', '.join(_q(c['nombre']) for c in cols)}) "
            f"VALUES ({', '.join(literal_cql(fila[c['nombre']], c['tipo']) for c in cols)});")


def migrar(esquema: Dict[str, Any], datos: Dict[str, List[Dict[str, Any]]], log: Log) -> Dict[str, Any]:
    disenos = disenar(esquema, datos)
    justificacion_ia = ajustar_con_gemini(disenos, log)

    script = [f"DROP KEYSPACE IF EXISTS {KS};",
              f"CREATE KEYSPACE {KS} WITH replication = {{'class': 'SimpleStrategy', 'replication_factor': 1}};"]
    esperados: Dict[str, int] = {}
    ddls: Dict[str, str] = {}
    for d in disenos:
        ddls[d["nombre"]] = _ddl(d)
        script.append(ddls[d["nombre"]])
    for d in disenos:
        inserts = [i for i in (_insert(d, f) for f in _filas(d, esquema, datos)) if i]
        esperados[d["nombre"]] = len(inserts)
        script.extend(inserts)

    log(f"Cassandra: cargando {len(disenos)} tablas CQL ({sum(esperados.values())} filas) con cqlsh en Docker...")
    try:
        ejecutar_cqlsh("\n".join(script) + "\n")
    except ErrorCQL as e:
        raise RuntimeError(f"cqlsh rechazó la carga: {e}")

    consultas_cnt = "\n".join(f"SELECT COUNT(*) FROM {KS}.{_q(d['nombre'])};" for d in disenos)
    salida = ejecutar_cqlsh(consultas_cnt + "\n")
    conteos = [int(x) for x in re.findall(r"count\s*\n\s*-+\s*\n\s*(\d+)", salida)]
    verificacion = []
    for d, n in zip(disenos, conteos + [None] * (len(disenos) - len(conteos))):
        verificacion.append({"tabla": d["nombre"], "esperadas": esperados[d["nombre"]], "en_cassandra": n, "ok": n == esperados[d["nombre"]]})

    ejemplos = []
    for d in disenos[: 8]:
        filas = _filas(d, esquema, datos)
        if not filas:
            continue
        f0 = filas[0]
        tipos = {c["nombre"]: c["tipo"] for c in d["columnas"]}
        where = " AND ".join(f"{_q(k)} = {literal_cql(f0[k], tipos[k])}" for k in d["partition_key"])
        cql = f"SELECT * FROM {KS}.{_q(d['nombre'])} WHERE {where} LIMIT 5;"
        try:
            ejemplos.append({"tabla": d["nombre"], "consulta": d["consulta"], "cql": cql, "salida": ejecutar_cqlsh(cql + "\n").strip()})
        except ErrorCQL as e:
            ejemplos.append({"tabla": d["nombre"], "consulta": d["consulta"], "cql": cql, "error": str(e)})

    ok = all(v["ok"] for v in verificacion)
    log(f"Cassandra: keyspace {KS} con {len(disenos)} tablas; verificación COUNT(*): {'OK' if ok else 'con diferencias'}.", "ok" if ok else "aviso")
    return {
        "keyspace": KS, "justificacion": justificacion_ia, "origen_plan": "Gemini + validación" if justificacion_ia else "heurística",
        "tablas": [{"nombre": d["nombre"], "origen": d["origen"], "tipo": d["tipo"], "consulta": d["consulta"],
                    "partition_key": d["partition_key"], "clustering_key": d["clustering_key"],
                    "orden": d["orden"], "cql": ddls[d["nombre"]]} for d in disenos],
        "verificacion": verificacion, "verificacion_ok": ok, "ejemplos": ejemplos,
    }
