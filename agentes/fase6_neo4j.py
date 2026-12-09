"""FASE 6 - Agente de migración a grafos (Neo4j).

- Cada tabla-entidad se convierte en nodos con una etiqueta clara (PascalCase singular).
- Cada llave foránea se convierte en una relación dirigida hijo→padre con propiedades
  (columna FK, restricción de origen).
- Las tablas puente N:M NO se convierten en nodos: se transforman en una relación
  directa entre las dos entidades, y sus columnas propias pasan a ser propiedades.
Gemini puede proponer nombres de etiquetas y tipos de relación; se validan con regex.
"""
import json
import re
from typing import Any, Callable, Dict, List

from conexiones.config import NEO4J_BROWSER_URL
from conexiones.nosql import driver_neo4j

from . import gemini
from .conversion import a_json, a_neo4j
from .generador_valores import singular

Log = Callable[..., None]
RE_ETIQUETA = re.compile(r"^[A-Z][A-Za-z0-9_]{0,40}$")
RE_TIPO = re.compile(r"^[A-Z][A-Z0-9_]{0,40}$")
LOTE = 500


def _pascal(tabla: str) -> str:
    return "".join(p.capitalize() for p in singular(tabla).split("_") if p) or "Entidad"


def _clave(fk):
    return f"{fk['desde_tabla']}.{fk['nombre']}"


def plan_heuristico(esquema: Dict[str, Any]) -> Dict[str, Any]:
    etiquetas = {t: _pascal(t) for t, i in esquema["tablas"].items() if not i["es_puente"]}
    tipos = {}
    for fk in esquema["relaciones"]:
        hijo, padre = fk["desde_tabla"], fk["hacia_tabla"]
        if esquema["tablas"][hijo]["es_puente"]:
            continue
        dup = sum(1 for f in esquema["tablas"][hijo]["fks"] if f["hacia_tabla"] == padre) > 1
        if hijo == padre:
            base = re.sub(r"_?id$", "", fk["desde_columnas"][0], flags=re.I) or "padre"
            tipos[_clave(fk)] = re.sub(r"[^A-Z0-9_]", "_", f"TIENE_{base.upper()}")
        elif dup:
            base = re.sub(r"_?id$", "", fk["desde_columnas"][0], flags=re.I)
            tipos[_clave(fk)] = re.sub(r"[^A-Z0-9_]", "_", base.upper()) or "RELACIONADO_CON"
        else:
            tipos[_clave(fk)] = f"PERTENECE_A_{_pascal(padre).upper()}"
    puentes = {}
    for t, info in esquema["tablas"].items():
        if info["es_puente"]:
            externas = [f for f in info["fks"] if f["hacia_tabla"] != t]
            puentes[t] = {"origen": externas[0], "destino": externas[1], "tipo": re.sub(r"[^A-Z0-9_]", "_", t.upper())}
    return {"etiquetas": etiquetas, "tipos": tipos, "puentes": puentes}


