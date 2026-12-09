"""Capa de acceso a MongoDB, Apache Cassandra (cqlsh en Docker) y Neo4j."""
import subprocess

from neo4j import GraphDatabase
from pymongo import MongoClient

from .config import (
    CASSANDRA_CONTAINER,
    MONGO_DB,
    MONGO_URI,
    NEO4J_PASSWORD,
    NEO4J_URI,
    NEO4J_USER,
)


# ---------------------------------------------------------------- MongoDB
def cliente_mongo() -> MongoClient:
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)


def base_mongo(cliente: MongoClient):
    return cliente[MONGO_DB]


# -------------------------------------------------------------- Cassandra
class ErrorCQL(RuntimeError):
    pass


def ejecutar_cqlsh(script: str, timeout: int = 600) -> str:
    """Ejecuta un script CQL con cqlsh dentro del contenedor de Cassandra.

    cqlsh no siempre devuelve código de salida distinto de cero ante errores
    cuando lee de stdin, así que también se revisa stderr.
    """
    try:
        res = subprocess.run(
            ["docker", "exec", "-i", CASSANDRA_CONTAINER, "cqlsh", "--no-color"],
            input=script,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError as e:
        raise ErrorCQL("No se encontró el comando 'docker'. ¿Está Docker Desktop instalado y en el PATH?") from e
    except subprocess.TimeoutExpired as e:
        raise ErrorCQL("cqlsh excedió el tiempo de espera.") from e

    errores = [l for l in (res.stderr or "").splitlines() if "error" in l.lower() or "exception" in l.lower()]
    if res.returncode != 0 or errores:
        raise ErrorCQL("\n".join(errores) or res.stderr.strip() or res.stdout.strip() or "Error desconocido en cqlsh")
    return res.stdout


# ------------------------------------------------------------------ Neo4j
def driver_neo4j():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
