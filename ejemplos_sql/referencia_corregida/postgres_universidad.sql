-- =====================================================================
-- Script PostgreSQL de prueba: universidad (5 tablas relacionadas)
-- =====================================================================

CREATE TABLE departamentos (
    id          SERIAL PRIMARY KEY,
    nombre      VARCHAR(80) NOT NULL UNIQUE,
    edificio    VARCHAR(40),
    presupuesto NUMERIC(14,2) CHECK (presupuesto >= 0)
);

CREATE TABLE profesores (
    id              SERIAL PRIMARY KEY,
    departamento_id INTEGER NOT NULL REFERENCES departamentos(id),
    nombre          VARCHAR(80) NOT NULL,
    apellido        VARCHAR(80) NOT NULL,
    email           VARCHAR(120) NOT NULL UNIQUE,
    salario         NUMERIC(12,2) NOT NULL CHECK (salario > 0),
    fecha_ingreso   DATE NOT NULL DEFAULT CURRENT_DATE
);

CREATE TABLE cursos (
    id           SERIAL PRIMARY KEY,
    profesor_id  INTEGER NOT NULL REFERENCES profesores(id),
    codigo       VARCHAR(12) NOT NULL UNIQUE,
    nombre       VARCHAR(100) NOT NULL,
    creditos     SMALLINT NOT NULL CHECK (creditos BETWEEN 1 AND 6),
    modalidad    VARCHAR(15) NOT NULL CHECK (modalidad IN ('PRESENCIAL', 'VIRTUAL', 'HIBRIDA'))
);

CREATE TABLE estudiantes (
    id               SERIAL PRIMARY KEY,
    documento        VARCHAR(15) NOT NULL UNIQUE,
    nombre           VARCHAR(80) NOT NULL,
    apellido         VARCHAR(80) NOT NULL,
    email            VARCHAR(120) NOT NULL UNIQUE,
    fecha_nacimiento DATE,
    creado_en        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Tabla puente N:M entre estudiantes y cursos
CREATE TABLE matriculas (
    estudiante_id INTEGER NOT NULL REFERENCES estudiantes(id) ON DELETE CASCADE,
    curso_id      INTEGER NOT NULL REFERENCES cursos(id),
    periodo       VARCHAR(7) NOT NULL DEFAULT '2026-2',
    nota_final    NUMERIC(3,1) CHECK (nota_final BETWEEN 0 AND 5),
    PRIMARY KEY (estudiante_id, curso_id)
);

-- Función PL/pgSQL (se valida en el motor real)
CREATE OR REPLACE FUNCTION promedio_estudiante(p_estudiante INTEGER)
RETURNS NUMERIC
LANGUAGE plpgsql
AS $$
BEGIN
    RETURN (SELECT COALESCE(AVG(nota_final), 0)::NUMERIC(3,2)
            FROM matriculas WHERE estudiante_id = p_estudiante);
END;
$$;

-- Consulta de negocio: se ejecuta tras el poblado
SELECT e.nombre, e.apellido, promedio_estudiante(e.id) AS promedio,
       '2026-01-01'::date AS corte
FROM estudiantes e
WHERE e.email ILIKE '%@%'
ORDER BY promedio DESC
LIMIT 5;