def plan_con_gemini(esquema: Dict[str, Any], log: Log):
    plan = plan_heuristico(esquema)
    if not esquema["relaciones"]:
        return plan, "", "heurística"
    prompt = f"""Eres experto en modelado de grafos con Neo4j. Propón nombres semánticos en español:
- una etiqueta PascalCase singular por tabla entidad (ej. clientes → Cliente),
- un tipo de relación en MAYÚSCULAS_CON_GUIONES para cada FK, leído en sentido hijo→padre (ej. pedidos→clientes: REALIZADO_POR),
- un tipo para cada tabla puente N:M, leído origen→destino (ej. matriculas: MATRICULADO_EN).
Responde SOLO JSON: {{"justificacion_general": "...", "etiquetas": {{"tabla": "Etiqueta"}}, "relaciones": {{"tabla_hija.nombre_fk": "TIPO"}}, "puentes": {{"tabla_puente": "TIPO"}}}}
Entidades: {list(plan['etiquetas'])}
FK (hijo.nombre_fk: hijo→padre): {json.dumps({k: f"{k.split('.')[0]}→{next(f['hacia_tabla'] for f in esquema['relaciones'] if _clave(f) == k)}" for k in plan['tipos']}, ensure_ascii=False)}
Puentes (origen→destino): {json.dumps({t: f"{p['origen']['hacia_tabla']}→{p['destino']['hacia_tabla']}" for t, p in plan['puentes'].items()}, ensure_ascii=False)}"""
    r = gemini.intentar_json(prompt, log)
    if not isinstance(r, dict):
        return plan, "", "heurística"
    for t, e in (r.get("etiquetas") or {}).items():
        if t in plan["etiquetas"] and isinstance(e, str) and RE_ETIQUETA.match(e) and e not in plan["etiquetas"].values():
            plan["etiquetas"][t] = e
    for k, tipo in (r.get("relaciones") or {}).items():
        if k in plan["tipos"] and isinstance(tipo, str) and RE_TIPO.match(tipo):
            plan["tipos"][k] = tipo
    for t, tipo in (r.get("puentes") or {}).items():
        if t in plan["puentes"] and isinstance(tipo, str) and RE_TIPO.match(tipo):
            plan["puentes"][t]["tipo"] = tipo
    return plan, str(r.get("justificacion_general", "")), "Gemini + validación"


def _props(fila: Dict[str, Any], excluir=()) -> Dict[str, Any]:
    return {k: a_neo4j(v) for k, v in fila.items() if v is not None and k not in excluir}


