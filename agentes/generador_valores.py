"""Generación de valores sintéticos realistas según el tipo SQL, el nombre de la
columna y las restricciones CHECK/ENUM leídas del catálogo."""
import json
import random
import re
import string
import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional

from faker import Faker

ENTEROS = {"int", "integer", "int4", "smallint", "int2", "bigint", "int8", "tinyint", "mediumint", "serial", "bigserial", "smallserial"}
DECIMALES = {"numeric", "decimal", "money"}
FLOTANTES = {"real", "float", "double", "double precision", "float4", "float8"}
TEXTOS = {"character varying", "varchar", "character", "char", "text", "tinytext", "mediumtext", "longtext", "citext", "bpchar", "name"}
RANGO_ENTEROS = {
    "tinyint": (-128, 127), "smallint": (-32768, 32767), "int2": (-32768, 32767),
    "mediumint": (-8388608, 8388607), "int": (-2**31, 2**31 - 1), "integer": (-2**31, 2**31 - 1),
    "int4": (-2**31, 2**31 - 1), "bigint": (-2**63, 2**63 - 1), "int8": (-2**63, 2**63 - 1),
}

PERSONAS = re.compile(
    r"client|estudiant|alumn|profesor|docent|emplead|usuari|person|autor|pacient|medic|doctor|"
    r"vendedor|socio|miembro|conductor|propietari|contact|huesped|lector|tecnic|instructor|cajer|"
    r"user|customer|employee|student|teacher|author|duen|tutor|afiliad|jugador|entrenador|actor", re.I)

PALABRAS = ["Andino", "Caribe", "Pacífico", "Central", "Norte", "Sur", "Premium", "Clásico", "Express",
            "Plus", "Básico", "Digital", "Global", "Nacional", "Verde", "Azul", "Real", "Nuevo", "Mayor", "Prime"]
ESTADOS = ["ACTIVO", "INACTIVO", "PENDIENTE"]


def singular(nombre: str) -> str:
    n = nombre.lower()
    if n.endswith("es") and len(n) > 4 and n[-3] in "lrndzj":
        return n[:-2]
    if n.endswith("s") and len(n) > 3:
        return n[:-1]
    return n


def analizar_checks(checks: List[str], columnas: List[str]) -> Dict[str, Dict[str, Any]]:
    """Extrae de las cláusulas CHECK listas de valores permitidos y rangos numéricos por columna."""
    reglas: Dict[str, Dict[str, Any]] = {}
    for clausula in checks:
        texto = clausula or ""
        mencionadas = [c for c in columnas if re.search(rf"(?<![\w]){re.escape(c)}(?![\w])", texto, re.I)]
        for col in mencionadas:
            r = reglas.setdefault(col, {})
            cq = rf"[`\"]?{re.escape(col)}[`\"]?\)*(?:\s*::\s*\w+(?:\s+\w+)?\)*)?"
            if len(mencionadas) == 1 and re.search(r"\bIN\b|\bANY\b|=", texto, re.I) and not re.search(r"[<>]", texto):
                literales = [l.replace("''", "'") for l in re.findall(r"'((?:[^']|'')*)'", texto)]
                if literales:
                    r["opciones"] = literales
                    continue
                numeros = re.findall(r"(?<![\w.])(-?\d+(?:\.\d+)?)(?![\w.])", texto)
                if re.search(r"\bIN\b|\bANY\b", texto, re.I) and numeros:
                    r["opciones"] = [Decimal(x) if "." in x else int(x) for x in numeros]
                    continue
            m = re.search(rf"{cq}\s+BETWEEN\s+\(*'?(-?\d+(?:\.\d+)?)'?\)*(?:::\w+)?\s+AND\s+\(*'?(-?\d+(?:\.\d+)?)", texto, re.I)
            if m:
                r["min"], r["max"] = Decimal(m.group(1)), Decimal(m.group(2))
            for op, num in re.findall(rf"{cq}\s*(>=|>|<=|<)\s*\(*\s*'?(-?\d+(?:\.\d+)?)", texto, re.I):
                v = Decimal(num)
                if op in (">", ">="):
                    v = v + (Decimal("0.01") if op == ">" else 0)
                    r["min"] = max(r.get("min", v), v)
                else:
                    v = v - (Decimal("0.01") if op == "<" else 0)
                    r["max"] = min(r.get("max", v), v)
            for num, op in re.findall(rf"(-?\d+(?:\.\d+)?)\)*\s*(>=|>|<=|<)\s*\(*{cq}", texto, re.I):
                v = Decimal(num)
                if op in ("<", "<="):
                    v = v + (Decimal("0.01") if op == "<" else 0)
                    r["min"] = max(r.get("min", v), v)
                else:
                    v = v - (Decimal("0.01") if op == ">" else 0)
                    r["max"] = min(r.get("max", v), v)
    return reglas


