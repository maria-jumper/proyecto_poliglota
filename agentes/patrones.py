"""Patrones ponderados para distinguir MySQL de PostgreSQL: (regex, peso, etiqueta).

Peso 5 = rasgo exclusivo del motor, 3 = muy característico, 1 = indicio débil.
Se evalúan sobre el script SIN comentarios ni literales de texto.
"""
from typing import List, Tuple

Patron = Tuple[str, int, str]

PATRONES_MYSQL: List[Patron] = [
    (r"`[^`\s]+`", 5, "identificadores con backticks"),
    (r"\bAUTO_INCREMENT\b", 5, "AUTO_INCREMENT"),
    (r"\bENGINE\s*=\s*\w+", 5, "ENGINE=..."),
    (r"\b(?:DEFAULT\s+)?(?:CHARACTER\s+SET|CHARSET)\s*=?\s*\w+", 5, "CHARSET / CHARACTER SET"),
    (r"\bON\s+DUPLICATE\s+KEY\s+UPDATE\b", 5, "ON DUPLICATE KEY UPDATE"),
    (r"^\s*DELIMITER\s+\S+", 5, "DELIMITER (rutinas)"),
    (r"\bSHOW\s+(?:TABLES|DATABASES|COLUMNS|CREATE\s+TABLE)\b", 5, "SHOW ..."),
    (r"\bUNSIGNED\b", 5, "UNSIGNED"),
    (r"\bENUM\s*\(", 3, "columna ENUM(...) en línea"),
    (r"\b(?:TINYINT|MEDIUMINT|LONGTEXT|MEDIUMTEXT|TINYTEXT|LONGBLOB)\b", 3, "tipos propios de MySQL"),
    (r"\b(?:IFNULL|GROUP_CONCAT|DATE_FORMAT|LAST_INSERT_ID|CURDATE|NOW)\s*\(", 3, "funciones MySQL"),
    (r"\bLIMIT\s+\d+\s*,\s*\d+\b", 3, "LIMIT offset, cantidad"),
    (r"\bCOMMENT\s+''", 3, "COMMENT '...' en columnas"),
    (r"\b(?:UNIQUE\s+)?KEY\s+\w+\s*\(", 3, "índice KEY nombre(...) en CREATE TABLE"),
    (r"\bDATETIME(?:\s*\(\d+\))?\b", 1, "DATETIME"),
    (r"\bUSE\s+\w+\s*;", 1, "USE base;"),
]

PATRONES_POSTGRES: List[Patron] = [
    (r"\b(?:SMALLSERIAL|SERIAL|BIGSERIAL)\b", 5, "SERIAL / BIGSERIAL"),
    (r"::\s*[a-zA-Z_][a-zA-Z0-9_]*", 5, "cast ::tipo"),
    (r"\bILIKE\b", 5, "ILIKE"),
    (r"\bON\s+CONFLICT\b", 5, "ON CONFLICT"),
    (r"\bCREATE\s+EXTENSION\b", 5, "CREATE EXTENSION"),
    (r"\$[a-zA-Z_]*\$", 5, "bloque dollar-quoted $$...$$"),
    (r"\bLANGUAGE\s+plpgsql\b", 5, "LANGUAGE plpgsql"),
    (r"\b(?:JSONB|BYTEA|TIMESTAMPTZ|UUID|INET|CIDR|TSVECTOR)\b", 5, "tipos nativos de PostgreSQL"),
    (r"\bCREATE\s+TYPE\s+\w+\s+AS\s+ENUM\b", 5, "CREATE TYPE ... AS ENUM"),
    (r"\bRETURNING\s+(?:\*|[a-zA-Z_]\w*)", 3, "RETURNING"),
    (r"\b(?:STRING_AGG|ARRAY_AGG|DATE_TRUNC|GENERATE_SERIES)\s*\(", 3, "funciones PostgreSQL"),
    (r"\b(?:VARCHAR\s*\(\d+\)|TEXT|INT(?:EGER)?)\s*\[\s*\]", 3, "arreglos tipo[]"),
    (r"\bTIMESTAMP\s+WITH(?:OUT)?\s+TIME\s+ZONE\b", 3, "TIMESTAMP WITH TIME ZONE"),
    (r"\bDOUBLE\s+PRECISION\b", 1, "DOUBLE PRECISION"),
    (r"\bGENERATED\s+(?:ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", 1, "GENERATED AS IDENTITY"),
]
