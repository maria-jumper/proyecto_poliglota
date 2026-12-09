import json
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from motor_agentes import ejecutar_pipeline_completo

EJEMPLO_DEMO = """-- Script PostgreSQL de demostración con error deliberado y procedimiento almacenado
CREATE TABLE clientes (
    id SERIAL PRIMARY KEY,
    nombre VARCHAR(100) NOT NULL,
    ciudad VARCHAR(80)
);

CREATE TABLE pedidos (
    id SERIAL PRIMARY KEY,
    cliente_id INT REFERENCES clientes(id),
    total NUMERIC(10,2) NOT NULL,
    estado VARCHAR(30) DEFAULT 'PENDIENTE'
    -- Error intencional: falta coma o sintaxis incorrecta abajo
);

CREATE OR REPLACE PROCEDURE aprobar_pedido(p_id INT)
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE pedidos SET estado = 'APROBADO' WHERE id = p_id;
END;
$$;

CALL aprobar_pedido(1);

SELECT c.nombre, c.ciudad, p.total, p.estado
FROM clientes c
JOIN pedidos p ON c.id = p.cliente_id;
"""


class AplicacionPoliglota(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Orquestador Políglota con Agentes IA (SQL + MongoDB + Cassandra + Neo4j)")
        self.geometry("1150x780")
        self.minsize(950, 650)

        self._construir_interfaz()

    def _construir_interfaz(self):
        # --- BARRA SUPERIOR DE CONTROLES ---
        barra = ttk.Frame(self, padding=10)
        barra.pack(fill=tk.X)

        ttk.Button(barra, text="Cargar archivo .sql", command=self.cargar_archivo).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(barra, text="Cargar Demo (con Procedimiento)", command=self.cargar_demo).pack(side=tk.LEFT, padx=(0, 15))

        ttk.Label(barra, text="Registros por tabla:").pack(side=tk.LEFT)
        self.var_registros = tk.IntVar(value=5)
        ttk.Spinbox(barra, from_=1, to=50, width=5, textvariable=self.var_registros).pack(side=tk.LEFT, padx=(5, 15))

        self.btn_ejecutar = ttk.Button(barra, text="Ejecutar Pipeline Políglota", command=self.iniciar_pipeline)
        self.btn_ejecutar.pack(side=tk.LEFT, padx=(0, 10))

        self.progreso = ttk.Progressbar(barra, mode="indeterminate", length=180)
        self.progreso.pack(side=tk.RIGHT)

        self.lbl_estado = ttk.Label(barra, text="Listo para recibir script SQL")
        self.lbl_estado.pack(side=tk.RIGHT, padx=10)

        # --- PANEL DIVIDIDO VERTICAL (ARRIBA: EDITOR SQL | ABAJO: PESTAÑAS DE RESULTADOS) ---
        panel = ttk.PanedWindow(self, orient=tk.VERTICAL)
        panel.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        # 1. Editor de entrada por teclado
        marco_entrada = ttk.LabelFrame(panel, text="Entrada de Script SQL (escribe, pega o carga un archivo .sql)", padding=5)
        self.txt_entrada = scrolledtext.ScrolledText(marco_entrada, height=12, font=("Consolas", 10))
        self.txt_entrada.pack(fill=tk.BOTH, expand=True)
        panel.add(marco_entrada, weight=1)

        # 2. Pestañas de salida
        self.notebook = ttk.Notebook(panel)
        self.txt_consola = self._crear_pestana("1. Consola y Auditoría")
        self.txt_sql = self._crear_pestana("2. SQL Corregido y Resultados")
        self.txt_mongo = self._crear_pestana("3. MongoDB")
        self.txt_cassandra = self._crear_pestana("4. Apache Cassandra")
        self.txt_neo4j = self._crear_pestana("5. Neo4j")
        panel.add(self.notebook, weight=2)

    def _crear_pestana(self, titulo: str) -> scrolledtext.ScrolledText:
        frame = ttk.Frame(self.notebook, padding=5)
        txt = scrolledtext.ScrolledText(frame, font=("Consolas", 10), state=tk.DISABLED)
        txt.pack(fill=tk.BOTH, expand=True)
        self.notebook.add(frame, text=titulo)
        return txt

    def _escribir_texto(self, widget: scrolledtext.ScrolledText, contenido: str, limpiar: bool = True):
        widget.config(state=tk.NORMAL)
        if limpiar:
            widget.delete("1.0", tk.END)
        widget.insert(tk.END, contenido)
        widget.see(tk.END)
        widget.config(state=tk.DISABLED)

    def log_seguro(self, mensaje: str):
        self.after(0, lambda: self._escribir_texto(self.txt_consola, mensaje + "\n", limpiar=False))

    def cargar_archivo(self):
        ruta = filedialog.askopenfilename(
            title="Seleccionar script SQL",
            filetypes=[("Archivos SQL", "*.sql"), ("Todos los archivos", "*.*")],
        )
        if ruta:
            contenido = Path(ruta).read_text(encoding="utf-8")
            self.txt_entrada.delete("1.0", tk.END)
            self.txt_entrada.insert(tk.END, contenido)
            self.lbl_estado.config(text=f"Cargado: {Path(ruta).name}")

    def cargar_demo(self):
        self.txt_entrada.delete("1.0", tk.END)
        self.txt_entrada.insert(tk.END, EJEMPLO_DEMO)
        self.lbl_estado.config(text="Demo cargada (PostgreSQL + Procedimiento)")

    def iniciar_pipeline(self):
        sql = self.txt_entrada.get("1.0", tk.END).strip()
        if not sql:
            messagebox.showwarning("Script vacío", "Escribe, pega o carga un script SQL antes de ejecutar.")
            return

        registros = self.var_registros.get()
        self.btn_ejecutar.config(state=tk.DISABLED)
        self.progreso.start(10)
        self.lbl_estado.config(text="Ejecutando agentes...")

        for w in (self.txt_consola, self.txt_sql, self.txt_mongo, self.txt_cassandra, self.txt_neo4j):
            self._escribir_texto(w, "", limpiar=True)

        self.notebook.select(0)
        hilo = threading.Thread(target=self._trabajar_en_segundo_plano, args=(sql, registros), daemon=True)
        hilo.start()

    def _trabajar_en_segundo_plano(self, sql: str, registros: int):
        try:
            resultado = ejecutar_pipeline_completo(sql, registros, self.log_seguro)
            self.after(0, lambda: self._mostrar_resultados(resultado))
        except Exception as e:
            self.log_seguro(f"\n[ERROR CRÍTICO] {e}")
            self.after(0, lambda: messagebox.showerror("Error en el Pipeline", str(e)))
        finally:
            self.after(0, self._finalizar_ui)

    def _finalizar_ui(self):
        self.progreso.stop()
        self.btn_ejecutar.config(state=tk.NORMAL)
        self.lbl_estado.config(text="Proceso finalizado")

    def _mostrar_resultados(self, res: dict):
        # --- Pestaña 1: Resumen de auditoría al final de la consola ---
        det = res["detalles_dialecto"]
        auditoria = (
            "\n--- RESUMEN DE AUDITORÍA ---\n"
            f"Dialecto elegido : {det['dialecto'].upper()}\n"
            f"Hallazgos MySQL  : {', '.join(det['hallazgos_mysql']) or 'Ninguno'}\n"
            f"Hallazgos PG     : {', '.join(det['hallazgos_postgres']) or 'Ninguno'}\n"
            f"Tablas           : {list(res['esquema']['tablas'].keys())}\n"
            f"Relaciones FK    : {json.dumps(res['esquema']['relaciones'], ensure_ascii=False)}\n"
            f"Procedimientos   : {json.dumps(res['esquema']['procedimientos'], ensure_ascii=False)}\n"
        )
        self._escribir_texto(self.txt_consola, auditoria, limpiar=False)

        # --- Pestaña 2: SQL Corregido y Resultados ---
        bloque_sql = "=== SCRIPT SQL CORREGIDO ===\n\n" + res["sql_corregido"] + "\n\n=== RESULTADOS EN MOTOR SQL ===\n"
        for item in res["resultados_sql"]:
            bloque_sql += f"\n>> CONSULTA: {item['consulta']}\n"
            if "error" in item:
                bloque_sql += f"   ERROR: {item['error']}\n"
            else:
                bloque_sql += json.dumps(item["filas"], indent=2, ensure_ascii=False) + "\n"
        self._escribir_texto(self.txt_sql, bloque_sql)

        # --- Pestaña 3: MongoDB ---
        m = res["mongodb"]
        bloque_mongo = (
            f"=== ESTRATEGIA MONGODB ===\n{m['justificacion']}\n\n"
            f"Colecciones creadas: {json.dumps(m['colecciones'], ensure_ascii=False)}\n\n"
            "=== CONSULTAS EQUIVALENTES Y RESULTADOS ===\n"
        )
        for q in m["consultas"]:
            bloque_mongo += f"\n>> SQL ORIGINAL  : {q['sql_original']}\n"
            bloque_mongo += f">> MONGO PIPELINE: {q['consulta_mongo']}\n"
            if "error" in q:
                bloque_mongo += f"   ERROR: {q['error']}\n"
            else:
                bloque_mongo += json.dumps(q["resultados"], indent=2, ensure_ascii=False) + "\n"
        self._escribir_texto(self.txt_mongo, bloque_mongo)

        # --- Pestaña 4: Apache Cassandra ---
        c = res["cassandra"]
        bloque_cass = (
            f"=== ESTRATEGIA APACHE CASSANDRA ===\n{c['justificacion']}\n\n"
            "Tablas CQL creadas:\n" + "\n".join(c["tablas"]) + "\n\n"
            "=== CONSULTAS EQUIVALENTES CQL Y RESULTADOS ===\n"
        )
        for q in c["consultas"]:
            bloque_cass += f"\n>> SQL ORIGINAL: {q['sql_original']}\n"
            bloque_cass += f">> CONSULTA CQL: {q['cql']}\n"
            if "error" in q:
                bloque_cass += f"   ERROR: {q['error']}\n"
            else:
                bloque_cass += q.get("salida_cqlsh", "") + "\n"
        self._escribir_texto(self.txt_cassandra, bloque_cass)

        # --- Pestaña 5: Neo4j ---
        n = res["neo4j"]
        bloque_neo = (
            f"=== ESTRATEGIA NEO4J ===\n{n['justificacion']}\n\n"
            f"Grafo cargado: {n['nodos']} nodos y {n['relaciones']} relaciones (ver en http://localhost:7474)\n\n"
            "=== CONSULTAS EQUIVALENTES CYPHER Y RESULTADOS ===\n"
        )
        for q in n["consultas"]:
            bloque_neo += f"\n>> SQL ORIGINAL   : {q['sql_original']}\n"
            bloque_neo += f">> CONSULTA CYPHER: {q['cypher']}\n"
            if "error" in q:
                bloque_neo += f"   ERROR: {q['error']}\n"
            else:
                bloque_neo += json.dumps(q["resultados"], indent=2, ensure_ascii=False) + "\n"
        self._escribir_texto(self.txt_neo4j, bloque_neo)

        self.notebook.select(1)  # Cambia automáticamente a la pestaña de resultados SQL


if __name__ == "__main__":
    app = AplicacionPoliglota()
    app.mainloop()