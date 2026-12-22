-- АИС «АвтоМастер» — схема базы данных PostgreSQL
-- Соответствует ORM-моделям app/models.py (13 сущностей).

CREATE TABLE IF NOT EXISTS roles (
    id SERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL UNIQUE,
    permissions JSON NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    login VARCHAR(120) NOT NULL UNIQUE,
    password_hash VARCHAR(200) NOT NULL,
    full_name VARCHAR(200) NOT NULL DEFAULT '',
    email VARCHAR(200) UNIQUE,
    phone VARCHAR(30) UNIQUE,
    role_id INTEGER NOT NULL REFERENCES roles(id),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    lifecycle VARCHAR(20) NOT NULL DEFAULT 'Активен',
    notify_email BOOLEAN NOT NULL DEFAULT TRUE,
    notify_lk BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT users_lifecycle_chk CHECK (lifecycle IN ('Создан', 'Активен', 'Заблокирован', 'Удалён'))
);

CREATE TABLE IF NOT EXISTS clients (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cars (
    id SERIAL PRIMARY KEY,
    state_number VARCHAR(20) NOT NULL UNIQUE,
    brand VARCHAR(80) NOT NULL,
    model VARCHAR(80) NOT NULL,
    mileage INTEGER NOT NULL DEFAULT 0,
    owner_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    status VARCHAR(30) NOT NULL DEFAULT 'Зарегистрирован',
    CONSTRAINT cars_status_chk CHECK (status IN ('Зарегистрирован', 'На обслуживании', 'Обслужен', 'Снят с учёта'))
);

CREATE TABLE IF NOT EXISTS works (
    id SERIAL PRIMARY KEY,
    title VARCHAR(200) NOT NULL,
    norm_time INTEGER NOT NULL,
    price NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS spare_parts (
    id SERIAL PRIMARY KEY,
    article VARCHAR(60) NOT NULL UNIQUE,
    title VARCHAR(200) NOT NULL,
    price NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id SERIAL PRIMARY KEY,
    created_date TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'Asia/Krasnoyarsk'),
    planned_date DATE,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    status VARCHAR(30) NOT NULL DEFAULT 'Новый',
    cancel_reason TEXT,
    is_paid BOOLEAN NOT NULL DEFAULT FALSE,
    master_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    client_id INTEGER NOT NULL REFERENCES clients(id),
    car_id INTEGER NOT NULL REFERENCES cars(id),
    total_amount NUMERIC(12, 2) NOT NULL DEFAULT 0,
    normal_time INTEGER NOT NULL DEFAULT 0,
    actual_time INTEGER,
    CONSTRAINT orders_status_chk CHECK (status IN (
        'Новый', 'Нераспределён', 'Назначен', 'В работе',
        'Ожидание деталей', 'Выполнено', 'Закрыт', 'Отменён'
    ))
);

CREATE TABLE IF NOT EXISTS order_works (
    id SERIAL PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    work_id INTEGER NOT NULL REFERENCES works(id),
    count INTEGER NOT NULL,
    amount NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS used_parts (
    id SERIAL PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    part_id INTEGER NOT NULL REFERENCES spare_parts(id),
    count INTEGER NOT NULL,
    amount NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS status_history (
    id SERIAL PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    old_status VARCHAR(30),
    new_status VARCHAR(30) NOT NULL,
    changed_at TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'Asia/Krasnoyarsk'),
    changed_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id SERIAL PRIMARY KEY,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    channel VARCHAR(10) NOT NULL,
    message TEXT NOT NULL,
    sent_at TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'Asia/Krasnoyarsk'),
    status VARCHAR(20) NOT NULL,
    CONSTRAINT notifications_channel_chk CHECK (channel IN ('email', 'ЛК')),
    CONSTRAINT notifications_status_chk CHECK (status IN ('в очереди', 'отправлено', 'ошибка'))
);

CREATE TABLE IF NOT EXISTS schedules (
    id SERIAL PRIMARY KEY,
    master_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date DATE NOT NULL,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    CONSTRAINT schedules_order_uq UNIQUE (order_id)
);

CREATE TABLE IF NOT EXISTS reports (
    id SERIAL PRIMARY KEY,
    type VARCHAR(20) NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    data JSON NOT NULL,
    CONSTRAINT reports_type_chk CHECK (type IN ('загрузка', 'выручка'))
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_master ON orders(master_id);
CREATE INDEX IF NOT EXISTS idx_orders_client ON orders(client_id);
CREATE INDEX IF NOT EXISTS idx_orders_car ON orders(car_id);
CREATE INDEX IF NOT EXISTS idx_orders_planned_date ON orders(planned_date);
CREATE INDEX IF NOT EXISTS idx_cars_owner ON cars(owner_id);
CREATE INDEX IF NOT EXISTS idx_notifications_recipient ON notifications(recipient_id);
CREATE INDEX IF NOT EXISTS idx_schedules_master_date ON schedules(master_id, date);
CREATE INDEX IF NOT EXISTS idx_status_history_order ON status_history(order_id);
