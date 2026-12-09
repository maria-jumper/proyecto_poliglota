-- =====================================================================
-- Script MySQL de prueba: tienda en línea (5 tablas relacionadas)
-- Contiene ERRORES INTENCIONALES para demostrar la autocorrección:
--   [E1] tipo mal escrito (VARCHR)
--   [E2] falta una coma entre columnas
--   [E3] FK hacia una columna inexistente (clientes.id_cliente)
--   [E4] coma sobrante antes del paréntesis de cierre
--   [E5] FK hacia una tabla mal escrita (producto en vez de productos)
-- =====================================================================

CREATE TABLE `clientes` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `nombre` VARCHR(80) NOT NULL,                          -- [E1]
  `apellido` VARCHAR(80) NOT NULL,
  `email` VARCHAR(120) NOT NULL UNIQUE,
  `telefono` VARCHAR(20),
  `ciudad` VARCHAR(60) DEFAULT 'Medellín',
  `fecha_registro` DATETIME DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `categorias` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `nombre` VARCHAR(60) NOT NULL UNIQUE
  `descripcion` TEXT,                                    -- [E2]
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `productos` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `categoria_id` INT UNSIGNED NOT NULL,
  `nombre` VARCHAR(100) NOT NULL,
  `precio` DECIMAL(12,2) NOT NULL CHECK (`precio` > 0),
  `stock` INT NOT NULL DEFAULT 0 CHECK (`stock` >= 0),
  `activo` TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (`id`),
  CONSTRAINT `fk_producto_categoria` FOREIGN KEY (`categoria_id`) REFERENCES `categorias` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `pedidos` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `cliente_id` INT UNSIGNED NOT NULL,
  `fecha` DATETIME NOT NULL,
  `estado` ENUM('PENDIENTE','PAGADO','ENVIADO','ENTREGADO') NOT NULL DEFAULT 'PENDIENTE',
  `total` DECIMAL(12,2) NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  CONSTRAINT `fk_pedido_cliente` FOREIGN KEY (`cliente_id`) REFERENCES `clientes` (`id_cliente`),  -- [E3]
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;                 -- [E4]

-- Tabla puente N:M entre pedidos y productos
CREATE TABLE `detalle_pedido` (
  `pedido_id` INT UNSIGNED NOT NULL,
  `producto_id` INT UNSIGNED NOT NULL,
  `cantidad` INT NOT NULL CHECK (`cantidad` BETWEEN 1 AND 20),
  `precio_unitario` DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (`pedido_id`, `producto_id`),
  CONSTRAINT `fk_detalle_pedido` FOREIGN KEY (`pedido_id`) REFERENCES `pedidos` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_detalle_producto` FOREIGN KEY (`producto_id`) REFERENCES `producto` (`id`)          -- [E5]
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Procedimiento almacenado (se valida en el motor real)
DELIMITER //
CREATE PROCEDURE recalcular_total(IN p_pedido INT UNSIGNED)
BEGIN
  UPDATE pedidos p
     SET p.total = (SELECT IFNULL(SUM(d.cantidad * d.precio_unitario), 0)
                      FROM detalle_pedido d WHERE d.pedido_id = p_pedido)
   WHERE p.id = p_pedido;
END //
DELIMITER ;

-- Consulta de negocio: se ejecuta tras el poblado
SELECT c.nombre, c.apellido, COUNT(p.id) AS pedidos, IFNULL(SUM(p.total), 0) AS gastado
FROM clientes c LEFT JOIN pedidos p ON p.cliente_id = c.id
GROUP BY c.id, c.nombre, c.apellido
ORDER BY gastado DESC
LIMIT 0, 5;
