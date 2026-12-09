"""FASE 3 - Agente poblador sintético con integridad referencial.

- Inserta EXACTAMENTE N registros por tabla siguiendo el orden topológico
  (padres antes que hijos) leído del catálogo.
- Las FK se toman de filas realmente insertadas en la tabla padre.
- Cada fila va protegida (SAVEPOINT en PostgreSQL / rollback de sentencia en
  InnoDB). Si viola NOT NULL, UNIQUE, CHECK o FOREIGN KEY, el agente
  diagnostica el error y regenera la fila; si no lo logra, pide a Gemini una
  fila válida.
- Al final verifica conteos y huérfanos de cada FK con consultas reales.
"""
import json
import random
import re
from collections import Counter
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

from conexiones import sql as capa_sql
from conexiones.sql import Dialecto, citar

from . import gemini
from .fase1_deteccion_correccion import consumir_resultados_mysql
from .generador_valores import ENTEROS, GeneradorValores, analizar_checks
from .utilidades_sql import resumen_sentencia

Log = Callable[..., None]
MAX_INTENTOS_LOCALES = 15
MAX_INTENTOS_GEMINI = 3

CODIGOS_PG = {"23505": "UNIQUE", "23503": "FOREIGN KEY", "23502": "NOT NULL", "23514": "CHECK",
              "22001": "LONGITUD", "22003": "RANGO NUMÉRICO", "22P02": "TIPO", "22007": "FECHA", "22008": "FECHA"}
CODIGOS_MY = {1062: "UNIQUE", 1452: "FOREIGN KEY", 1048: "NOT NULL", 1364: "NOT NULL", 3819: "CHECK",
              1406: "LONGITUD", 1264: "RANGO NUMÉRICO", 1366: "TIPO", 1292: "FECHA", 1265: "LONGITUD"}


def clasificar_error(e: Exception, dialecto: Dialecto) -> Tuple[str, Optional[str]]:
    msg = str(e)
    if dialecto == "postgres":
        tipo = CODIGOS_PG.get(getattr(e, "pgcode", None) or "", "OTRO")
        m = re.search(r'column "([^"]+)"', msg) or re.search(r"Key \(([^)]+)\)", msg)
    else:
        tipo = CODIGOS_MY.get(getattr(e, "errno", None), "OTRO")
        m = re.search(r"[Cc]olumn '([^']+)'", msg) or re.search(r"for key '(?:[^.']+\.)?([^']+)'", msg)
    return tipo, (m.group(1).split(",")[0].strip().strip('"') if m else None)


