"""Configuración central de conexiones.

Todas las credenciales se leen de variables de entorno (archivo .env, excluido
del control de versiones). Los valores por defecto coinciden con
docker-compose.yml para que el entorno local funcione sin configuración extra.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _int(nombre: str, defecto: int) -> int:
    try:
        return int(os.getenv(nombre, defecto))
    except (TypeError, ValueError):
        return defecto


# --- Gemini --------------------------------------------------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_REINTENTOS_CORRECCION = _int("MAX_REINTENTOS_CORRECCION", 5)

# --- Motores relacionales (sandbox) -------------------------------------
SQL_CONFIG = {
    "postgres": {
        "host": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "port": _int("POSTGRES_PORT", 5433),
        "user": os.getenv("POSTGRES_USER", "admin"),
        "password": os.getenv("POSTGRES_PASSWORD", "secret"),
        "dbname": os.getenv("POSTGRES_DB", "sandbox"),
    },
    "mysql": {
        "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
        "port": _int("MYSQL_PORT", 3307),
        "user": "root",
        "password": os.getenv("MYSQL_ROOT_PASSWORD", "secret"),
        "database": os.getenv("MYSQL_DATABASE", "sandbox"),
    },
}

# --- MongoDB -------------------------------------------------------------
MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017/")
MONGO_DB = os.getenv("MONGO_DB", "migracion_poliglota")

# --- Apache Cassandra (se opera con cqlsh dentro del contenedor) --------
CASSANDRA_CONTAINER = os.getenv("CASSANDRA_CONTAINER", "cassandra_destino")
CASSANDRA_KEYSPACE = os.getenv("CASSANDRA_KEYSPACE", "migracion_poliglota")

# --- Neo4j ---------------------------------------------------------------
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "secret123")
NEO4J_BROWSER_URL = os.getenv("NEO4J_BROWSER_URL", "http://localhost:7474")
