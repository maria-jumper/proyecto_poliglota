/* Interfaz del orquestador políglota: carga de script, ejecución en segundo plano
   con sondeo del estado y presentación de resultados. Sin dependencias externas. */
(() => {
  "use strict";
  const C = window.CONFIG;
  const $ = (s) => document.querySelector(s);
  const form = $("#form-ejecucion");
  const txt = $("#script");
  const inputArchivo = $("#archivo");
  const numRegistros = $("#registros");
  const rango = $("#registros-rango");
  const btn = $("#btn-ejecutar");
  const consola = $("#consola");
  let trabajoId = null, siguienteEvento = 0, temporizador = null, archivoCargado = null;

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = () => form.querySelector("[name=csrfmiddlewaretoken]").value;
  const pill = (ok, si = "OK", no = "Revisar") => `<span class="pill ${ok ? "verde" : "rojo"}">${ok ? si : no}</span>`;
  const fmt = (v) => (v === null || v === undefined ? "<span class='tenue'>NULL</span>" : typeof v === "object" ? esc(JSON.stringify(v)) : esc(v));

  function tabla(filas, columnas) {
    if (!filas || !filas.length) return "<p class='tenue'>Sin filas.</p>";
    columnas = columnas || Object.keys(filas[0]);
    return `<div class="tabla-scroll"><table><thead><tr>${columnas.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${filas
      .map((f) => `<tr>${columnas.map((c) => `<td>${fmt(f[c])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }

  // ---------------------------------------------------------------- pestañas
  document.querySelectorAll("#pestanas button").forEach((b) =>
    b.addEventListener("click", () => {
      document.querySelectorAll("#pestanas button").forEach((x) => x.classList.toggle("activa", x === b));
      document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("activo", p.id === "panel-" + b.dataset.tab));
    })
  );

  // ------------------------------------------------------- carga del script
  function actualizarInfoScript() {
    const lineas = txt.value ? txt.value.split("\n").length : 0;
    $("#info-script").textContent = `${lineas} líneas · ${txt.value.length} caracteres`;
  }
  let detectarTimer = null;
  function previsualizarDialecto() {
    clearTimeout(detectarTimer);
    detectarTimer = setTimeout(async () => {
      if (!txt.value.trim()) { $("#vista-dialecto").textContent = "Dialecto: —"; return; }
      const fd = new FormData(); fd.append("script", txt.value);
      try {
        const r = await fetch(C.urlDetectar, { method: "POST", body: fd, headers: { "X-CSRFToken": csrf() } });
        const d = await r.json();
        if (r.ok) $("#vista-dialecto").innerHTML = `Dialecto previsto: <span class="pill azul">${esc(d.nombre_motor)}</span> MySQL ${d.puntos_mysql} pts · PostgreSQL ${d.puntos_postgres} pts`;
      } catch (_) { /* vista previa opcional */ }
    }, 500);
  }
  txt.addEventListener("input", () => { actualizarInfoScript(); previsualizarDialecto(); });

  inputArchivo.addEventListener("change", () => {
    const f = inputArchivo.files[0];
    if (!f) return;
    if (!f.name.toLowerCase().endsWith(".sql")) { alertaConsola("Solo se aceptan archivos .sql", "error"); inputArchivo.value = ""; return; }
    const lector = new FileReader();
    lector.onload = () => {
      txt.value = lector.result; archivoCargado = f.name;
      $("#nombre-archivo").textContent = `Cargado: ${f.name} (${(f.size / 1024).toFixed(1)} KB)`;
      $("#ejemplos").value = ""; actualizarInfoScript(); previsualizarDialecto();
    };
    lector.readAsText(f, "utf-8");
  });

  $("#ejemplos").addEventListener("change", async (e) => {
    const nombre = e.target.value;
    if (!nombre) return;
    const r = await fetch(C.urlEjemplo.replace("NOMBRE", encodeURI(nombre)));
    txt.value = await r.text(); archivoCargado = nombre.split("/").pop(); inputArchivo.value = "";
    $("#nombre-archivo").textContent = `Ejemplo: ${nombre}`;
    actualizarInfoScript(); previsualizarDialecto();
  });

  // --------------------------------------------- validación de registros
  function validarRegistros() {
    const v = Number(numRegistros.value);
    const ok = Number.isInteger(v) && v >= C.minRegistros && v <= C.maxRegistros;
    numRegistros.classList.toggle("invalido", !ok);
    const err = $("#error-registros");
    err.hidden = ok;
    err.textContent = ok ? "" : `Ingresa un entero entre ${C.minRegistros} y ${C.maxRegistros}.`;
    if (ok) rango.value = v;
    return ok;
  }
  numRegistros.addEventListener("input", validarRegistros);
  rango.addEventListener("input", () => { numRegistros.value = rango.value; validarRegistros(); });

  // ------------------------------------------------------------ ejecución
  function alertaConsola(msg, nivel = "error") {
    consola.insertAdjacentHTML("beforeend", `<div class="ev ${nivel}">${esc(msg)}</div>`);
    consola.scrollTop = consola.scrollHeight;
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!validarRegistros()) return;
    if (!txt.value.trim()) { alertaConsola("Carga o escribe un script SQL antes de ejecutar."); return; }
    const fd = new FormData();
    fd.append("script", txt.value);
    fd.append("registros", numRegistros.value);
    if (inputArchivo.files[0]) fd.append("archivo", inputArchivo.files[0]);
    else if (archivoCargado) fd.append("archivo", new File([txt.value], archivoCargado, { type: "text/plain" }));
    btn.disabled = true; btn.textContent = "Ejecutando…";
    consola.innerHTML = ""; siguienteEvento = 0;
    document.querySelectorAll("#fases li").forEach((li) => (li.className = "pendiente"));
    $("#barra-progreso").style.width = "0%";
    try {
      const r = await fetch(C.urlEjecutar, { method: "POST", body: fd, headers: { "X-CSRFToken": csrf() } });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "No se pudo iniciar el flujo");
      trabajoId = d.id;
      $("#estado-texto").textContent = "Ejecutando agentes…";
      sondear();
    } catch (err) {
      alertaConsola(err.message); terminarUI();
    }
  });

  async function sondear() {
    clearTimeout(temporizador);
    try {
      const r = await fetch(C.urlTrabajo.replace("ID", trabajoId) + "?desde=" + siguienteEvento);
      const d = await r.json();
      if (!r.ok) throw new Error(d.error);
      pintarEstado(d);
      if (d.estado === "completado" || d.estado === "error") { mostrarResultados(d); terminarUI(); return; }
    } catch (err) {
      alertaConsola("Error consultando el estado: " + err.message);
    }
    temporizador = setTimeout(sondear, 900);
  }

  function pintarEstado(d) {
    d.eventos.forEach((ev) => {
      const linea = ev.nivel === "fase" ? `${ev.mensaje}` : `<span class="hora">${ev.hora}</span>  ${esc(ev.mensaje)}`;
      consola.insertAdjacentHTML("beforeend", `<div class="ev ${ev.nivel}">${ev.nivel === "fase" ? esc(linea) : linea}</div>`);
    });
    siguienteEvento = d.total_eventos;
    if (d.eventos.length) consola.scrollTop = consola.scrollHeight;
    document.querySelectorAll("#fases li").forEach((li) => {
      const n = Number(li.dataset.fase);
      li.className = d.fases_ok.includes(n) ? "ok" : n === d.fase_actual ? (d.estado === "error" ? "fallo" : "activa") : "pendiente";
    });
    $("#barra-progreso").style.width = d.progreso + "%";
    $("#cronometro").textContent = `${d.duracion}s`;
    $("#estado-texto").textContent = { ejecutando: `Fase ${d.fase_actual} de 6 en curso…`, completado: "Flujo completado", error: "El flujo se detuvo con un error", en_cola: "En cola" }[d.estado] || d.estado;
  }

  function terminarUI() { btn.disabled = false; btn.textContent = "▶ Ejecutar flujo completo"; }

  // ------------------------------------------------------------ resultados
  function mostrarResultados(d) {
    const r = d.resultado || {};
    $("#panel-dialecto").innerHTML = panelDialecto(r, d);
    $("#panel-sql").innerHTML = panelSQL(r, d);
    $("#panel-esquema").innerHTML = panelEsquema(r);
    $("#panel-mongo").innerHTML = panelMongo(r.mongodb);
    $("#panel-cassandra").innerHTML = panelCassandra(r.cassandra);
    $("#panel-neo4j").innerHTML = panelNeo4j(r.neo4j);
    $("#panel-consultas").innerHTML = panelConsultas(r.consultas_script);
    document.querySelector('#pestanas button[data-tab="dialecto"]').click();
  }

  function panelDialecto(r, d) {
    let h = d.error ? `<div class="error-caja">${esc(d.error)}</div>` : "";
    const det = r.deteccion;
    if (!det) return h || "<p class='tenue'>Sin datos.</p>";
    h += `<div class="kpis">
      <div class="kpi"><span>Motor detectado</span><b>${esc(det.nombre_motor)}</b></div>
      <div class="kpi"><span>Puntaje MySQL</span><b>${det.puntos_mysql}</b></div>
      <div class="kpi"><span>Puntaje PostgreSQL</span><b>${det.puntos_postgres}</b></div>
      <div class="kpi"><span>Confianza</span><b>${det.confianza}%</b></div></div>
      <p class="tenue">Los patrones se evalúan sobre el script sin comentarios ni literales de texto. Peso 5 = rasgo exclusivo, 3 = característico, 1 = indicio; +4 si solo un dialecto de sqlglot lo parsea.</p>
      <div class="dos-columnas"><div><h3>Patrones MySQL</h3>${tabla(det.patrones_mysql)}</div><div><h3>Patrones PostgreSQL</h3>${tabla(det.patrones_postgres)}</div></div>`;
    return h;
  }

  function panelSQL(r, d) {
    const c = r.correccion;
    if (!c) return "<p class='tenue'>Sin datos de corrección.</p>";
    let h = `<div class="kpis"><div class="kpi"><span>Estado</span><b>${c.fue_corregido ? "Corregido por IA" : "Válido sin cambios"}</b></div>
      <div class="kpi"><span>Intentos de Gemini</span><b>${c.intentos}</b></div></div>
      <p><a class="boton secundario" href="${C.urlDescarga.replace("ID", d.id)}">⬇ Descargar script corregido (.sql)</a></p>
      <h3>Historial de validación (sqlglot + Docker con ROLLBACK)</h3>${tabla(c.historial, ["intento", "origen", "valido", "error"])}`;
    if (d.diff && d.diff.length) {
      h += `<h3>Diferencias</h3><pre class="diff">${d.diff.map((l) => {
        const cls = l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : "";
        return cls ? `<span class="${cls}">${esc(l)}</span>` : esc(l) + "\n";
      }).join("")}</pre>`;
    }
    h += `<div class="dos-columnas"><div><h3>Original</h3><pre>${esc(r.sql_original)}</pre></div><div><h3>Corregido</h3><pre>${esc(c.sql_corregido)}</pre></div></div>`;
    return h;
  }

  function panelEsquema(r) {
    const e = r.esquema;
    if (!e) return "<p class='tenue'>Sin datos de esquema.</p>";
    const p = r.poblado || {};
    let h = `<div class="kpis"><div class="kpi"><span>Tablas</span><b>${Object.keys(e.tablas).length}</b></div>
      <div class="kpi"><span>Llaves foráneas</span><b>${e.relaciones.length}</b></div>
      <div class="kpi"><span>Rutinas</span><b>${e.rutinas.length}</b></div>
      <div class="kpi"><span>Registros/tabla</span><b>${r.registros_solicitados}</b></div>
      ${p.conteos ? `<div class="kpi"><span>Conteo exacto</span><b>${pill(p.exacto, "Sí", "No")}</b></div><div class="kpi"><span>Integridad FK</span><b>${pill(p.integridad_ok, "0 huérfanos", "Revisar")}</b></div>` : ""}</div>
      <p class="tenue">Leído directamente de <code>information_schema</code> del motor real. Orden de inserción: ${esc(e.orden_topologico.join(" → "))}</p>
      <h3>Tablas y llaves</h3>${tabla(Object.entries(e.tablas).map(([t, i]) => ({
        tabla: t, columnas: i.columnas.map((c) => `${c.nombre} ${c.tipo_completo || c.tipo}${c.nullable ? "" : " NOT NULL"}`).join(", "),
        PK: i.pk.join(", "), UNIQUE: i.unicos.map((u) => u.join("+")).join("; "), CHECK: i.checks.join("; "),
        "tipo": i.es_puente ? "puente N:M" : "entidad", "filas": p.conteos ? p.conteos[t] : "",
      })))}
      <h3>Llaves foráneas verificadas</h3>${tabla(e.relaciones.map((f) => ({ restriccion: f.nombre, desde: `${f.desde_tabla}(${f.desde_columnas.join(", ")})`, hacia: `${f.hacia_tabla}(${f.hacia_columnas.join(", ")})`, on_delete: f.on_delete })))}`;
    if (p.fk_verificadas) h += `<h3>Integridad referencial tras el poblado</h3>${tabla(p.fk_verificadas)}`;
    if (p.correcciones && p.correcciones.length) h += `<h3>Correcciones automáticas del agente poblador</h3>${tabla(p.correcciones)}`;
    if (e.rutinas.length) h += `<h3>Procedimientos / funciones</h3>${tabla(e.rutinas)}`;
    if (r.muestras_sql) h += `<h3>Muestra de datos generados</h3>` + Object.entries(r.muestras_sql).map(([t, f]) => `<h4>${esc(t)}</h4>${tabla(f)}`).join("");
    return h;
  }

  function panelMongo(m) {
    if (!m) return "<p class='tenue'>La fase de MongoDB no se ejecutó.</p>";
    return `<div class="kpis"><div class="kpi"><span>Base</span><b>${esc(m.base)}</b></div><div class="kpi"><span>Colecciones</span><b>${Object.keys(m.colecciones).length}</b></div>
      <div class="kpi"><span>Plan</span><b>${esc(m.origen_plan)}</b></div><div class="kpi"><span>Verificación</span><b>${pill(m.verificacion_ok)}</b></div></div>
      <h3>Justificación del agente documental</h3><div class="justificacion">${esc(m.justificacion || m.resumen)}</div>
      ${tabla(m.decisiones, ["relacion", "fk", "estrategia", "motivo"])}
      <h3>Verificación: filas SQL vs documentos/subdocumentos en MongoDB</h3>${tabla(m.verificacion)}
      <p class="tenue">Índices creados sobre campos de referencia: ${esc(m.indices.join(", ") || "ninguno")}</p>
      <h3>Consultas de comprobación (mongosh)</h3>${m.consultas.map((q) => `<p><b>${esc(q.descripcion)}</b></p><pre>${esc(q.comando)}</pre><pre>${esc(JSON.stringify(q.resultado, null, 2))}</pre>`).join("")}
      <h3>Documento de ejemplo por colección</h3>${Object.entries(m.muestras).map(([c, d]) => `<p><b>${esc(c)}</b></p><pre>${esc(JSON.stringify(d, null, 2))}</pre>`).join("")}`;
  }

  function panelCassandra(c) {
    if (!c) return "<p class='tenue'>La fase de Cassandra no se ejecutó.</p>";
    return `<div class="kpis"><div class="kpi"><span>Keyspace</span><b>${esc(c.keyspace)}</b></div><div class="kpi"><span>Tablas CQL</span><b>${c.tablas.length}</b></div>
      <div class="kpi"><span>Plan</span><b>${esc(c.origen_plan)}</b></div><div class="kpi"><span>Verificación</span><b>${pill(c.verificacion_ok)}</b></div></div>
      <h3>Justificación del agente columnar</h3><div class="justificacion">${esc(c.justificacion || "Modelo query-driven: una tabla por consulta. Sin JOIN ni FK: la clave de partición es el dato por el que se consulta (id de la entidad o id del padre) y las columnas de agrupamiento garantizan unicidad y orden dentro de la partición; los atributos del padre se copian (desnormalización).")}</div>
      ${tabla(c.tablas.map((t) => ({ tabla: t.nombre, origen: t.origen, consulta: t.consulta, "clave de partición": t.partition_key.join(", "), "agrupamiento (clustering)": t.clustering_key.map((k) => k + (t.orden[k] ? " " + t.orden[k] : "")).join(", ") || "—" })))}
      <h3>DDL CQL generado</h3><pre>${esc(c.tablas.map((t) => t.cql).join("\n\n"))}</pre>
      <h3>Verificación (SELECT COUNT(*) en cqlsh)</h3>${tabla(c.verificacion)}
      <h3>Consultas por clave de partición (sin ALLOW FILTERING)</h3>${c.ejemplos.map((q) => `<p><b>${esc(q.consulta)}</b></p><pre>${esc(q.cql)}\n\n${esc(q.salida || q.error)}</pre>`).join("")}`;
  }

  function panelNeo4j(n) {
    if (!n) return "<p class='tenue'>La fase de Neo4j no se ejecutó.</p>";
    const totalNodos = Object.values(n.nodos).reduce((a, b) => a + b, 0), totalRel = Object.values(n.relaciones).reduce((a, b) => a + b, 0);
    return `<div class="kpis"><div class="kpi"><span>Nodos</span><b>${totalNodos}</b></div><div class="kpi"><span>Relaciones</span><b>${totalRel}</b></div>
      <div class="kpi"><span>Plan</span><b>${esc(n.origen_plan)}</b></div><div class="kpi"><span>Verificación</span><b>${pill(n.verificacion_ok)}</b></div></div>
      <p><a class="boton secundario" href="${esc(n.navegador)}" target="_blank" rel="noopener">Abrir Neo4j Browser ↗</a></p>
      <h3>Justificación del agente de grafos</h3><div class="justificacion">${esc(n.justificacion || "Cada tabla-entidad es una etiqueta de nodo; cada FK es una relación dirigida hijo→padre con propiedades; las tablas puente N:M se convierten en relaciones directas cuyas columnas propias quedan como propiedades de la relación.")}</div>
      ${tabla(n.decisiones)}
      <h3>Verificación de conteos</h3>${tabla(n.verificacion)}
      <h3>Muestra de relaciones</h3>${tabla(n.muestra)}
      <h3>Consultas sugeridas para Neo4j Browser</h3><pre>${esc(n.consultas_sugeridas.join("\n"))}</pre>`;
  }

  function panelConsultas(qs) {
    if (!qs || !qs.length) return "<p class='tenue'>El script no traía consultas SELECT/CALL.</p>";
    return `<p class="tenue">Consultas del script ejecutadas sobre los datos sintéticos (dentro de una transacción con ROLLBACK).</p>` +
      qs.map((q) => `<pre>${esc(q.consulta)}</pre>${q.error ? `<div class="error-caja">${esc(q.error)}</div>` : tabla(q.filas, q.columnas)}`).join("");
  }

  // ------------------------------------------------------- estado motores
  async function cargarMotores() {
    try {
      const r = await fetch(C.urlMotores);
      const d = await r.json();
      $("#motores").innerHTML = Object.entries(d).map(([k, v]) => `<span class="pill ${v ? "verde" : "rojo"}" title="${v ? "Responde" : "No responde"}">${esc(k)} ${v ? "●" : "○"}</span>`).join("");
    } catch (_) {
      $("#motores").innerHTML = `<span class="pill rojo">No se pudo comprobar los motores</span>`;
    }
  }
  cargarMotores();
  actualizarInfoScript();
})();