class Poblador:
    def __init__(self, esquema: Dict[str, Any], dialecto: Dialecto, n: int, log: Log):
        self.esquema, self.dialecto, self.n, self.log = esquema, dialecto, n, log
        self.tablas = esquema["tablas"]
        self.gen = GeneradorValores()
        self.filas: Dict[str, List[Dict[str, Any]]] = {t: [] for t in self.tablas}
        self.correcciones: List[Dict[str, Any]] = []
        self.diferidas: List[Tuple[str, Dict[str, Any]]] = []
        self.rnd = random.Random()

    # ------------------------------------------------------------ helpers
    def _q(self, ident: str) -> str:
        return citar(self.dialecto, ident)

    def _ph(self) -> str:
        return "%s"

    def _columnas_insertables(self, tabla: str) -> List[Dict[str, Any]]:
        info = self.tablas[tabla]
        cols = []
        for c in info["columnas"]:
            if c.get("generada"):
                continue
            if c["autoincremental"] and c["nombre"] not in info["pk"]:
                continue
            cols.append(c)
        return cols

    def _fk_unica(self, tabla: str, fk: Dict[str, Any]) -> bool:
        info = self.tablas[tabla]
        cols = set(fk["desde_columnas"])
        return set(info["pk"]) == cols or any(set(u) == cols for u in info["unicos"])

    # --------------------------------------------------------- generación
    def _generar_fila(self, tabla: str, idx: int, intento: int, usados_fk: Dict[str, set],
                      base: Optional[Dict[str, Any]] = None, forzar: Optional[set] = None) -> Dict[str, Any]:
        info = self.tablas[tabla]
        cols = self._columnas_insertables(tabla)
        nombres = [c["nombre"] for c in info["columnas"]]
        reglas = analizar_checks(info["checks"], nombres)
        cols_fk = {c for fk in info["fks"] for c in fk["desde_columnas"]}
        unicos = {c for u in info["unicos"] for c in u} | (set(info["pk"]) if len(info["pk"]) == 1 else set())
        tiene_apellido = any("apellido" in n.lower() for n in nombres)
        fila: Dict[str, Any] = {}
        for c in cols:
            nom = c["nombre"]
            if base is not None and nom in base and (forzar is None or nom not in forzar):
                fila[nom] = base[nom]
                continue
            if nom in cols_fk:
                continue
            if nom in info["pk"] and len(info["pk"]) == 1:
                if c["tipo"].lower() in ENTEROS:
                    fila[nom] = idx
                else:
                    fila[nom] = self.gen.clave_texto(tabla, c, idx)
                continue
            fila[nom] = self.gen.valor(tabla, c, idx, reglas.get(nom, {}), nom in unicos, tiene_apellido, intento)

        for fk in info["fks"]:
            if base is not None and all(c in fila for c in fk["desde_columnas"]) and not (forzar and forzar & set(fk["desde_columnas"])):
                continue
            padre = fk["hacia_tabla"]
            nullable = all(next((c["nullable"] for c in info["columnas"] if c["nombre"] == x), False) for x in fk["desde_columnas"])
            if padre == tabla:
                candidatas = self.filas[tabla]
                if not candidatas:
                    tupla = None if nullable else tuple(fila.get(h) for h in fk["hacia_columnas"])
                else:
                    tupla = tuple(self.rnd.choice(candidatas)[h] for h in fk["hacia_columnas"])
            elif not self.filas.get(padre):
                tupla = None
                if (tabla, fk) not in self.diferidas:
                    self.diferidas.append((tabla, fk))
            else:
                opciones = [tuple(f[h] for h in fk["hacia_columnas"]) for f in self.filas[padre]]
                if self._fk_unica(tabla, fk):
                    libres = [o for o in opciones if o not in usados_fk.setdefault(fk["nombre"], set())]
                    tupla = self.rnd.choice(libres) if libres else (None if nullable else self.rnd.choice(opciones))
                else:
                    tupla = self.rnd.choice(opciones)
            for col_h, col_d in zip(fk["hacia_columnas"], fk["desde_columnas"]):
                fila[col_d] = None if tupla is None else tupla[fk["hacia_columnas"].index(col_h)]
        return {c["nombre"]: fila.get(c["nombre"]) for c in cols if c["nombre"] in fila}

    # ------------------------------------------------------------ inserción
    def _sql_insert(self, tabla: str, cols: List[str]) -> str:
        overriding = ""
        if self.dialecto == "postgres" and any(
            c.get("identidad_always") and c["nombre"] in cols for c in self.tablas[tabla]["columnas"]
        ):
            overriding = " OVERRIDING SYSTEM VALUE"
        return (f"INSERT INTO {self._q(tabla)} ({', '.join(self._q(c) for c in cols)}){overriding} "
                f"VALUES ({', '.join(self._ph() for _ in cols)})")

    def _insertar_fila(self, cur, conn, tabla: str, fila: Dict[str, Any]) -> Optional[Exception]:
        cols = list(fila)
        valores = [fila[c] for c in cols]
        if self.dialecto == "postgres":
            cur.execute("SAVEPOINT fila")
            try:
                cur.execute(self._sql_insert(tabla, cols), valores)
                cur.execute("RELEASE SAVEPOINT fila")
                return None
            except Exception as e:
                cur.execute("ROLLBACK TO SAVEPOINT fila")
                return e
        try:
            cur.execute(self._sql_insert(tabla, cols), valores)
            return None
        except Exception as e:  # InnoDB revierte solo la sentencia fallida
            return e

    def _fila_por_gemini(self, tabla: str, fila: Dict[str, Any], error: str) -> Optional[Dict[str, Any]]:
        if not gemini.disponible():
            return None
        info = self.tablas[tabla]
        cols_fk = {c for fk in info["fks"] for c in fk["desde_columnas"]}
        prompt = f"""Eres el agente poblador de una base {self.dialecto.upper()}.
La fila que intenté insertar en la tabla "{tabla}" fue rechazada por el motor.
Error: {error}
Columnas (catálogo): {json.dumps(info['columnas'], ensure_ascii=False, default=str)}
CHECK: {json.dumps(info['checks'], ensure_ascii=False)}
UNIQUE: {json.dumps(info['unicos'])} PK: {json.dumps(info['pk'])}
Fila rechazada: {json.dumps(fila, ensure_ascii=False, default=str)}
Devuelve SOLO un objeto JSON con valores corregidos para las columnas que no son llave foránea
({', '.join(c for c in fila if c not in cols_fk)}). Fechas como 'YYYY-MM-DD' o 'YYYY-MM-DD HH:MM:SS'."""
        try:
            propuesta = gemini.generar_json(prompt)
        except Exception:
            return None
        if not isinstance(propuesta, dict):
            return None
        nueva = dict(fila)
        for k, v in propuesta.items():
            if k in nueva and k not in cols_fk and k not in info["pk"]:
                nueva[k] = v
        return nueva

    def poblar_tabla(self, conn, cur, tabla: str) -> None:
        usados_fk: Dict[str, set] = {}
        pk = self.tablas[tabla]["pk"]
        pks_usadas = set()
        for idx in range(1, self.n + 1):
            fila = self._generar_fila(tabla, idx, 0, usados_fk)
            insertada = False
            ultimo_error, tipo, columna = "", "OTRO", None
            for intento in range(MAX_INTENTOS_LOCALES + MAX_INTENTOS_GEMINI):
                if pk and len(pk) > 1:
                    clave = tuple(fila.get(c) for c in pk)
                    if clave in pks_usadas or None in clave:
                        fila = self._generar_fila(tabla, idx, intento + 1, usados_fk, base=fila, forzar=set(pk))
                        continue
                err = self._insertar_fila(cur, conn, tabla, fila)
                if err is None:
                    insertada = True
                    break
                tipo, columna = clasificar_error(err, self.dialecto)
                ultimo_error = str(err).strip().splitlines()[0]
                if intento < MAX_INTENTOS_LOCALES:
                    forzar = self._columnas_a_regenerar(tabla, tipo, columna)
                    fila = self._generar_fila(tabla, idx, intento + 1, usados_fk, base=fila, forzar=forzar)
                    solucion = f"regeneró {', '.join(sorted(forzar)) or 'la fila'}"
                else:
                    propuesta = self._fila_por_gemini(tabla, fila, ultimo_error)
                    if propuesta is None:
                        break
                    fila, solucion = propuesta, "Gemini propuso valores válidos"
                self.correcciones.append({"tabla": tabla, "fila": idx, "restriccion": tipo,
                                          "columna": columna, "error": ultimo_error[:220], "solucion": solucion})
            if not insertada:
                raise RuntimeError(f"No se pudo insertar la fila {idx} de «{tabla}» ({tipo}): {ultimo_error}")
            if pk and len(pk) > 1:
                pks_usadas.add(tuple(fila.get(c) for c in pk))
            for fk in self.tablas[tabla]["fks"]:
                if self._fk_unica(tabla, fk):
                    usados_fk.setdefault(fk["nombre"], set()).add(tuple(fila.get(c) for c in fk["desde_columnas"]))
            self.filas[tabla].append(fila)
        conn.commit()

    def _columnas_a_regenerar(self, tabla: str, tipo: str, columna: Optional[str]) -> set:
        info = self.tablas[tabla]
        nombres = {c["nombre"] for c in info["columnas"]}
        if tipo == "FOREIGN KEY":
            return {c for fk in info["fks"] for c in fk["desde_columnas"] if columna is None or c == columna or columna in fk["desde_columnas"]} or {c for fk in info["fks"] for c in fk["desde_columnas"]}
        if tipo == "UNIQUE":
            for grupo in info["unicos"] + [info["pk"]]:
                if columna and (columna in grupo or columna.endswith(tuple(grupo))):
                    return set(grupo)
            return {c for g in info["unicos"] for c in g} or set(nombres) - set(info["pk"])
        if columna in nombres:
            return {columna}
        if tipo == "CHECK":
            return {c for c in nombres if c not in info["pk"]} - {c for fk in info["fks"] for c in fk["desde_columnas"]}
        return set(nombres) - set(info["pk"])

    # ------------------------------------------------------------ flujo
    def ejecutar(self) -> Dict[str, Any]:
        orden = self.esquema["orden_topologico"]
        self.log(f"Orden topológico de inserción: {' → '.join(orden)}")
        with capa_sql.conexion(self.dialecto) as conn:
            cur = conn.cursor()
            for tabla in orden:
                antes = len(self.correcciones)
                self.poblar_tabla(conn, cur, tabla)
                corr = len(self.correcciones) - antes
                self.log(f"{tabla}: {len(self.filas[tabla])} filas insertadas" + (f" ({corr} correcciones automáticas)" if corr else ""), "ok")
            self._resolver_diferidas(conn, cur)
            self._ajustar_secuencias(conn, cur)
            verificacion = self._verificar(cur)
            cur.close()
        return verificacion

    def _resolver_diferidas(self, conn, cur) -> None:
        """FK en ciclos: se insertaron en NULL y ahora se actualizan con padres reales."""
        for tabla, fk in self.diferidas:
            padres = self.filas[fk["hacia_tabla"]]
            pk = self.tablas[tabla]["pk"]
            if not padres or not pk:
                continue
            for fila in self.filas[tabla]:
                tupla = [self.rnd.choice(padres)[h] for h in fk["hacia_columnas"]]
                sets = ", ".join(f"{self._q(c)} = %s" for c in fk["desde_columnas"])
                where = " AND ".join(f"{self._q(c)} = %s" for c in pk)
                cur.execute(f"UPDATE {self._q(tabla)} SET {sets} WHERE {where}", tupla + [fila[c] for c in pk])
                fila.update(dict(zip(fk["desde_columnas"], tupla)))
            self.log(f"Ciclo de FK resuelto: {tabla}.{','.join(fk['desde_columnas'])} actualizado tras poblar {fk['hacia_tabla']}.", "aviso")
        conn.commit()

    def _ajustar_secuencias(self, conn, cur) -> None:
        if self.dialecto != "postgres":
            return
        for tabla, info in self.tablas.items():
            for c in info["columnas"]:
                if c["autoincremental"] and self.filas[tabla]:
                    cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (self._q(tabla), c["nombre"]))
                    seq = cur.fetchone()[0]
                    if seq:
                        cur.execute(f"SELECT setval(%s, (SELECT COALESCE(MAX({self._q(c['nombre'])}), 1) FROM {self._q(tabla)}))", (seq,))
        conn.commit()

    def _verificar(self, cur) -> Dict[str, Any]:
        conteos, huerfanos = {}, []
        for tabla in self.tablas:
            cur.execute(f"SELECT COUNT(*) FROM {self._q(tabla)}")
            conteos[tabla] = int(cur.fetchone()[0])
        for fk in self.esquema["relaciones"]:
            hijo, padre = self._q(fk["desde_tabla"]), self._q(fk["hacia_tabla"])
            no_nulos = " AND ".join(f"h.{self._q(c)} IS NOT NULL" for c in fk["desde_columnas"])
            union = " AND ".join(f"p.{self._q(cp)} = h.{self._q(ch)}" for ch, cp in zip(fk["desde_columnas"], fk["hacia_columnas"]))
            cur.execute(f"SELECT COUNT(*) FROM {hijo} h WHERE {no_nulos} AND NOT EXISTS (SELECT 1 FROM {padre} p WHERE {union})")
            n = int(cur.fetchone()[0])
            huerfanos.append({"fk": f"{fk['desde_tabla']}({', '.join(fk['desde_columnas'])}) → {fk['hacia_tabla']}({', '.join(fk['hacia_columnas'])})", "huerfanos": n})
        exactos = all(v == self.n for v in conteos.values())
        integridad = all(h["huerfanos"] == 0 for h in huerfanos)
        return {"conteos": conteos, "exacto": exactos, "fk_verificadas": huerfanos, "integridad_ok": integridad}


