"""Conversión de valores Python leídos de SQL a los tipos de cada motor destino."""
import json
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from bson.decimal128 import Decimal128


def a_mongo(v: Any) -> Any:
    if isinstance(v, Decimal):
        return Decimal128(v)
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    if isinstance(v, (time, timedelta, uuid.UUID)):
        return str(v)
    if isinstance(v, (set, frozenset)):
        return sorted(v)
    if isinstance(v, (bytearray, memoryview)):
        return bytes(v)
    return v


def a_neo4j(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (timedelta, uuid.UUID)):
        return str(v)
    if isinstance(v, (set, frozenset)):
        return sorted(v)
    if isinstance(v, (bytearray, memoryview)):
        return bytes(v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False, default=str)
    if isinstance(v, list):
        return [a_neo4j(x) for x in v]
    return v


def tipo_cql(col: dict) -> str:
    t = (col.get("tipo") or "").lower()
    completo = (col.get("tipo_completo") or "").lower()
    if t in ("boolean", "bool") or completo.startswith("tinyint(1)"):
        return "boolean"
    if t in ("tinyint",):
        return "int"
    if t in ("smallint", "int2", "smallserial"):
        return "int"
    if t in ("int", "integer", "int4", "mediumint", "serial"):
        return "bigint" if col.get("unsigned") else "int"
    if t in ("bigint", "int8", "bigserial"):
        return "bigint"
    if t in ("numeric", "decimal", "money"):
        return "decimal"
    if t in ("real", "float", "float4"):
        return "float"
    if t in ("double", "double precision", "float8"):
        return "double"
    if t == "date":
        return "date"
    if t.startswith("timestamp") or t == "datetime":
        return "timestamp"
    if t == "uuid":
        return "uuid"
    if t in ("bytea", "blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary"):
        return "blob"
    if t == "year":
        return "int"
    return "text"


def literal_cql(v: Any, tipo: str) -> str:
    if v is None:
        return "null"
    if tipo == "boolean":
        return "true" if bool(v) else "false"
    if tipo in ("int", "bigint"):
        return str(int(v))
    if tipo in ("decimal", "float", "double"):
        return str(v)
    if tipo == "date":
        return f"'{v.isoformat() if hasattr(v, 'isoformat') else v}'"
    if tipo == "timestamp":
        if isinstance(v, datetime):
            return f"'{v.strftime('%Y-%m-%d %H:%M:%S')}'"
        if isinstance(v, date):
            return f"'{v.isoformat()} 00:00:00'"
        return f"'{v}'"
    if tipo == "uuid":
        return str(v)
    if tipo == "blob":
        return "0x" + bytes(v).hex()
    if isinstance(v, (set, frozenset, list)):
        v = ",".join(map(str, sorted(v) if isinstance(v, (set, frozenset)) else v))
    elif isinstance(v, (dict,)):
        v = json.dumps(v, ensure_ascii=False)
    return "'" + str(v).replace("'", "''") + "'"


def a_json(v: Any) -> Any:
    """Serialización para la interfaz web."""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, Decimal128):
        return float(v.to_decimal())
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "0x" + bytes(v).hex()[:32]
    if isinstance(v, (timedelta, uuid.UUID)):
        return str(v)
    if isinstance(v, (set, frozenset)):
        return sorted(v)
    if isinstance(v, dict):
        return {str(k): a_json(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [a_json(x) for x in v]
    if hasattr(v, "binary") or type(v).__name__ == "ObjectId":
        return str(v)
    return v
