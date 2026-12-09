"""Orquestador multi-agente: ejecuta y comprueba las seis fases en secuencia.

No conoce la interfaz: recibe una función `evento(fase, mensaje, nivel)` para
informar el progreso, de modo que puede usarse desde Django, una prueba o la consola.
"""
import time
from typing import Any, Callable, Dict, List

from . import fase1_deteccion_correccion as f1
from . import fase2_inspeccion as f2
from . import fase3_poblado as f3
from . import fase4_mongodb as f4
from . import fase5_cassandra as f5
from . import fase6_neo4j as f6
from .conversion import a_json

FASES = [
    (1, "Detección y corrección SQL", "Agente detector + Agente corrector (Gemini)"),
    (2, "Materialización e inspección", "Agente inspector (information_schema)"),
    (3, "Poblado sintético", "Agente poblador"),
    (4, "Migración a MongoDB", "Agente documental"),
    (5, "Migración a Cassandra", "Agente columnar"),
    (6, "Migración a Neo4j", "Agente de grafos"),
]

Evento = Callable[[int, str, str], None]


def ejecutar_flujo(sql_original: str, registros: int, evento: Evento, hasta_fase: int = 6,
                   parcial: Dict[str, Any] = None) -> Dict[str, Any]:
    """Ejecuta las fases 1..hasta_fase. `parcial` se va llenando para poder mostrar
    lo avanzado aunque una fase falle."""
    if not 1 <= registros <= 50:
        raise ValueError("La cantidad de registros por tabla debe estar entre 1 y 50.")
    resultado: Dict[str, Any] = parcial if parcial is not None else {}
    resultado.update({"registros_solicitados": registros, "tiempos": {}, "sql_original": sql_original})

    def fase(numero: int):
        nombre = FASES[numero - 1][1]

        def log(msg: str, nivel: str = "info"):
            evento(numero, msg, nivel)

        log(f"▶ Fase {numero}: {nombre} — {FASES[numero - 1][2]}", "fase")
        return log

    t0 = time.time()
    log = fase(1)
    deteccion = f1.detectar_dialecto(sql_original)
    dialecto = deteccion["dialecto"]
    log(f"Dialecto detectado: {deteccion['nombre_motor']} (MySQL={deteccion['puntos_mysql']} pts, "
        f"PostgreSQL={deteccion['puntos_postgres']} pts, confianza {deteccion['confianza']}%).", "ok")
    resultado["deteccion"] = deteccion
    correccion = f1.corregir_script(sql_original, dialecto, log)
    resultado["correccion"] = correccion
    resultado["tiempos"]["fase1"] = round(time.time() - t0, 1)
    if hasta_fase < 2:
        return a_json(resultado)

    t0 = time.time()
    log = fase(2)
    materializacion = f2.materializar(correccion["sql_corregido"], dialecto, log)
    esquema = f2.inspeccionar(dialecto, log)
    resultado["esquema"] = esquema
    resultado["dml_omitido"] = len(materializacion["dml_omitido"])
    resultado["tiempos"]["fase2"] = round(time.time() - t0, 1)
    if not esquema["tablas"]:
        raise RuntimeError("El script no creó ninguna tabla: no hay nada que poblar ni migrar.")
    if hasta_fase < 3:
        return a_json(resultado)

    t0 = time.time()
    log = fase(3)
    resultado["poblado"] = f3.poblar(esquema, dialecto, registros, log)
    datos = f3.leer_datos(esquema, dialecto)
    resultado["muestras_sql"] = {t: filas[:5] for t, filas in datos.items()}
    resultado["consultas_script"] = f3.ejecutar_consultas_script(materializacion["consultas"], dialecto, log)
    resultado["tiempos"]["fase3"] = round(time.time() - t0, 1)
    if hasta_fase < 4:
        return a_json(resultado)

    for numero, clave, modulo in ((4, "mongodb", f4), (5, "cassandra", f5), (6, "neo4j", f6)):
        if hasta_fase < numero:
            break
        t0 = time.time()
        log = fase(numero)
        resultado[clave] = modulo.migrar(esquema, datos, log)
        resultado["tiempos"][f"fase{numero}"] = round(time.time() - t0, 1)

    evento(6, "Flujo políglota completado: SQL → MongoDB, Cassandra y Neo4j.", "fin")
    return a_json(resultado)


def nombres_fases() -> List[Dict[str, Any]]:
    return [{"numero": n, "nombre": nom, "agente": ag} for n, nom, ag in FASES]
