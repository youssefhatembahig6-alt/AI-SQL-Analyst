-- Read-only database user — Constitution Principle I, layer 1.
--
-- Run as a MySQL admin (root).
--   PowerShell:  Get-Content scripts/01_create_readonly_user.sql | mysql -u root -p
--   bash/CMD:    mysql -u root -p < scripts/01_create_readonly_user.sql
-- PowerShell has no '<' input redirection — it errors with "reserved for future use".
--
-- >>> EDIT ONE THING: replace MyStrongPass123! on the CREATE USER line below
-- >>> with your own password, then put the SAME value in .env as MYSQL_PASSWORD.

CREATE DATABASE IF NOT EXISTS analytics_demo
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'analyst_ro'@'%' IDENTIFIED BY '123456789';

-- SELECT only. Nothing else, ever.
GRANT SELECT ON analytics_demo.* TO 'analyst_ro'@'%';

-- Deliberately NOT granted, and why:
--   FILE      -> permits SELECT ... INTO OUTFILE, a write dressed as a read.
--   PROCESS   -> would expose other users' queries via SHOW PROCESSLIST.
--   INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/GRANT -> the whole point.

FLUSH PRIVILEGES;

-- Should print exactly one GRANT SELECT line and nothing else.
SHOW GRANTS FOR 'analyst_ro'@'%';
