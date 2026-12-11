# Video sustentacion
link
https://docs.google.com/videos/d/19BbkxK_hKNffW2BEjyADVPc0-h8qMSSjCyJopA9QjTA/play?usp=sharing

# Orquestador de persistencia políglota con agentes de IA (Django)

Aplicación web en **Django** que recibe un script SQL (MySQL o PostgreSQL), detecta su dialecto, lo valida y corrige con Gemini, crea el esquema en un sandbox Docker, lo puebla con la cantidad exacta de registros que pida el usuario y migra esquema y datos a **MongoDB** (documental), **Apache Cassandra** (columnar) y **Neo4j** (grafos).

## Arquitectura por capas

```
proyecto_poliglota/
├── manage.py
├── poliglota_web/           # Configuración del proyecto Django (settings, urls, wsgi)
├── interfaz/                # CAPA DE PRESENTACIÓN (Django app)
│   ├── views.py             #   vistas y API JSON (sin lógica de agentes ni SQL)
│   ├── forms.py             #   validación de archivo .sql y rango 1–50
│   ├── servicio_trabajos.py #   ejecución en hilo de fondo + estado para la consola en vivo
│   ├── templates/interfaz/inicio.html
│   └── static/interfaz/     #   app.js (sondeo del estado, pestañas de resultados), estilos.css
├── agentes/                 # CAPA DE LÓGICA (agentes de IA)
│   ├── orquestador.py       #   ejecuta las 6 fases en secuencia
│   ├── fase1_deteccion_correccion.py
│   ├── fase2_inspeccion.py
│   ├── fase3_poblado.py  (+ generador_valores.py)
│   ├── fase4_mongodb.py
│   ├── fase5_cassandra.py
│   ├── fase6_neo4j.py
│   ├── gemini.py            #   único punto de contacto con Gemini
│   ├── patrones.py          #   patrones ponderados por motor
│   └── utilidades_sql.py, conversion.py
├── conexiones/              # CAPA DE DATOS
│   ├── config.py            #   lee credenciales de variables de entorno (.env)
│   ├── sql.py               #   PostgreSQL / MySQL
│   └── nosql.py             #   MongoDB, Cassandra (cqlsh en Docker), Neo4j
├── ejemplos_sql/            # scripts de prueba con errores intencionales
├── docs/INFORME_TECNICO.md  # informe de evidencias (plantilla para capturas)
├── docker-compose.yml       # los 5 motores
├── requirements.txt
└── .env.example
```

## Las seis fases del flujo multi-agente

| Fase | Agente | Qué hace |
|---|---|---|
| 1 | Detector + Corrector | Quita comentarios y literales, puntúa patrones ponderados (MySQL vs PostgreSQL), valida con **sqlglot** y ejecuta el script real en el contenedor dentro de una transacción con **ROLLBACK**. Si falla, **Gemini** corrige en un ciclo de reintentos (máx. `MAX_REINTENTOS_CORRECCION`) hasta pasar ambas validaciones; rechaza correcciones que borren tablas. |
| 2 | Inspector | Aplica el DDL corregido en la base `sandbox` y lee `information_schema`: tablas, tipos, PK, UNIQUE, CHECK y FK (incluidas compuestas). Calcula el orden topológico y detecta tablas puente N:M. |
| 3 | Poblador | Inserta **exactamente N** filas por tabla (padres antes que hijos). Cada fila va en un SAVEPOINT; si viola NOT NULL / UNIQUE / CHECK / FK, diagnostica el error y regenera los valores (y como último recurso pide a Gemini una fila válida). Verifica con `COUNT(*)` y con una consulta de huérfanos por cada FK. |
| 4 | Documental | Embebe relaciones 1:N fuertes (la hija no es referenciada por nadie más) y referencia por `_id` las N:M, entidades independientes y auto-relaciones. Crea índices en los campos de referencia y verifica conteos. |
| 5 | Columnar | Modelo *query-driven*: `<tabla>_por_id` (partición = PK) y `<hija>_por_<padre>` (partición = FK, clustering = PK de la hija, columnas del padre desnormalizadas). Carga con `cqlsh` en el contenedor y verifica con `COUNT(*)`. |
| 6 | Grafos | Etiquetas por entidad, FK → relaciones dirigidas con propiedades, tablas puente → relación directa con los atributos de la tabla como propiedades. Restricciones de unicidad por PK y verificación de conteos. |

