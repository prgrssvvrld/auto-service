-- АИС «АвтоМастер» — начальные данные (идемпотентно).
-- Демо-пароли: Admin123, Master123, Client123, Director123 (хеши совпадают с app/db.py).

INSERT INTO roles (name, permissions) VALUES
    ('Администратор', '["orders.view_all", "orders.assign", "orders.close", "orders.cancel", "clients.manage", "catalog.manage", "schedule.view_all"]'),
    ('Мастер', '["orders.create", "orders.view_own", "orders.view_queue", "orders.take", "orders.status", "orders.fix", "schedule.view_own", "catalog.view"]'),
    ('Клиент', '["orders.view_own", "notifications.view", "notifications.settings"]'),
    ('Руководитель', '["orders.view_all", "orders.assign", "orders.close", "orders.cancel", "clients.manage", "catalog.manage", "schedule.view_all", "reports.load", "reports.revenue", "users.manage"]')
ON CONFLICT (name) DO NOTHING;

INSERT INTO users (login, password_hash, full_name, email, phone, role_id, is_active, lifecycle)
SELECT v.login, v.password_hash, v.full_name, v.email, v.phone, r.id, TRUE, 'Активен'
FROM (VALUES
    ('admin@automaster.local',
     'pbkdf2_sha256$120000$a11ce000000000000000000000000001$81650bcd5da7eaa58d8cf4baada00c6ba69a319d8fb83749270cdfc6c56ab38d',
     'Ирина Соколова', 'admin@automaster.local', '+79001000001', 'Администратор'),
    ('master@automaster.local',
     'pbkdf2_sha256$120000$a11ce000000000000000000000000002$41f75d36e7b68c0ee2904907cd643a29782558b168012d846cfefeb16ef8444c',
     'Павел Орлов', 'master@automaster.local', '+79001000002', 'Мастер'),
    ('+79001234567',
     'pbkdf2_sha256$120000$a11ce000000000000000000000000003$1df0bbc95a971faec37bef25ad02c78de04cdfad6aa8b4c0872da6848d6c6a7a',
     'Андрей Клиентов', 'client@automaster.local', '+79001234567', 'Клиент'),
    ('director@automaster.local',
     'pbkdf2_sha256$120000$a11ce000000000000000000000000004$3d07009b9b35d5e3c7f4e28058fcf00c012302c76d5b47285ae51fb9068134ac',
     'Мария Лебедева', 'director@automaster.local', '+79001000003', 'Руководитель')
) AS v(login, password_hash, full_name, email, phone, role_name)
JOIN roles r ON r.name = v.role_name
ON CONFLICT (login) DO UPDATE
    SET password_hash = EXCLUDED.password_hash
    WHERE users.password_hash = 'pbkdf2_sha256$120000$a11ce000000000000000000000000001$81650bcd5da7eaa58d8cf4baada00c6ba69a319d8fb83749270cdfc6c56ab38';

INSERT INTO clients (user_id)
SELECT u.id FROM users u
WHERE u.login = '+79001234567'
  AND NOT EXISTS (SELECT 1 FROM clients c WHERE c.user_id = u.id);

INSERT INTO cars (state_number, brand, model, mileage, owner_id, status)
SELECT 'А123ВС77', 'Lada', 'Vesta', 45000, c.id, 'Зарегистрирован'
FROM clients c
JOIN users u ON u.id = c.user_id
WHERE u.login = '+79001234567'
  AND NOT EXISTS (SELECT 1 FROM cars WHERE state_number = 'А123ВС77');

INSERT INTO works (title, norm_time, price)
SELECT v.title, v.norm_time, v.price
FROM (VALUES
    ('Диагностика', 60, 1500.00),
    ('Замена масла', 30, 800.00),
    ('Замена тормозных колодок', 90, 2500.00),
    ('Шиномонтаж', 40, 1200.00),
    ('Развал-схождение', 60, 2000.00)
) AS v(title, norm_time, price)
WHERE NOT EXISTS (SELECT 1 FROM works w WHERE w.title = v.title);

INSERT INTO spare_parts (article, title, price) VALUES
    ('OC-5W40', 'Масло моторное 5W-40', 700.00),
    ('OF-001', 'Фильтр масляный', 350.00),
    ('BR-221', 'Колодки тормозные передние', 1800.00),
    ('FL-110', 'Фильтр воздушный', 450.00)
ON CONFLICT (article) DO NOTHING;