def leer_datos(esquema: Dict[str, Any], dialecto: Dialecto) -> Dict[str, List[Dict[str, Any]]]:
    datos = {}
    with capa_sql.conexion(dialecto) as conn:
        cur = conn.cursor()
        for tabla, info in esquema["tablas"].items():
            orden = ", ".join(citar(dialecto, c) for c in info["pk"]) or "1"
            cur.execute(f"SELECT * FROM {citar(dialecto, tabla)} ORDER BY {orden}")
            cols = [d[0] for d in cur.description]
            datos[tabla] = [dict(zip(cols, f)) for f in cur.fetchall()]
        cur.close()
    return datos


def poblar(esquema: Dict[str, Any], dialecto: Dialecto, n: int, log: Log) -> Dict[str, Any]:
    poblador = Poblador(esquema, dialecto, n, log)
    verificacion = poblador.ejecutar()
    resumen = Counter(c["restriccion"] for c in poblador.correcciones)
    if poblador.correcciones:
        log("Correcciones automáticas por restricción: " + ", ".join(f"{k}={v}" for k, v in resumen.items()), "aviso")
    if verificacion["exacto"]:
        log(f"Verificado con COUNT(*): todas las tablas tienen exactamente {n} registros.", "ok")
    else:
        log(f"Conteos distintos a {n} (posibles triggers del script): {verificacion['conteos']}", "aviso")
    log("Integridad referencial verificada: 0 filas huérfanas." if verificacion["integridad_ok"]
        else "Hay filas huérfanas en alguna FK.", "ok" if verificacion["integridad_ok"] else "error")
    return {**verificacion, "correcciones": poblador.correcciones[:100], "resumen_correcciones": dict(resumen)}