En las fases 4–6 Gemini propone el plan (qué embeber, clustering adicional, nombres de etiquetas y relaciones); el agente **valida** cada decisión contra el esquema real y, si Gemini no está disponible o propone algo inconsistente, aplica su regla heurística. La justificación de cada agente se muestra en la interfaz.

## Requisitos

- Python 3.12 o superior
- Docker Desktop (con `docker compose`)
- Una clave de API de Gemini (https://aistudio.google.com/apikey)

## Instalación paso a paso

```bash
# 1. Entorno virtual
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux / macOS

# 2. Dependencias
pip install -r requirements.txt

# 3. Variables de entorno
copy .env.example .env          # Windows  (cp en Linux/macOS)
#    edita .env y pon tu GEMINI_API_KEY

# 4. Levantar los 5 motores
docker compose up -d
docker compose ps               # espera a que todos digan "healthy" (Cassandra tarda 1-2 min)

# 5. Ejecutar la interfaz web
python manage.py runserver
```

Abre http://127.0.0.1:8000/ . En la cabecera verás el estado de cada motor y de Gemini.

## Uso

1. Selecciona un archivo `.sql` (o elige uno de `ejemplos_sql/`). El contenido se muestra en el área de texto y se previsualiza el dialecto.
2. Indica los registros por tabla (1–50, validado en el navegador y en el servidor).
3. Pulsa **Ejecutar flujo completo**. El flujo corre en un hilo de fondo; la barra de fases y la consola se actualizan cada segundo sin bloquear la página.
4. Revisa las pestañas: Dialecto (patrones y puntaje), SQL original vs corregido (diff + descarga), Esquema/PK/FK y poblado, MongoDB, Cassandra, Neo4j y Consultas del script.

## Verificación en cada motor

| Motor | Cómo verificar |
|---|---|
| PostgreSQL | DBeaver → `127.0.0.1:5433`, base `sandbox`, usuario `admin` |
| MySQL | DBeaver → `127.0.0.1:3307`, base `sandbox`, usuario `root` |
| MongoDB | Compass → `mongodb://127.0.0.1:27017` o `docker exec -it mongo_destino mongosh migracion_poliglota` |
| Cassandra | `docker exec -it cassandra_destino cqlsh` → `DESCRIBE KEYSPACE migracion_poliglota;` |
| Neo4j | http://localhost:7474 (neo4j / la clave de `.env`) → `MATCH p=()-[r]->() RETURN p LIMIT 100` |

## Scripts de prueba

- `ejemplos_sql/mysql_tienda_con_errores.sql`: 5 tablas (incluye tabla puente N:M), ENUM, CHECK, procedimiento con `DELIMITER` y 5 errores marcados `[E1]..[E5]`.
- `ejemplos_sql/postgres_universidad_con_errores.sql`: 5 tablas, SERIAL, TIMESTAMPTZ, CHECK, función PL/pgSQL y 5 errores marcados.
- `ejemplos_sql/referencia_corregida/`: las mismas bases ya corregidas, útiles para probar sin clave de Gemini.

## Solución de problemas

- **Cassandra no arranca y el log dice `Saved cluster name Test Cluster != configured name ...`** (falla en `SystemKeyspace.checkHealth`): el contenedor reutilizó datos de una versión anterior con otro nombre de clúster. Bórralo junto con su volumen y vuelve a crearlo:
  ```bash
  docker compose rm -sfv cassandra_destino
  docker compose up -d cassandra_destino
  ```
- **Cassandra termina con `Exited (137)`**: le falta memoria; asigna 4 GB o más a Docker Desktop (Settings → Resources o `.wslconfig`).
- Cassandra tarda 2–3 minutos en quedar `healthy`; la cabecera de la web muestra cuándo responde.

## Notas de diseño

- **ROLLBACK en MySQL**: el DDL de MySQL hace COMMIT implícito, por eso la validación se ejecuta en una base efímera `sandbox_validacion` que se elimina al terminar; el DML sí queda dentro de `START TRANSACTION … ROLLBACK`. En PostgreSQL todo (incluido el DDL) se revierte con ROLLBACK.
- **Cantidad exacta**: los `INSERT/UPDATE` que traiga el script original se omiten al materializar, y las consultas/CALL del script se ejecutan tras el poblado dentro de una transacción que se revierte.
- **Seguridad**: ninguna clave está en el código; todo se lee de `.env` (excluido por `.gitignore`). `DJANGO_SECRET_KEY` se genera al vuelo si no se define.
- Solo se permite un flujo a la vez porque todos comparten los mismos contenedores.
