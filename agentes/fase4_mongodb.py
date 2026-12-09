"""FASE 4 - Agente de migración documental (MongoDB).

Decide, a partir de las relaciones reales del catálogo, qué entidades se
EMBEBEN como subdocumentos (1:N fuertes, la hija solo pertenece a ese padre y
nadie más la referencia) y cuáles se REFERENCIAN por identificador (N:M,
entidades independientes o referenciadas por otras tablas, auto-relaciones).
Gemini puede proponer el plan; el agente lo valida contra el esquema y, si una
decisión es inconsistente, aplica su propia regla.
"""
import json
from collections import defaultdict
from typing import Any, Callable, Dict, List, Tuple

from conexiones.config import MONGO_DB
from conexiones.nosql import base_mongo, cliente_mongo

from . import gemini
from .conversion import a_json, a_mongo

Log = Callable[..., None]


def _clave(fk: Dict[str, Any]) -> str:
    return f"{fk['desde_tabla']}.{fk['nombre']}"


def _entrantes(esquema, tabla) -> List[Dict[str, Any]]:
    return [r for r in esquema["relaciones"] if r["hacia_tabla"] == tabla and r["desde_tabla"] != tabla]


def plan_heuristico(esquema: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    plan: Dict[str, Dict[str, str]] = {}
    embebida_en: Dict[str, str] = {}
    for fk in esquema["relaciones"]:
        hijo, padre = fk["desde_tabla"], fk["hacia_tabla"]
        info = esquema["tablas"][hijo]
        fks_externas = [f for f in info["fks"] if f["hacia_tabla"] != hijo]
        if hijo == padre:
            plan[_clave(fk)] = {"estrategia": "referencia", "motivo": f"Auto-relación jerárquica en {hijo}: se guarda el id del registro padre para no anidar niveles indefinidos."}
        elif info["es_puente"]:
            dueno = fks_externas[0]["hacia_tabla"]
            if padre == dueno and hijo not in embebida_en:
                embebida_en[hijo] = padre
                otros = ", ".join(f["hacia_tabla"] for f in fks_externas if f["hacia_tabla"] != dueno)
                plan[_clave(fk)] = {"estrategia": "embebido", "motivo": f"Relación N:M ({hijo}): cada documento de {padre} lleva un arreglo con los ids de {otros} y los atributos propios de la relación (referencia por identificador hacia {otros})."}
            else:
                plan[_clave(fk)] = {"estrategia": "referencia", "motivo": f"Relación N:M: {padre} es una entidad independiente; se referencia por su _id desde el arreglo {hijo} dentro de {dueno}."}
        elif _entrantes(esquema, hijo):
            quien = ", ".join(sorted({r['desde_tabla'] for r in _entrantes(esquema, hijo)}))
            plan[_clave(fk)] = {"estrategia": "referencia", "motivo": f"{hijo} es referenciada por {quien}; se mantiene como colección propia y guarda el id de {padre}."}
        elif hijo not in embebida_en and fk is fks_externas[0]:
            embebida_en[hijo] = padre
            unica = set(info["pk"]) == set(fk["desde_columnas"]) or any(set(u) == set(fk["desde_columnas"]) for u in info["unicos"])
            plan[_clave(fk)] = {"estrategia": "embebido", "motivo": (
                f"Relación 1:1 fuerte: cada {padre} tiene a lo sumo un {hijo}; se embebe como subdocumento." if unica else
                f"Relación 1:N fuerte: los registros de {hijo} solo existen dentro de su {padre} y se leen juntos; se embeben como arreglo.")}
        else:
            plan[_clave(fk)] = {"estrategia": "referencia", "motivo": f"{hijo} ya se embebe en otra entidad; hacia {padre} se guarda solo el identificador."}
    return plan


def _resumen_para_ia(esquema: Dict[str, Any]) -> str:
    return json.dumps({
        "tablas": {t: {"columnas": [c["nombre"] for c in i["columnas"]], "pk": i["pk"], "es_puente": i["es_puente"]}
                   for t, i in esquema["tablas"].items()},
        "fks": [{"fk": f["nombre"], "desde_tabla": f["desde_tabla"], "desde_columnas": f["desde_columnas"],
                 "hacia_tabla": f["hacia_tabla"]} for f in esquema["relaciones"]],
    }, ensure_ascii=False)


def plan_con_gemini(esquema: Dict[str, Any], log: Log) -> Tuple[Dict[str, Dict[str, str]], str, str]:
    base = plan_heuristico(esquema)
    if not esquema["relaciones"]:
        return base, "Sin llaves foráneas: cada tabla se migra como colección independiente.", "heurística"
    prompt = f"""Eres un arquitecto de datos experto en MongoDB. Para cada llave foránea del esquema decide si la tabla hija
se EMBEBE dentro del documento padre (relaciones 1:N fuertes o 1:1) o se REFERENCIA por identificador (N:M, entidades independientes,
tablas referenciadas por otras, auto-relaciones). Una tabla solo puede embeberse en UN padre y no debe embeberse si otras tablas la referencian.
Responde SOLO JSON: {{"justificacion_general": "...", "decisiones": [{{"fk": "nombre_fk", "desde_tabla": "...", "hacia_tabla": "...", "estrategia": "embebido|referencia", "motivo": "..."}}]}}
Esquema: {_resumen_para_ia(esquema)}"""
    respuesta = gemini.intentar_json(prompt, log)
    if not isinstance(respuesta, dict):
        return base, "", "heurística"
    plan = dict(base)
    embebida_en = {k.split(".")[0]: k for k, v in base.items() if v["estrategia"] == "embebido"}
    fks = {_clave(f): f for f in esquema["relaciones"]}
    aceptadas = 0
    for d in respuesta.get("decisiones", []) if isinstance(respuesta.get("decisiones"), list) else []:
        clave = f"{d.get('desde_tabla')}.{d.get('fk')}"
        if clave not in fks or d.get("estrategia") not in ("embebido", "referencia"):
            continue
        fk = fks[clave]
        hijo = fk["desde_tabla"]
        if d["estrategia"] == "embebido":
            if hijo == fk["hacia_tabla"] or _entrantes(esquema, hijo) or (hijo in embebida_en and embebida_en[hijo] != clave):
                log(f"Decisión de Gemini descartada: embeber {hijo} en {fk['hacia_tabla']} rompería referencias.", "aviso")
                continue
            embebida_en[hijo] = clave
        elif embebida_en.get(hijo) == clave:
            embebida_en.pop(hijo)
        plan[clave] = {"estrategia": d["estrategia"], "motivo": str(d.get("motivo") or plan[clave]["motivo"])}
        aceptadas += 1
    return plan, str(respuesta.get("justificacion_general", "")), f"Gemini ({aceptadas} decisiones validadas)"


def migrar(esquema: Dict[str, Any], datos: Dict[str, List[Dict[str, Any]]], log: Log) -> Dict[str, Any]:
    plan, justificacion_ia, origen = plan_con_gemini(esquema, log)
    tablas = esquema["tablas"]
    fks = {_clave(f): f for f in esquema["relaciones"]}

    embebidos_en: Dict[str, List[Dict[str, Any]]] = defaultdict(list)  # padre -> fks que embeben hijos
    tabla_embebida: Dict[str, Dict[str, Any]] = {}
    for clave, d in plan.items():
        if d["estrategia"] == "embebido":
            fk = fks[clave]
            embebidos_en[fk["hacia_tabla"]].append(fk)
            tabla_embebida[fk["desde_tabla"]] = fk

    # índice de filas hijas agrupadas por el valor de su FK
    grupos: Dict[str, Dict[tuple, List[Dict[str, Any]]]] = {}
    sin_padre: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for hijo, fk in tabla_embebida.items():
        g = defaultdict(list)
        for fila in datos[hijo]:
            clave = tuple(fila[c] for c in fk["desde_columnas"])
            if None in clave:
                sin_padre[hijo].append(fila)
            else:
                g[clave].append(fila)
        grupos[hijo] = g

    def _unica(fk):
        info = tablas[fk["desde_tabla"]]
        return set(info["pk"]) == set(fk["desde_columnas"]) or any(set(u) == set(fk["desde_columnas"]) for u in info["unicos"])

    def documento(tabla: str, fila: Dict[str, Any], raiz: bool, excluir=()) -> Dict[str, Any]:
        pk = tablas[tabla]["pk"]
        doc: Dict[str, Any] = {}
        if raiz and pk:
            doc["_id"] = a_mongo(fila[pk[0]]) if len(pk) == 1 else {c: a_mongo(fila[c]) for c in pk}
        for col, val in fila.items():
            if col in excluir or (raiz and len(pk) == 1 and col == pk[0]):
                continue
            doc[col] = a_mongo(val)
        for fk in embebidos_en.get(tabla, []):
            hijo = fk["desde_tabla"]
            hijos = grupos[hijo].get(tuple(fila[c] for c in fk["hacia_columnas"]), [])
            campo = hijo if hijo not in doc else f"{hijo}_embebidos"
            subdocs = [documento(hijo, h, False, excluir=set(fk["desde_columnas"])) for h in hijos]
            doc[campo] = (subdocs[0] if subdocs else None) if _unica(fk) else subdocs
        return doc

    cliente = cliente_mongo()
    db = base_mongo(cliente)
    cliente.drop_database(MONGO_DB)
    colecciones, verificacion, muestras, indices = {}, [], {}, []
    try:
        for tabla in esquema["orden_topologico"]:
            if tabla in tabla_embebida:
                continue
            docs = [documento(tabla, f, True) for f in datos[tabla]]
            if docs:
                db[tabla].insert_many(docs, ordered=True)
            colecciones[tabla] = len(docs)
            muestras[tabla] = a_json(docs[0]) if docs else None
            for fk in tablas[tabla]["fks"]:
                if plan[_clave(fk)]["estrategia"] == "referencia":
                    campo = fk["desde_columnas"][0] if len(fk["desde_columnas"]) == 1 else None
                    if campo and not (len(tablas[tabla]["pk"]) == 1 and campo == tablas[tabla]["pk"][0]):
                        db[tabla].create_index(campo)
                        indices.append(f"{tabla}.{campo}")
        for hijo, filas in sin_padre.items():
            db[hijo].insert_many([documento(hijo, f, True) for f in filas])
            colecciones[hijo] = len(filas)

        for tabla in tablas:
            esperados = len(datos[tabla])
            if tabla in tabla_embebida:
                fk = tabla_embebida[tabla]
                padre = fk["hacia_tabla"]
                campo = tabla if tabla not in {c["nombre"] for c in tablas[padre]["columnas"]} else f"{tabla}_embebidos"
                if _unica(fk):
                    n = db[padre].count_documents({campo: {"$ne": None}})
                else:
                    r = list(db[padre].aggregate([{"$unwind": f"${campo}"}, {"$count": "n"}]))
                    n = r[0]["n"] if r else 0
                n += len(sin_padre.get(tabla, []))
                ubicacion = f"embebida en {padre}.{campo}"
            else:
                n = db[tabla].count_documents({})
                ubicacion = f"colección {tabla}"
            verificacion.append({"tabla": tabla, "ubicacion": ubicacion, "filas_sql": esperados, "en_mongo": n, "ok": n == esperados})

        consultas = _consultas_demo(db, esquema, plan, fks, tabla_embebida)
    finally:
        cliente.close()

    decisiones = [{"relacion": f"{fks[k]['desde_tabla']} → {fks[k]['hacia_tabla']}", "fk": ", ".join(fks[k]["desde_columnas"]),
                   "estrategia": v["estrategia"], "motivo": v["motivo"]} for k, v in plan.items()]
    resumen = (f"{len(colecciones)} colecciones; embebidas: {', '.join(f'{h}→{f['hacia_tabla']}' for h, f in tabla_embebida.items()) or 'ninguna'}; "
               f"referencias: {sum(1 for v in plan.values() if v['estrategia'] == 'referencia')}.")
    ok = all(v["ok"] for v in verificacion)
    log(f"MongoDB: {resumen} Verificación de conteos: {'OK' if ok else 'con diferencias'}.", "ok" if ok else "aviso")
    return {
        "base": MONGO_DB, "origen_plan": origen, "justificacion": justificacion_ia, "decisiones": decisiones,
        "colecciones": colecciones, "indices": indices, "verificacion": verificacion, "verificacion_ok": ok,
        "muestras": muestras, "consultas": consultas, "resumen": resumen,
    }


def _consultas_demo(db, esquema, plan, fks, tabla_embebida) -> List[Dict[str, Any]]:
    salida = []
    for hijo, fk in list(tabla_embebida.items())[:3]:
        padre = fk["hacia_tabla"]
        campo = hijo if hijo not in {c["nombre"] for c in esquema["tablas"][padre]["columnas"]} else f"{hijo}_embebidos"
        doc = db[padre].find_one({campo: {"$nin": [None, []]}}, {campo: 1})
        salida.append({"descripcion": f"{hijo} embebidos dentro de un documento de {padre}",
                       "comando": f"db.{padre}.findOne({{ {campo}: {{ $ne: [] }} }}, {{ {campo}: 1 }})", "resultado": a_json(doc)})
    for clave, d in plan.items():
        if d["estrategia"] != "referencia" or len(salida) >= 6:
            continue
        fk = fks[clave]
        hijo, padre = fk["desde_tabla"], fk["hacia_tabla"]
        if hijo in tabla_embebida or len(fk["desde_columnas"]) != 1 or hijo not in db.list_collection_names():
            continue
        pipeline = [{"$limit": 1}, {"$lookup": {"from": padre, "localField": fk["desde_columnas"][0], "foreignField": "_id", "as": f"{padre}_ref"}}]
        salida.append({"descripcion": f"Resolver la referencia {hijo}.{fk['desde_columnas'][0]} → {padre}._id con $lookup",
                       "comando": f"db.{hijo}.aggregate({json.dumps(pipeline, ensure_ascii=False)})",
                       "resultado": a_json(list(db[hijo].aggregate(pipeline)))})
    return salida