class GeneradorValores:
    def __init__(self, semilla: Optional[int] = None):
        self.rnd = random.Random(semilla)
        self.fake = Faker("es_CO")
        self.fake.seed_instance(semilla)

    # -------------------------------------------------------------- texto
    def _texto(self, tabla: str, col: str, idx: int, largo: Optional[int], unico: bool, tiene_apellido: bool) -> str:
        n = col.lower()
        f = self.fake
        persona = bool(PERSONAS.search(tabla))
        if "email" in n or "correo" in n:
            v = f"{f.user_name()}{idx}@{f.free_email_domain()}"
        elif any(k in n for k in ("telefono", "teléfono", "celular", "movil", "phone", "tel_")):
            v = f"3{self.rnd.randint(0, 2)}{self.rnd.randint(0, 9)}{self.rnd.randint(1000000, 9999999)}"
        elif "apellido" in n or "last_name" in n:
            v = f.last_name()
        elif n in ("nombre", "nombres", "name", "first_name", "nombre_completo", "full_name") or n.startswith("nombre_"):
            if persona or "client" in n or "complet" in n:
                v = f.first_name() if (tiene_apellido and "complet" not in n) else f.name()
            else:
                v = f"{singular(tabla).replace('_', ' ').title()} {self.rnd.choice(PALABRAS)} {idx}"
        elif any(k in n for k in ("direccion", "dirección", "address")):
            v = f.street_address()
        elif "ciudad" in n or n == "city" or "municipio" in n:
            v = f.city()
        elif "departamento" in n or "region" in n or "provincia" in n:
            v = f.department()
        elif "pais" in n or "país" in n or "country" in n:
            v = self.rnd.choice(["Colombia", "México", "Perú", "Chile", "Argentina", "Ecuador", "España"])
        elif any(k in n for k in ("descripcion", "descripción", "detalle", "observacion", "comentario", "resena", "reseña", "mensaje", "contenido", "texto")):
            v = f"{self.rnd.choice(['Excelente', 'Buen', 'Registro de', 'Nota sobre', 'Revisión de'])} {singular(tabla).replace('_', ' ')} número {idx}"
        elif "titulo" in n or "título" in n or "title" in n or "asunto" in n:
            v = f"{self.rnd.choice(['Introducción a', 'Manual de', 'Historia de', 'Fundamentos de', 'Guía de'])} {self.rnd.choice(['Bases de Datos', 'Python', 'Redes', 'Economía', 'Literatura', 'Física', 'Diseño'])} {idx}"
        elif any(k in n for k in ("codigo", "código", "sku", "ref", "placa", "isbn", "serial", "matricula", "code")):
            v = f"{(singular(tabla)[:3] or 'COD').upper()}-{idx:04d}"
        elif any(k in n for k in ("documento", "cedula", "cédula", "dni", "nit", "identificacion", "pasaporte")):
            v = str(10_000_000 + idx * 7919 + self.rnd.randint(0, 7000))
        elif "periodo" in n or "semestre" in n:
            v = f"{self.rnd.randint(2019, 2026)}-{self.rnd.randint(1, 2)}"
        elif "edificio" in n or "bloque" in n or "sede" in n:
            v = f"Bloque {self.rnd.randint(1, 40)}"
        elif "estado" in n or "status" in n:
            v = self.rnd.choice(ESTADOS)
        elif "genero" in n or "género" in n or "sexo" in n:
            v = self.rnd.choice(["M", "F"])
        elif "url" in n or "web" in n or "sitio" in n:
            v = f"https://www.{f.domain_word()}{idx}.com"
        elif n in ("usuario", "username", "login", "user", "alias", "nick"):
            v = f"{f.user_name()}{idx}"
        elif any(k in n for k in ("password", "clave", "contrasena", "contraseña", "hash")):
            v = uuid.uuid4().hex
        elif "color" in n:
            v = self.rnd.choice(["Rojo", "Azul", "Verde", "Negro", "Blanco", "Gris", "Amarillo"])
        elif any(k in n for k in ("empresa", "compania", "compañia", "proveedor", "editorial", "marca")):
            v = f.company()
        elif any(k in n for k in ("cargo", "puesto", "ocupacion", "profesion", "especialidad")):
            v = f.job()
        elif any(k in n for k in ("categoria", "tipo", "clase", "genero_")):
            v = f"{col.replace('_', ' ').title()} {self.rnd.choice(PALABRAS)}"
        else:
            v = f"{col.replace('_', ' ')} {idx}"
        if unico and str(idx) not in v:
            v = f"{v} {idx}"
        if largo:
            if largo <= 3:
                return "".join(self.rnd.choice(string.ascii_uppercase) for _ in range(largo))
            if len(v) > largo:
                sufijo = str(idx) if unico else ""
                v = v[: largo - len(sufijo)] + sufijo
        return v

    # ------------------------------------------------------------- números
    def _rango_semantico(self, col: str, decimal_: bool):
        n = col.lower()
        if "edad" in n or n == "age":
            return 18, 80
        if any(k in n for k in ("cantidad", "stock", "unidades", "existencia", "cupo", "capacidad", "quantity")):
            return 1, 100
        if any(k in n for k in ("anio", "año", "ano", "year")):
            return 2000, 2025
        if "semestre" in n:
            return 1, 10
        if "credito" in n:
            return 1, 6
        if any(k in n for k in ("nota", "calificacion", "promedio", "puntaje", "rating", "estrellas")):
            return (0, 5) if decimal_ else (1, 5)
        if any(k in n for k in ("descuento", "porcentaje", "iva", "tasa", "impuesto")):
            return 0, 30
        if any(k in n for k in ("precio", "valor", "costo", "total", "presupuesto", "ingreso", "gasto", "capital", "salario", "sueldo", "monto", "saldo", "subtotal", "pago", "price", "amount")):
            return 5000, 2_000_000
        if any(k in n for k in ("piso", "numero", "número", "num", "orden", "nivel", "prioridad")):
            return 1, 50
        return 1, 1000

    def _numero(self, col: Dict[str, Any], regla: Dict[str, Any], intento: int) -> Any:
        tipo = col["tipo"].lower()
        es_entero = tipo in ENTEROS
        lo, hi = self._rango_semantico(col["nombre"], not es_entero)
        if intento > 3:
            lo, hi = 1, 9
        if tipo in DECIMALES and col.get("precision"):
            escala = col.get("escala") or 0
            maximo = Decimal(10) ** (col["precision"] - escala) - (Decimal(1) / (Decimal(10) ** escala))
            hi = min(Decimal(hi), maximo)
            lo = min(Decimal(lo), hi)
        if es_entero:
            base = "tinyint" if tipo == "tinyint" else ("smallint" if tipo in ("smallint", "int2") else tipo)
            rlo, rhi = RANGO_ENTEROS.get(base, (-2**31, 2**31 - 1))
            if col.get("unsigned"):
                rlo, rhi = 0, rhi * 2 + 1
            hi, lo = min(hi, rhi), max(lo, rlo)
        if "min" in regla:
            lo = max(Decimal(str(lo)), regla["min"])
        if "max" in regla:
            hi = min(Decimal(str(hi)), regla["max"])
        if Decimal(str(lo)) > Decimal(str(hi)):
            lo = hi
        if es_entero:
            import math
            return self.rnd.randint(math.ceil(lo), max(math.ceil(lo), math.floor(hi)))
        valor = Decimal(str(self.rnd.uniform(float(lo), float(hi))))
        escala = col.get("escala") if col.get("escala") is not None else 2
        if tipo in DECIMALES:
            return valor.quantize(Decimal(1).scaleb(-escala), rounding=ROUND_HALF_UP) if escala else Decimal(int(valor))
        return round(float(valor), 2)

    # ---------------------------------------------------------------- API
    def valor(self, tabla: str, col: Dict[str, Any], idx: int, regla: Dict[str, Any],
              unico: bool, tiene_apellido: bool, intento: int = 0) -> Any:
        tipo = (col["tipo"] or "").lower()
        nombre = col["nombre"].lower()
        if regla.get("opciones"):
            return self.rnd.choice(regla["opciones"])
        if col.get("valores_enum"):
            return self.rnd.choice(col["valores_enum"])
        tipo_completo = (col.get("tipo_completo") or "").lower()
        if tipo == "boolean" or tipo == "bool" or tipo_completo.startswith("tinyint(1)") or (tipo == "bit" and (col.get("precision") or 1) == 1):
            b = self.rnd.random() < 0.7 if any(k in nombre for k in ("activo", "disponible", "habilitado")) else self.rnd.random() < 0.5
            return b if tipo in ("boolean", "bool") else int(b)
        if tipo in ENTEROS or tipo in DECIMALES or tipo in FLOTANTES or tipo == "year":
            if tipo == "year":
                return self.rnd.randint(2000, 2025)
            return self._numero(col, regla, intento)
        if tipo == "date":
            if "nacimiento" in nombre or "birth" in nombre:
                return self.fake.date_of_birth(minimum_age=18, maximum_age=70)
            return self.fake.date_between(start_date=date(2019, 1, 1), end_date=date(2025, 12, 31))
        if tipo in ("datetime", "timestamp", "timestamp without time zone", "timestamp with time zone"):
            return self.fake.date_time_between(start_date=datetime(2019, 1, 1), end_date=datetime(2025, 12, 31)).replace(microsecond=0)
        if tipo.startswith("time"):
            return self.fake.time_object().replace(microsecond=0)
        if tipo == "interval":
            return timedelta(days=self.rnd.randint(1, 60))
        if tipo in ("json", "jsonb"):
            return json.dumps({"origen": "agente_poblador", "indice": idx, "etiqueta": self.rnd.choice(PALABRAS)})
        if tipo == "uuid":
            return str(uuid.uuid4())
        if tipo in ("bytea", "blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary"):
            return bytes(self.rnd.getrandbits(8) for _ in range(min(col.get("longitud") or 8, 8)))
        if tipo in ("inet", "cidr"):
            return f"192.168.{self.rnd.randint(0, 254)}.{self.rnd.randint(1, 254)}"
        if tipo == "macaddr":
            return self.fake.mac_address()
        if tipo == "array":
            udt = (col.get("udt") or "").lower()
            return [self.rnd.randint(1, 100) for _ in range(3)] if "int" in udt or "numeric" in udt else [self.rnd.choice(PALABRAS) for _ in range(3)]
        if tipo == "set":
            return self.rnd.choice(col.get("valores_enum") or [""])
        largo = col.get("longitud")
        if intento > 5 and largo:
            largo = max(1, largo // 2)
        return self._texto(tabla, col["nombre"], idx, largo, unico, tiene_apellido)

    def clave_texto(self, tabla: str, col: Dict[str, Any], idx: int) -> Any:
        tipo = (col["tipo"] or "").lower()
        if tipo == "uuid":
            return str(uuid.uuid4())
        largo = col.get("longitud") or 20
        base = f"{(singular(tabla)[:3] or 'K').upper()}{idx:03d}"
        if len(base) > largo:
            base = str(idx)[-largo:]
        return base
