"""Cliente único para el modelo Gemini (la clave llega solo por variable de entorno)."""
import json
import re
from typing import Any, Optional

from conexiones.config import GEMINI_API_KEY, GEMINI_MODEL

_cliente = None


class GeminiNoDisponible(RuntimeError):
    pass


def disponible() -> bool:
    return bool(GEMINI_API_KEY)


def _obtener_cliente():
    global _cliente
    if not GEMINI_API_KEY:
        raise GeminiNoDisponible(
            "Falta GEMINI_API_KEY. Defínela en el archivo .env (ver .env.example)."
        )
    if _cliente is None:
        from google import genai

        _cliente = genai.Client(api_key=GEMINI_API_KEY)
    return _cliente


def extraer_bloque_codigo(texto: str) -> str:
    m = re.search(r"```(?:[a-zA-Z0-9_+-]+)?\s*\n?(.*?)```", texto or "", re.S)
    return (m.group(1) if m else (texto or "")).strip()


def generar_texto(prompt: str, temperatura: float = 0.1) -> str:
    from google.genai import types

    resp = _obtener_cliente().models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=temperatura),
    )
    return resp.text or ""


def generar_json(prompt: str, temperatura: float = 0.2) -> Any:
    from google.genai import types

    resp = _obtener_cliente().models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=temperatura, response_mime_type="application/json"
        ),
    )
    return json.loads(extraer_bloque_codigo(resp.text or "{}"))


def intentar_json(prompt: str, log=None) -> Optional[Any]:
    """Pide un JSON a Gemini; si no hay clave o falla, devuelve None (el agente usa su heurística)."""
    if not disponible():
        if log:
            log("Gemini no configurado: se aplica el criterio heurístico del agente.", "aviso")
        return None
    try:
        return generar_json(prompt)
    except Exception as e:  # red, cuota, JSON inválido...
        if log:
            log(f"Gemini no respondió un plan válido ({type(e).__name__}: {str(e)[:160]}). Se aplica el criterio heurístico.", "aviso")
        return None
