import os
from typing import List, Literal, Tuple
from dotenv import load_dotenv

load_dotenv()

Dialecto = Literal["mysql", "postgres"]

MODELO_GEMINI = "gemini-3.5-flash-lite"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

SQL_CONFIG = {
    "postgres": {
        "host": "127.0.0.1", "port": 5433,
        "user": "admin", "password": "secret", "dbname": "sandbox",
    },
    "mysql": {
        "host": "127.0.0.1", "port": 3307,
        "user": "root", "password": "secret", "database": "sandbox",
    },
}

MONGO_URI = "mongodb://127.0.0.1:27017/"
MONGO_DB = "migracion_poliglota"

CASSANDRA_CONTAINER = "cassandra_destino"
CASSANDRA_KEYSPACE = "migracion_poliglota"

NEO4J_URI = "bolt://127.0.0.1:7687"
NEO4J_AUTH = ("neo4j", "secret123")

# Patrones estrictos ponderados: (regex, peso, etiqueta)
PATRONES_MYSQL: List[Tuple[str, int, str]] = [
    (r"`[a-zA-Z_][a-zA-Z0-9_$]*`", 5, "identificador con backticks"),
    (r"\bAUTO_INCREMENT\b", 5, "AUTO_INCREMENT"),
    (r"\bENGINE\s*=\s*(?:InnoDB|MyISAM|MEMORY)\b", 5, "ENGINE=..."),
    (r"\b(?:DEFAULT\s+)?(?:CHARACTER\s+SET|CHARSET)\s*=\s*\w+", 5, "DEFAULT CHARSET"),
    (r"\bON\s+DUPLICATE\s+KEY\s+UPDATE\b", 5, "ON DUPLICATE KEY UPDATE"),
    (r"\bDELIMITER\s+\S+", 5, "DELIMITER (procedimientos)"),
    (r"\bSHOW\s+(?:TABLES|DATABASES|COLUMNS|CREATE\s+TABLE)\b", 5, "SHOW ..."),
    (r"\bUNSIGNED\b", 5, "UNSIGNED"),
    (r"\b(?:TINYINT|MEDIUMINT|LONGTEXT)\b", 3, "tipos MySQL"),
    (r"\b(?:IFNULL|GROUP_CONCAT|DATE_FORMAT|LAST_INSERT_ID)\s*\(", 3, "funciones MySQL"),
    (r"\bLIMIT\s+\d+\s*,\s*\d+\b", 3, "LIMIT offset, count"),
    (r"\bDATETIME(?:\s*\(\d+\))?\b", 1, "DATETIME"),
    (r"\bUSE\s+[`'\"]?[a-zA-Z_]\w*[`'\"]?\s*;", 1, "USE db;"),
]

PATRONES_POSTGRES: List[Tuple[str, int, str]] = [
    (r"\b(?:SMALLSERIAL|SERIAL|BIGSERIAL)\b", 5, "SERIAL / BIGSERIAL"),
    (r"::[a-zA-Z_][a-zA-Z0-9_\[\]]*", 5, "cast ::tipo"),
    (r"\bILIKE\b", 5, "ILIKE"),
    (r"\bON\s+CONFLICT\b", 5, "ON CONFLICT"),
    (r"\bCREATE\s+EXTENSION\b", 5, "CREATE EXTENSION"),
    (r"\$[a-zA-Z_]*\$.*?\$[a-zA-Z_]*\$", 5, "bloque dollar-quoted $$...$$"),
    (r"\bLANGUAGE\s+plpgsql\b", 5, "LANGUAGE plpgsql"),
    (r"\b(?:JSONB|BYTEA|TIMESTAMPTZ|UUID)\b", 5, "tipos nativos Postgres"),
    (r"\bRETURNING\s+(?:\*|[a-zA-Z_]\w*)", 3, "RETURNING"),
    (r"\b(?:STRING_AGG|ARRAY_AGG|DATE_TRUNC)\s*\(", 3, "funciones Postgres"),
    (r"\b(?:VARCHAR\s*\(\d+\)|TEXT|INT(?:EGER)?)\s*\[\s*\]", 3, "arrays tipo[]"),
    (r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", 1, "GENERATED AS IDENTITY"),
]