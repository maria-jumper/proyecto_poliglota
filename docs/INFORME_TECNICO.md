# Informe técnico de evidencias

**Curso:** Bases de Datos II · **Proyecto:** Persistencia políglota con agentes de IA
**Integrantes:** _(completar)_ · **Repositorio:** _(enlace)_ · **Video:** _(enlace)_

> Las capturas marcadas ✅ ya están en `docs/capturas/` (ejecución real de la interfaz).
> Las marcadas ⬜ deben tomarse en tu equipo con las herramientas indicadas y guardarse con ese nombre.

## 1. Entorno
- `docker compose ps` con los 5 servicios en estado *healthy* ⬜ `docs/capturas/00_docker_compose_ps.png`
- Versión de Python y `pip list` relevante ⬜

## 2. Interfaz web (Django)
- Carga y previsualización del script, dialecto previsto ✅ ![](capturas/01_carga_script.png)
- Ejecución con consola en tiempo real y barra de fases ✅ ![](capturas/02_ejecucion_completa.png)
- Pestaña *SQL original vs corregido* tras corregir un script con errores (requiere GEMINI_API_KEY) ⬜ `04_correccion_gemini.png`

## 3. Fase 1 – Detección y corrección
Describir: patrones encontrados, puntaje, errores reportados por sqlglot y Docker, número de intentos de Gemini.

| Script | Motor detectado | Puntaje MySQL / PG | Errores originales | Intentos |
|---|---|---|---|---|
| mysql_tienda_con_errores.sql | MySQL | | 5 | |
| postgres_universidad_con_errores.sql | PostgreSQL | | 5 | |

## 4. Fases 2 y 3 – Esquema real y poblado
- Pestaña *Esquema, PK/FK y poblado* ✅ ![](capturas/03_resultados_esquema.png)
- DBeaver mostrando las tablas pobladas y el diagrama ER (PostgreSQL y MySQL) ⬜ `05_dbeaver_pg.png`, `06_dbeaver_mysql.png`
- Consulta `SELECT COUNT(*)` por tabla en DBeaver ⬜

## 5. Fase 4 – MongoDB
- Pestaña MongoDB con decisiones embebido/referencia ✅ ![](capturas/03_resultados_mongo.png)
- MongoDB Compass o mongosh mostrando un documento con subdocumentos embebidos ⬜ `07_compass.png`
- mongosh: `db.categorias.find().limit(10)` sobre `migracion_poliglota` ✅ ![](capturas/mongo_comprobacion_terminal.png)

## 6. Fase 5 – Apache Cassandra
- Pestaña Cassandra (claves de partición y clustering) ✅ ![](capturas/03_resultados_cassandra.png)
- `cqlsh`: `DESCRIBE KEYSPACE migracion_poliglota;` y un `SELECT ... WHERE <partición> = ...` ⬜ `08_cqlsh.png`
- cqlsh: `DESCRIBE TABLES;` y `SELECT` por id en `migracion_poliglota` ✅ ![](capturas/cassandra_comprobacion_terminal.png)

## 7. Fase 6 – Neo4j
- Pestaña Neo4j ✅ ![](capturas/03_resultados_neo4j.png)
- Neo4j Browser: `MATCH p=()-[r]->() RETURN p LIMIT 100` (grafo visual) ⬜ `09_neo4j_browser.png`

## 8. Decisiones de modelado (para la sustentación)
- **MongoDB:** se embebe una tabla hija solo si no la referencia ninguna otra tabla (1:N fuerte o 1:1); las N:M se guardan como arreglo de ids en la entidad dueña; las entidades referenciadas por otras se mantienen como colecciones con referencia por `_id`.
- **Cassandra:** una tabla por consulta; partición = id de la entidad o id del padre; clustering = PK de la hija (garantiza unicidad); columnas del padre copiadas para evitar JOIN.
- **Neo4j:** nodos por entidad, FK → relación hijo→padre con propiedades, tabla puente → relación directa con sus atributos como propiedades.

## 9. Conclusiones
_(completar)_
