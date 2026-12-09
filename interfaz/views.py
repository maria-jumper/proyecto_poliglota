"""Vistas (capa de presentación). No contienen lógica de agentes ni SQL:
delegan en agentes.* (lógica) y conexiones.* (datos)."""
import subprocess
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from agentes import gemini
from agentes.fase1_deteccion_correccion import detectar_dialecto
from agentes.orquestador import nombres_fases
from conexiones.config import CASSANDRA_CONTAINER, GEMINI_MODEL, NEO4J_BROWSER_URL

from . import servicio_trabajos
from .forms import MAX_REGISTROS, MIN_REGISTROS, FormularioEjecucion

CARPETA_EJEMPLOS = Path(settings.BASE_DIR) / "ejemplos_sql"


def _ejemplos():
    if not CARPETA_EJEMPLOS.exists():
        return []
    return sorted(str(p.relative_to(CARPETA_EJEMPLOS)).replace("\\", "/") for p in CARPETA_EJEMPLOS.rglob("*.sql"))


@require_GET
def inicio(request):
    return render(request, "interfaz/inicio.html", {
        "form": FormularioEjecucion(),
        "fases": nombres_fases(),
        "ejemplos": _ejemplos(),
        "min_registros": MIN_REGISTROS,
        "max_registros": MAX_REGISTROS,
        "gemini_configurado": gemini.disponible(),
        "modelo": GEMINI_MODEL,
        "neo4j_url": NEO4J_BROWSER_URL,
    })


@require_GET
def ejemplo(request, nombre: str):
    if nombre not in _ejemplos():
        raise Http404("Ejemplo no encontrado")
    return HttpResponse((CARPETA_EJEMPLOS / nombre).read_text(encoding="utf-8"), content_type="text/plain; charset=utf-8")


@require_POST
def api_detectar(request):
    sql = request.POST.get("script", "")
    if not sql.strip():
        return JsonResponse({"error": "Script vacío"}, status=400)
    return JsonResponse(detectar_dialecto(sql))


@require_POST
def api_ejecutar(request):
    form = FormularioEjecucion(request.POST, request.FILES)
    if not form.is_valid():
        errores = [e for lista in form.errors.values() for e in lista]
        return JsonResponse({"error": " ".join(errores)}, status=400)
    try:
        trabajo = servicio_trabajos.lanzar(form.cleaned_data["sql"], form.cleaned_data["registros"], form.cleaned_data["nombre_archivo"])
    except servicio_trabajos.FlujoOcupado as e:
        return JsonResponse({"error": str(e)}, status=409)
    return JsonResponse({"id": trabajo.id}, status=202)


@require_GET
def api_trabajo(request, id_trabajo: str):
    trabajo = servicio_trabajos.obtener(id_trabajo)
    if not trabajo:
        return JsonResponse({"error": "Ejecución no encontrada (¿se reinició el servidor?)"}, status=404)
    try:
        desde = max(0, int(request.GET.get("desde", 0)))
    except ValueError:
        desde = 0
    return JsonResponse(trabajo.instantanea(desde), json_dumps_params={"ensure_ascii": False})


@require_GET
def descargar_sql(request, id_trabajo: str):
    trabajo = servicio_trabajos.obtener(id_trabajo)
    corregido = trabajo and (trabajo.resultado.get("correccion") or {}).get("sql_corregido")
    if not corregido:
        raise Http404("No hay script corregido para esta ejecución")
    nombre = Path(trabajo.nombre_archivo or "script.sql").stem + "_corregido.sql"
    respuesta = HttpResponse(corregido, content_type="application/sql; charset=utf-8")
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
    return respuesta


@require_GET
def api_motores(request):
    """Comprueba rápidamente que los 5 contenedores respondan."""
    from conexiones.nosql import cliente_mongo, driver_neo4j
    from conexiones.sql import probar_conexion

    estado = {"PostgreSQL": probar_conexion("postgres"), "MySQL": probar_conexion("mysql")}
    try:
        c = cliente_mongo()
        c.admin.command("ping")
        c.close()
        estado["MongoDB"] = True
    except Exception:
        estado["MongoDB"] = False
    try:
        r = subprocess.run(["docker", "exec", CASSANDRA_CONTAINER, "cqlsh", "-e", "SELECT release_version FROM system.local"],
                           capture_output=True, text=True, timeout=25)
        estado["Cassandra"] = r.returncode == 0
    except Exception:
        estado["Cassandra"] = False
    try:
        d = driver_neo4j()
        d.verify_connectivity()
        d.close()
        estado["Neo4j"] = True
    except Exception:
        estado["Neo4j"] = False
    estado["Gemini"] = gemini.disponible()
    return JsonResponse(estado)
