from __future__ import annotations

import configparser
import os
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name("config.ini")


class DatabaseUnavailable(Exception):
    "Нет драйвера или не удалось подключиться к серверу БД."


class DatabaseMissing(DatabaseUnavailable):
    "Сервер и пароль в порядке, но самой базы данных ещё нет."


#схема (PostgreSQL)
SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS users (
        id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        login     TEXT NOT NULL UNIQUE,
        full_name TEXT NOT NULL,
        role      TEXT NOT NULL CHECK (role IN ('admin','storekeeper','dispatcher','accountant','manager')),
        salt      TEXT NOT NULL,
        pwd_hash  TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS vehicles (
        id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        plate          TEXT NOT NULL UNIQUE,
        model          TEXT NOT NULL,
        fuel_type      TEXT NOT NULL,
        tank_capacity  NUMERIC(8,2) NOT NULL CHECK (tank_capacity > 0),
        norm_per_100km NUMERIC(8,2) NOT NULL CHECK (norm_per_100km > 0),
        initial_fuel   NUMERIC(8,2) NOT NULL DEFAULT 0 CHECK (initial_fuel >= 0)
    )""",
    """CREATE TABLE IF NOT EXISTS drivers (
        id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        full_name  TEXT NOT NULL,
        license_no TEXT,
        is_active  BOOLEAN NOT NULL DEFAULT TRUE
    )""",
    """CREATE TABLE IF NOT EXISTS suppliers (
        id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    )""",
    """CREATE TABLE IF NOT EXISTS payment_methods (
        id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL DEFAULT 'other' CHECK (kind IN ('cash','card','coupon','other'))
    )""",
    """CREATE TABLE IF NOT EXISTS fuel_cards (
        id                INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        card_no           TEXT NOT NULL UNIQUE
    )""",
    """CREATE TABLE IF NOT EXISTS fuel_types (
        id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        name      TEXT NOT NULL UNIQUE,
        is_active BOOLEAN NOT NULL DEFAULT TRUE
    )""",
    """CREATE TABLE IF NOT EXISTS warehouse_receipts (
        id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        doc_date  DATE NOT NULL,
        doc_no    TEXT,
        supplier  TEXT NOT NULL,
        fuel_type TEXT NOT NULL,
        volume    NUMERIC(10,2) NOT NULL CHECK (volume > 0),
        price     NUMERIC(10,2) NOT NULL DEFAULT 0 CHECK (price >= 0),
        user_id   INTEGER REFERENCES users(id)
    )""",
    """CREATE TABLE IF NOT EXISTS refuels (
        id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        op_time    TIMESTAMP NOT NULL,
        vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
        driver_id  INTEGER NOT NULL REFERENCES drivers(id),
        source     TEXT NOT NULL CHECK (source IN ('warehouse','cash','card','coupon','other')),
        fuel_type  TEXT NOT NULL,
        volume     NUMERIC(10,2) NOT NULL CHECK (volume > 0),
        amount     NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (amount >= 0),
        card_id    INTEGER REFERENCES fuel_cards(id),
        method_id  INTEGER REFERENCES payment_methods(id),
        doc_no     TEXT,
        user_id    INTEGER REFERENCES users(id),
        CHECK (source <> 'card' OR card_id IS NOT NULL),
        UNIQUE (vehicle_id, op_time, source, volume)
    )""",
    """CREATE TABLE IF NOT EXISTS processing_records (
        id                INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        batch             TEXT NOT NULL DEFAULT '',
        op_time           TIMESTAMP NOT NULL,
        place             TEXT,
        card_no           TEXT NOT NULL,
        volume            NUMERIC(10,2) NOT NULL CHECK (volume > 0),
        amount            NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
        status            TEXT NOT NULL DEFAULT 'Не сверено',
        matched_refuel_id INTEGER REFERENCES refuels(id),
        details           TEXT,
        UNIQUE (card_no, op_time, volume, amount)
    )""",
    """CREATE TABLE IF NOT EXISTS drains (
        id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        op_time    TIMESTAMP NOT NULL,
        vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
        volume     NUMERIC(10,2) NOT NULL CHECK (volume > 0),
        authorized BOOLEAN NOT NULL,
        reason     TEXT NOT NULL,
        basis      TEXT,
        user_id    INTEGER REFERENCES users(id)
    )""",
    """CREATE TABLE IF NOT EXISTS inventories (
        id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        inv_date   DATE NOT NULL,
        kind       TEXT NOT NULL CHECK (kind IN ('tank','warehouse')),
        vehicle_id INTEGER REFERENCES vehicles(id),
        fuel_type  TEXT NOT NULL,
        book_qty   NUMERIC(10,2) NOT NULL,
        actual_qty NUMERIC(10,2) NOT NULL CHECK (actual_qty >= 0),
        diff       NUMERIC(10,2) NOT NULL,
        comment    TEXT,
        user_id    INTEGER REFERENCES users(id),
        CHECK ((kind = 'tank' AND vehicle_id IS NOT NULL)
            OR (kind = 'warehouse' AND vehicle_id IS NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS waybills (
        id               INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        number           TEXT NOT NULL UNIQUE,
        wb_date          DATE NOT NULL,
        vehicle_id       INTEGER NOT NULL REFERENCES vehicles(id),
        driver_id        INTEGER NOT NULL REFERENCES drivers(id),
        route            TEXT NOT NULL,
        odo_start        NUMERIC(10,2) NOT NULL CHECK (odo_start >= 0),
        odo_end          NUMERIC(10,2) NOT NULL,
        fuel_start       NUMERIC(8,2) NOT NULL CHECK (fuel_start >= 0),
        fuel_issued      NUMERIC(8,2) NOT NULL CHECK (fuel_issued >= 0),
        fuel_end         NUMERIC(8,2) NOT NULL CHECK (fuel_end >= 0),
        season_coef      NUMERIC(5,2) NOT NULL DEFAULT 1 CHECK (season_coef > 0),
        plan_consumption NUMERIC(10,2) NOT NULL,
        fact_consumption NUMERIC(10,2) NOT NULL CHECK (fact_consumption >= 0),
        user_id          INTEGER REFERENCES users(id),
        CHECK (odo_end >= odo_start)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_processing_card ON processing_records(card_no, op_time)",
]


#строки и курсоры
class Row:
    "Строка результата: доступ по имени столбца и по номеру, итерация по значениям."
    __slots__ = ("_cols", "_vals")

    def __init__(self, cols, vals):
        self._cols, self._vals = cols, vals

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return self._vals[self._cols.index(key)]
            except ValueError:
                raise KeyError(key) from None
        return self._vals[key]

    def __iter__(self):
        return iter(self._vals)

    def __len__(self):
        return len(self._vals)

    def keys(self):
        return list(self._cols)


def _clean(value):
    "NUMERIC приходит как Decimal — в расчётах программы используется float."
    return float(value) if isinstance(value, Decimal) else value


class Cursor:
    def __init__(self, raw_cursor):
        self._cur = raw_cursor

    def _wrap(self, values):
        cols = [getattr(d, "name", None) or d[0] for d in self._cur.description]
        return Row(cols, tuple(_clean(v) for v in values))

    def fetchone(self):
        r = self._cur.fetchone()
        return None if r is None else self._wrap(r)

    def fetchall(self):
        return [self._wrap(r) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


#соединение
class Database:
    "Базовый класс. Подклассы задают способ выполнения запроса, транзакции и блокировки."
    IntegrityError = Exception   # нарушение ограничений целостности
    Error = Exception            # любая ошибка БД

    def __init__(self, raw):
        self.raw = raw

    def _exec(self, cur, sql, params):
        raise NotImplementedError

    def execute(self, sql, params=()):
        cur = self.raw.cursor()
        self._exec(cur, sql, tuple(params))
        return Cursor(cur)

    def transaction(self):
        raise NotImplementedError

    def lock(self, key):
        raise NotImplementedError

    def close(self):
        self.raw.close()


class PgDatabase(Database):
    def __init__(self, raw):
        import psycopg
        super().__init__(raw)
        self.IntegrityError = psycopg.IntegrityError
        self.Error = psycopg.Error

    def _exec(self, cur, sql, params):
        cur.execute(sql, params or None)

    @contextmanager
    def transaction(self):
        # соединение работает в режиме autocommit, поэтому блок — это настоящая транзакция
        with self.raw.transaction():
            yield

    def lock(self, key):
        "Блокировка до конца транзакции: два пользователя не спишут один и тот же остаток."
        self.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,)).fetchall()


#настройки и подключение
def load_settings():
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")
    sec = cfg["database"] if cfg.has_section("database") else {}
    env = os.environ.get
    return {
        "host": env("AVTOGSM_DB_HOST", sec.get("host", "127.0.0.1")),
        "port": int(env("AVTOGSM_DB_PORT", sec.get("port", "5432"))),
        "dbname": env("AVTOGSM_DB_NAME", sec.get("dbname", "avtogsm")),
        "user": env("AVTOGSM_DB_USER", sec.get("user", "postgres")),
        "password": env("AVTOGSM_DB_PASSWORD", sec.get("password", "")) or None,
    }


def _import_psycopg():
    try:
        import psycopg
        return psycopg
    except ImportError:
        raise DatabaseUnavailable(
            "Не установлен драйвер PostgreSQL (psycopg). Выполните: pip install -r requirements.txt") from None


def _details(error):
    "Текст ошибки сервера"
    text = str(error)
    if "\ufffd" in text:
        return ("(сообщение сервера на русском языке не удалось раскодировать; "
                "обычно это «база данных не существует» или «неверный пароль»)")
    return text


def _database_missing(psycopg, s):
    "True, если сервер доступен и пароль верен, но базы нет. Проверка не зависит от языка сообщений сервера."
    try:
        with psycopg.connect(host=s["host"], port=s["port"], dbname="postgres", user=s["user"],
                             password=s["password"], autocommit=True, connect_timeout=5) as c:
            return c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (s["dbname"],)).fetchone() is None
    except psycopg.Error:
        return False


def _explain(error, s):
    "Подсказка пользователю по тексту ошибки подключения."
    text = str(error)
    low = text.lower()
    if "no password supplied" in low or "password authentication failed" in low:
        hint = ("Сервер PostgreSQL работает, но требует пароль"
                + (" (указанный пароль не подошёл)." if "failed" in low else ", а он не указан.")
                + "\nУкажите пароль пользователя «" + str(s["user"]) + "» (его задают при установке PostgreSQL):\n"
                "  • в файле config.ini: password = ваш_пароль\n"
                "  • или в переменной окружения AVTOGSM_DB_PASSWORD")
    elif "does not exist" in low and "database" in low:
        hint = "Сервер работает, но базы «" + str(s["dbname"]) + "» нет. Выполните: python main.py --create-db"
    elif "role" in low and "does not exist" in low:
        hint = "На сервере нет пользователя «" + str(s["user"]) + "». Проверьте параметр user в config.ini."
    else:
        hint = ("Проверьте, что сервер PostgreSQL запущен, а host, port и user в config.ini верны.\n"
                "Если базы ещё нет, выполните: python main.py --create-db")
    return hint


def connect(settings=None):
    psycopg = _import_psycopg()
    s = settings or load_settings()
    try:
        raw = psycopg.connect(host=s["host"], port=s["port"], dbname=s["dbname"], user=s["user"],
                              password=s["password"], autocommit=True, connect_timeout=5)
    except psycopg.Error as e:
        if _database_missing(psycopg, s):
            raise DatabaseMissing(f"База данных «{s['dbname']}» ещё не создана.") from e
        raise DatabaseUnavailable(
            f"Не удалось подключиться к PostgreSQL ({s['host']}:{s['port']}, база «{s['dbname']}», "
            f"пользователь «{s['user']}»).\n\n{_explain(e, s)}\n\nТехнические подробности:\n{_details(e)}") from e
    return PgDatabase(raw)


def create_database(settings=None):
    "Создаёт пустую БД, если её ещё нет. Возвращает True, если база была создана."
    psycopg = _import_psycopg()
    from psycopg import sql
    s = settings or load_settings()
    try:
        with psycopg.connect(host=s["host"], port=s["port"], dbname="postgres", user=s["user"],
                             password=s["password"], autocommit=True, connect_timeout=5) as c:
            exists = c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (s["dbname"],)).fetchone()
            if exists:
                return False
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(s["dbname"])))
            return True
    except psycopg.Error as e:
        raise DatabaseUnavailable(
            f"Не удалось создать базу данных «{s['dbname']}».\n\n{_explain(e, s)}\n\nТехнические подробности:\n{_details(e)}") from e