def migrar(esquema: Dict[str, Any], datos: Dict[str, List[Dict[str, Any]]], log: Log) -> Dict[str, Any]:
    plan, justificacion_ia, origen = plan_con_gemini(esquema, log)
    tablas = esquema["tablas"]
    etiquetas, tipos, puentes = plan["etiquetas"], plan["tipos"], plan["puentes"]
    nodos_esperados, rels_esperadas, decisiones = {}, {}, []

    driver = driver_neo4j()
    try:
        with driver.session() as s:
            s.run("MATCH (n) DETACH DELETE n").consume()
            for t, etq in etiquetas.items():
                pk = tablas[t]["pk"]
                if len(pk) == 1:
                    s.run(f"CREATE CONSTRAINT {('pk_' + etq.lower())[:60]} IF NOT EXISTS FOR (n:`{etq}`) REQUIRE n.`{pk[0]}` IS UNIQUE").consume()
                elif pk:
                    s.run(f"CREATE INDEX {('idx_' + etq.lower())[:60]} IF NOT EXISTS FOR (n:`{etq}`) ON ({', '.join(f'n.`{c}`' for c in pk)})").consume()
                filas = [_props(f) for f in datos[t]]
                for i in range(0, len(filas), LOTE):
                    s.run(f"UNWIND $filas AS f CREATE (n:`{etq}`) SET n = f", filas=filas[i:i + LOTE]).consume()
                nodos_esperados[etq] = len(filas)
                decisiones.append({"elemento": f"(:{etq})", "origen": t, "detalle": f"{len(filas)} nodos; propiedades = columnas de {t}" + (f"; clave única {pk[0]}" if len(pk) == 1 else "")})

            def crear_rels(tipo, et_a, cols_a, et_b, cols_b, pares):
                match_a = ", ".join(f"`{c}`: r.a[{i}]" for i, c in enumerate(cols_a))
                match_b = ", ".join(f"`{c}`: r.b[{i}]" for i, c in enumerate(cols_b))
                for i in range(0, len(pares), LOTE):
                    s.run(f"UNWIND $pares AS r MATCH (a:`{et_a}` {{{match_a}}}) MATCH (b:`{et_b}` {{{match_b}}}) "
                          f"CREATE (a)-[x:`{tipo}`]->(b) SET x = r.p", pares=pares[i:i + LOTE]).consume()
                rels_esperadas[tipo] = rels_esperadas.get(tipo, 0) + len(pares)

            for fk in esquema["relaciones"]:
                hijo, padre = fk["desde_tabla"], fk["hacia_tabla"]
                if tablas[hijo]["es_puente"]:
                    continue
                tipo = tipos[_clave(fk)]
                pares = []
                for f in datos[hijo]:
                    a = [a_neo4j(f[c]) for c in tablas[hijo]["pk"]] if tablas[hijo]["pk"] else None
                    b = [a_neo4j(f[c]) for c in fk["desde_columnas"]]
                    if a is None or None in b:
                        continue
                    pares.append({"a": a, "b": b, "p": {"fk": ", ".join(fk["desde_columnas"]), "restriccion_sql": fk["nombre"], "on_delete": fk.get("on_delete") or ""}})
                crear_rels(tipo, etiquetas[hijo], tablas[hijo]["pk"], etiquetas[padre], fk["hacia_columnas"], pares)
                decisiones.append({"elemento": f"(:{etiquetas[hijo]})-[:{tipo}]->(:{etiquetas[padre]})", "origen": f"FK {hijo}.{', '.join(fk['desde_columnas'])}",
                                   "detalle": f"{len(pares)} relaciones dirigidas hijo→padre con propiedades fk, restriccion_sql, on_delete"})

            for t, p in puentes.items():
                fo, fd = p["origen"], p["destino"]
                excluir = set(fo["desde_columnas"]) | set(fd["desde_columnas"])
                pares = []
                for f in datos[t]:
                    a = [a_neo4j(f[c]) for c in fo["desde_columnas"]]
                    b = [a_neo4j(f[c]) for c in fd["desde_columnas"]]
                    if None in a or None in b:
                        continue
                    pares.append({"a": a, "b": b, "p": _props(f, excluir)})
                crear_rels(p["tipo"], etiquetas[fo["hacia_tabla"]], fo["hacia_columnas"], etiquetas[fd["hacia_tabla"]], fd["hacia_columnas"], pares)
                atributos = [c["nombre"] for c in tablas[t]["columnas"] if c["nombre"] not in excluir]
                decisiones.append({"elemento": f"(:{etiquetas[fo['hacia_tabla']]})-[:{p['tipo']}]->(:{etiquetas[fd['hacia_tabla']]})", "origen": f"tabla puente {t} (N:M)",
                                   "detalle": f"{len(pares)} relaciones; propiedades de la relación: {', '.join(atributos) or 'ninguna'}"})

            nodos_reales = {r["etq"]: r["n"] for r in s.run("MATCH (n) UNWIND labels(n) AS etq RETURN etq, count(*) AS n")}
            rels_reales = {r["t"]: r["n"] for r in s.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n")}
            muestra = [a_json(r.data()) for r in s.run("MATCH (a)-[r]->(b) RETURN labels(a)[0] AS desde, type(r) AS relacion, properties(r) AS propiedades, labels(b)[0] AS hacia LIMIT 8")]
    finally:
        driver.close()

    verificacion = [{"elemento": f":{k}", "esperados": v, "en_neo4j": nodos_reales.get(k, 0), "ok": nodos_reales.get(k, 0) == v} for k, v in nodos_esperados.items()]
    verificacion += [{"elemento": f"[:{k}]", "esperados": v, "en_neo4j": rels_reales.get(k, 0), "ok": rels_reales.get(k, 0) == v} for k, v in rels_esperadas.items()]
    ok = all(v["ok"] for v in verificacion)
    log(f"Neo4j: {sum(nodos_reales.values())} nodos y {sum(rels_reales.values())} relaciones; verificación: {'OK' if ok else 'con diferencias'}.", "ok" if ok else "aviso")
    return {
        "justificacion": justificacion_ia, "origen_plan": origen, "decisiones": decisiones,
        "nodos": nodos_reales, "relaciones": rels_reales, "verificacion": verificacion, "verificacion_ok": ok,
        "muestra": muestra, "navegador": NEO4J_BROWSER_URL,
        "consultas_sugeridas": ["MATCH p=()-[r]->() RETURN p LIMIT 100", "CALL db.schema.visualization()"]
        + [f"MATCH (a:`{etiquetas[p['origen']['hacia_tabla']]}`)-[r:`{p['tipo']}`]->(b) RETURN a, r, b LIMIT 25" for p in puentes.values()],
    }