def ejecutar_consultas_script(consultas: List[str], dialecto: Dialecto, log: Log) -> List[Dict[str, Any]]:
    """Ejecuta los SELECT/CALL del script sobre los datos poblados y hace ROLLBACK
    para que ningún procedimiento altere la cantidad exacta de registros."""
    resultados = []
    if not consultas:
        return resultados
    with capa_sql.conexion(dialecto) as conn:
        cur = conn.cursor()
        for q in consultas:
            try:
                if dialecto == "postgres":
                    cur.execute("SAVEPOINT q")
                cur.execute(q)
                if cur.description:
                    cols = [d[0] for d in cur.description]
                    filas = [dict(zip(cols, f)) for f in cur.fetchmany(20)]
                    if dialecto == "mysql":
                        consumir_resultados_mysql(cur)
                else:
                    filas = [{"resultado": "Sentencia ejecutada (sin filas de retorno)"}]
                    if dialecto == "mysql":
                        consumir_resultados_mysql(cur)
                resultados.append({"consulta": q, "columnas": list(filas[0].keys()) if filas else [], "filas": filas})
            except Exception as e:
                if dialecto == "postgres":
                    cur.execute("ROLLBACK TO SAVEPOINT q")
                resultados.append({"consulta": q, "error": str(e).strip()})
        conn.rollback()
        cur.close()
    log(f"Ejecutadas {len(resultados)} consultas del script sobre los datos poblados (con ROLLBACK).", "ok")
    return resultados
