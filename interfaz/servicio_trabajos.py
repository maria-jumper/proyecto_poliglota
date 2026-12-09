"""Ejecución en segundo plano del flujo multi-agente.

Cada ejecución corre en un hilo propio para que la petición HTTP responda de
inmediato; la página consulta el avance cada segundo (consola en tiempo real).
Solo se permite una ejecución a la vez porque todas comparten los mismos
contenedores sandbox.
"""
import difflib
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from agentes.conversion import a_json
from agentes.orquestador import FASES, ejecutar_flujo

_TRABAJOS: Dict[str, "Trabajo"] = {}
_CANDADO_EJECUCION = threading.Lock()
_CANDADO_REGISTRO = threading.Lock()


class FlujoOcupado(RuntimeError):
    pass


@dataclass
class Trabajo:
    id: str
    sql: str
    registros: int
    nombre_archivo: str
    creado: float = field(default_factory=time.time)
    estado: str = "en_cola"  # en_cola | ejecutando | completado | error
    fase_actual: int = 0
    fases_ok: List[int] = field(default_factory=list)
    eventos: List[Dict[str, Any]] = field(default_factory=list)
    resultado: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    fin: Optional[float] = None
    candado: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def registrar(self, fase: int, mensaje: str, nivel: str = "info") -> None:
        with self.candado:
            if nivel == "fase":
                if self.fase_actual and self.fase_actual not in self.fases_ok:
                    self.fases_ok.append(self.fase_actual)
                self.fase_actual = fase
            self.eventos.append({
                "i": len(self.eventos), "hora": datetime.now().strftime("%H:%M:%S"),
                "fase": fase, "nivel": nivel, "mensaje": mensaje,
            })

    def progreso(self) -> int:
        if self.estado == "completado":
            return 100
        return round(100 * len(self.fases_ok) / len(FASES))

    def instantanea(self, desde: int = 0) -> Dict[str, Any]:
        with self.candado:
            datos = {
                "id": self.id, "estado": self.estado, "fase_actual": self.fase_actual,
                "fases_ok": list(self.fases_ok), "progreso": self.progreso(),
                "eventos": self.eventos[desde:], "total_eventos": len(self.eventos),
                "error": self.error, "registros": self.registros, "archivo": self.nombre_archivo,
                "duracion": round((self.fin or time.time()) - self.creado, 1),
            }
            if self.estado in ("completado", "error"):
                datos["resultado"] = a_json(self.resultado)
                datos["diff"] = self.diff()
        return datos

    def diff(self) -> List[str]:
        corr = (self.resultado.get("correccion") or {}).get("sql_corregido")
        if not corr:
            return []
        return list(difflib.unified_diff(self.sql.splitlines(), corr.splitlines(),
                                         "original.sql", "corregido.sql", lineterm="", n=2))


def _ejecutar(trabajo: Trabajo) -> None:
    try:
        trabajo.estado = "ejecutando"
        ejecutar_flujo(trabajo.sql, trabajo.registros, trabajo.registrar, parcial=trabajo.resultado)
        with trabajo.candado:
            trabajo.fases_ok = [n for n, _, _ in FASES]
        trabajo.estado = "completado"
    except Exception as e:
        trabajo.error = f"{type(e).__name__}: {e}"
        trabajo.registrar(trabajo.fase_actual or 1, f"ERROR: {e}", "error")
        trabajo.resultado["traza"] = traceback.format_exc(limit=4)
        trabajo.estado = "error"
    finally:
        trabajo.fin = time.time()
        _CANDADO_EJECUCION.release()


def lanzar(sql: str, registros: int, nombre_archivo: str = "") -> Trabajo:
    if not _CANDADO_EJECUCION.acquire(blocking=False):
        raise FlujoOcupado("Ya hay un flujo en ejecución; espera a que termine (comparten los mismos contenedores).")
    trabajo = Trabajo(id=uuid.uuid4().hex[:12], sql=sql, registros=registros, nombre_archivo=nombre_archivo)
    with _CANDADO_REGISTRO:
        _TRABAJOS[trabajo.id] = trabajo
        # conserva solo las 20 ejecuciones más recientes
        for viejo in sorted(_TRABAJOS.values(), key=lambda t: t.creado)[:-20]:
            _TRABAJOS.pop(viejo.id, None)
    threading.Thread(target=_ejecutar, args=(trabajo,), daemon=True, name=f"flujo-{trabajo.id}").start()
    return trabajo


def obtener(id_trabajo: str) -> Optional[Trabajo]:
    return _TRABAJOS.get(id_trabajo)


def recientes() -> List[Trabajo]:
    return sorted(_TRABAJOS.values(), key=lambda t: t.creado, reverse=True)