# Доработка уже созданных баз
MIGRATIONS = [
    "ALTER TABLE refuels ADD COLUMN IF NOT EXISTS method_id INTEGER REFERENCES payment_methods(id)",
    "ALTER TABLE drivers ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE fuel_cards DROP COLUMN IF EXISTS processing_center",
    "ALTER TABLE payment_methods DROP CONSTRAINT IF EXISTS payment_methods_kind_check",
    "ALTER TABLE payment_methods ADD CONSTRAINT payment_methods_kind_check CHECK (kind IN ('cash','card','coupon','other'))",
    "ALTER TABLE refuels DROP CONSTRAINT IF EXISTS refuels_source_check",
    "ALTER TABLE refuels ADD CONSTRAINT refuels_source_check CHECK (source IN ('warehouse','cash','card','coupon','other'))",
    "ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
    "CREATE TABLE IF NOT EXISTS fuel_types (id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name TEXT NOT NULL UNIQUE, is_active BOOLEAN NOT NULL DEFAULT TRUE)",
    "INSERT INTO fuel_types(name) SELECT t FROM unnest(ARRAY['ДТ','АИ-92','АИ-95','АИ-98','Газ']) AS t WHERE NOT EXISTS (SELECT 1 FROM fuel_types WHERE name = t)",
]

