-- Sample analytics dataset.
--
-- Run as a MySQL ADMIN (not analyst_ro — that user cannot create tables, which
-- is the point):
--
--   PowerShell:  Get-Content scripts/02_sample_data.sql | mysql -u root -p
--   bash/CMD:    mysql -u root -p < scripts/02_sample_data.sql
--
-- Deliberately includes columns that break a naively-written SQL validator:
-- `updated_at` contains the substring UPDATE, `deleted_flag` contains DELETE,
-- and order status can be the literal 'DELETED'. Quickstart V8 asks questions
-- over these on purpose.

USE analytics_demo;

DROP TABLE IF EXISTS order_items;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS customers;

CREATE TABLE customers (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  name          VARCHAR(100) NOT NULL,
  country       VARCHAR(50)  NOT NULL,
  signup_date   DATE         NOT NULL,
  deleted_flag  TINYINT(1)   NOT NULL DEFAULT 0
);

CREATE TABLE products (
  id           INT PRIMARY KEY AUTO_INCREMENT,
  product_name VARCHAR(100)   NOT NULL,
  category     VARCHAR(50)    NOT NULL,
  price        DECIMAL(10, 2) NOT NULL,
  updated_at   DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE orders (
  id          INT PRIMARY KEY AUTO_INCREMENT,
  customer_id INT         NOT NULL,
  order_date  DATE        NOT NULL,
  status      VARCHAR(20) NOT NULL,
  FOREIGN KEY (customer_id) REFERENCES customers(id)
);

CREATE TABLE order_items (
  id         INT PRIMARY KEY AUTO_INCREMENT,
  order_id   INT            NOT NULL,
  product_id INT            NOT NULL,
  quantity   INT            NOT NULL,
  unit_price DECIMAL(10, 2) NOT NULL,
  FOREIGN KEY (order_id)   REFERENCES orders(id),
  FOREIGN KEY (product_id) REFERENCES products(id)
);

INSERT INTO customers (name, country, signup_date, deleted_flag) VALUES
  ('Amina Farouk',   'Egypt',   '2025-01-14', 0),
  ('Youssef Bahig',  'Egypt',   '2025-02-03', 0),
  ('Lena Fischer',   'Germany', '2025-02-20', 0),
  ('Marco Rossi',    'Italy',   '2025-03-11', 0),
  ('Priya Nair',     'India',   '2025-04-02', 0),
  ('Tom Becker',     'Germany', '2025-05-19', 1),
  ('Sara Haddad',    'Lebanon', '2025-06-07', 0),
  ('Chen Wei',       'China',   '2025-06-28', 0);

INSERT INTO products (product_name, category, price) VALUES
  ('Aurora Desk Lamp',    'Lighting',   49.99),
  ('Nimbus Office Chair', 'Furniture', 289.00),
  ('Vertex Standing Desk','Furniture', 549.50),
  ('Pulse Mechanical Keyboard','Peripherals', 129.95),
  ('Echo Studio Monitor', 'Audio',     219.00),
  ('Lumen Monitor Arm',   'Peripherals',  89.90),
  ('Cascade Water Bottle','Accessories',  24.50),
  ('Drift Laptop Sleeve', 'Accessories',  39.00);

INSERT INTO orders (customer_id, order_date, status) VALUES
  (1, '2025-07-02', 'COMPLETED'), (2, '2025-07-05', 'COMPLETED'),
  (3, '2025-07-09', 'COMPLETED'), (1, '2025-07-15', 'PENDING'),
  (4, '2025-08-01', 'COMPLETED'), (5, '2025-08-08', 'COMPLETED'),
  (2, '2025-08-19', 'CANCELLED'), (7, '2025-09-03', 'COMPLETED'),
  (8, '2025-09-14', 'COMPLETED'), (3, '2025-09-27', 'DELETED'),
  (5, '2025-10-06', 'COMPLETED'), (1, '2025-10-21', 'COMPLETED'),
  (4, '2025-11-02', 'PENDING'),   (7, '2025-11-18', 'COMPLETED'),
  (8, '2025-12-01', 'COMPLETED'), (2, '2025-12-13', 'COMPLETED');

INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES
  (1, 1, 3,  49.99), (1, 4, 1, 129.95), (2, 2, 1, 289.00),
  (3, 1, 5,  49.99), (3, 7, 4,  24.50), (4, 3, 1, 549.50),
  (5, 4, 2, 129.95), (5, 6, 2,  89.90), (6, 1, 4,  49.99),
  (6, 8, 3,  39.00), (7, 5, 1, 219.00), (8, 1, 6,  49.99),
  (8, 7, 5,  24.50), (9, 2, 2, 289.00), (9, 4, 1, 129.95),
  (10, 3, 1, 549.50), (11, 1, 2,  49.99), (11, 6, 3,  89.90),
  (12, 7, 8,  24.50), (12, 8, 2,  39.00), (13, 5, 2, 219.00),
  (14, 1, 3,  49.99), (14, 4, 2, 129.95), (15, 2, 1, 289.00),
  (15, 7, 6,  24.50), (16, 6, 4,  89.90), (16, 8, 1,  39.00);

SELECT 'customers'   AS table_name, COUNT(*) AS rows_loaded FROM customers
UNION ALL SELECT 'products',    COUNT(*) FROM products
UNION ALL SELECT 'orders',      COUNT(*) FROM orders
UNION ALL SELECT 'order_items', COUNT(*) FROM order_items;