# Справочники по умолчанию
SEED_STATEMENTS = [
    "INSERT INTO payment_methods(name, kind) SELECT 'За наличные', 'cash' "
    "WHERE NOT EXISTS (SELECT 1 FROM payment_methods WHERE name = 'За наличные')",
    "INSERT INTO payment_methods(name, kind) SELECT 'По карте', 'card' "
    "WHERE NOT EXISTS (SELECT 1 FROM payment_methods WHERE name = 'По карте')",
    "INSERT INTO payment_methods(name, kind) SELECT 'По талону', 'coupon' "
    "WHERE NOT EXISTS (SELECT 1 FROM payment_methods WHERE name = 'По талону')",
    # поставщики из ранее оформленных поступлений становятся элементами списка
    "INSERT INTO suppliers(name) SELECT DISTINCT supplier FROM warehouse_receipts "
    "WHERE supplier NOT IN (SELECT name FROM suppliers)",
    # прежние заправки получают способ оплаты своего типа
    "UPDATE refuels SET method_id = (SELECT MIN(id) FROM payment_methods WHERE payment_methods.kind = refuels.source) "
    "WHERE method_id IS NULL AND source <> 'warehouse'",
]


def init_schema(conn):
    for stmt in SCHEMA_STATEMENTS:
        conn.execute(stmt)
    for stmt in MIGRATIONS:
        conn.execute(stmt)
    for stmt in SEED_STATEMENTS:
        conn.execute(stmt)


def is_empty(conn):
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
