"Бизнес-логика АвтоГСМ-Учёт"
from __future__ import annotations

import csv
import hashlib
import hmac
import math
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

# константы
TOL_VOLUME = 0.01        
FAR = date(9999, 12, 31)

SOURCES = {
    "warehouse": "Со склада",
    "cash": "За наличные",
    "card": "По карте",
    "coupon": "По талону",
}
ROLE_TITLES = {
    "admin": "Администратор системы",
    "storekeeper": "Кладовщик",
    "dispatcher": "Диспетчер",
    "accountant": "Бухгалтер по учёту ГСМ",
    "manager": "Руководитель подразделения",
}
# Внутренняя категория нужна для учёта; пользователь задаёт любое название способа оплаты.
METHOD_KINDS = {"cash": "Наличный расчёт", "card": "Топливная карта", "coupon": "Талон", "other": "Другой способ"}
PERMS = {
    "admin": {"users.manage", "report.view"},
    "storekeeper": {"receipt.add", "supplier.edit", "refuel.warehouse", "inventory.warehouse","fuel_type.edit", "report.view"},
    "dispatcher": {"waybill.add", "drain.add", "inventory.tank", "vehicle.edit", "driver.edit", "report.view"},
    "accountant": {"refuel.cash", "refuel.card", "refuel.coupon", "refuel.other", "method.edit", "card.edit", "processing.manage", "report.view"},
    "manager": {"report.view"},
}
SYSTEM_USER = {"id": None, "login": "system", "role": "__system__", "full_name": "Система"}


# ошибки/результаты
class AppError(Exception):
    """Базовая ошибка приложения (показывается пользователю)."""


class ValidationError(AppError):
    pass


class PermissionDenied(AppError):
    pass


@dataclass
class Result:
    id: int | None = None
    warnings: list = field(default_factory=list)
    message: str = ""      # сообщение пользователю об успешной операции


# права доступа
def can(user, perm) -> bool:
    "Проверяет, есть ли у пользователя указанное право."
    if user["role"] == "__system__":
        return True
    allowed = PERMS.get(user["role"], set())
    if isinstance(perm, str):
        return perm in allowed
    return any(p in allowed for p in perm)


def need(user, perm):
    if not can(user, perm):
        raise PermissionDenied("Недостаточно прав для выполнения этой операции")


# разбор значений
def parse_float(value, label, *, positive=False, nonneg=False, required=True):
    if value is None or str(value).strip() == "":
        if required:
            raise ValidationError(f"Поле «{label}» обязательно для заполнения")
        return None
    try:
        x = float(str(value).replace("\u00a0", "").replace(" ", "").replace(",", "."))
    except ValueError:
        raise ValidationError(f"Поле «{label}»: ожидается число, введено «{value}»") from None
    if not math.isfinite(x):
        raise ValidationError(f"Поле «{label}»: недопустимое значение")
    if positive and x <= 0:
        raise ValidationError(f"Поле «{label}» должно быть больше нуля")
    if nonneg and x < 0:
        raise ValidationError(f"Поле «{label}» не может быть отрицательным")
    return round(x, 2)


def parse_date(value, label="Дата") -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValidationError(f"Поле «{label}»: ожидается дата в формате ДД.ММ.ГГГГ, введено «{text}»")


def parse_datetime(value, label="Дата и время") -> datetime:
    if isinstance(value, datetime):
        return value.replace(second=0, microsecond=0)
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M:%S",
                "%d.%m.%Y %H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(second=0, microsecond=0)
        except ValueError:
            pass
    raise ValidationError(f"Поле «{label}»: ожидается ДД.ММ.ГГГГ ЧЧ:ММ, введено «{text}»")


def parse_text(value, label, *, required=True, maxlen=200):
    text = str(value or "").strip()
    if required and not text:
        raise ValidationError(f"Поле «{label}» обязательно для заполнения")
    if len(text) > maxlen:
        raise ValidationError(f"Поле «{label}» слишком длинное (максимум {maxlen} символов)")
    return text


def normalize_card(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    card = str(value or "").strip()
    if card.startswith('="') and card.endswith('"'):   
        card = card[2:-1]
    card = re.sub(r"[\s\-]", "", card)
    if not card:
        raise ValidationError("Не указан номер карты")
    if re.search(r"\d[eE][+\-]?\d", card):
        raise ValidationError(f"Номер карты «{value}» искажён: Excel превратил длинное число в экспоненту. "
                              "Задайте для столбца текстовый формат и заново сформируйте файл")
    return card


def next_day(d: date) -> date:
    return d + timedelta(days=1)


def day_start(d: date) -> datetime:
    return datetime.combine(d, time.min)


def disp(value):
    "Значение для показа в таблицах: даты и время — в виде ГГГГ-ММ-ДД [ЧЧ:ММ]."
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return value


def _ref_id(conn, table, value, label):
    if value in (None, ""):
        raise ValidationError(f"Выберите значение: «{label}»")
    row = conn.execute(f"SELECT id FROM {table} WHERE id = %s", (value,)).fetchone()  # table — внутренняя константа
    if row is None:
        raise ValidationError(f"«{label}»: запись не найдена в справочнике")
    return int(value)


# вставка записей



def _insert(conn, user, table, data: dict, entity=None, details=""):
    "Вставка записи в транзакции. entity и details не используются (журнал действий удалён из системы)."
    cols = list(data)
    sql = f"INSERT INTO {table}({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id"
    try:
        with conn.transaction():
            new_id = conn.execute(sql, [data[c] for c in cols]).fetchall()[0]["id"]
    except conn.IntegrityError as e:
        reason = str(e).splitlines()[0] if str(e) else "ограничение БД"
        raise ValidationError(f"Запись не сохранена: нарушено ограничение целостности БД ({reason})") from e
    return new_id


# пользователи
USER_REF_TABLES = ("warehouse_receipts", "refuels", "drains", "inventories", "waybills")


def _hash(password, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000).hex()


def create_user(conn, actor, d):
    need(actor, "users.manage")
    login = parse_text(d.get("login"), "Логин", maxlen=40)
    name = parse_text(d.get("full_name"), "ФИО")
    role = d.get("role")
    if role not in ROLE_TITLES:
        raise ValidationError("Выберите роль пользователя")
    password = str(d.get("password") or "")
    if len(password) < 6:
        raise ValidationError("Пароль должен содержать не менее 6 символов")
    salt = secrets.token_hex(16)
    uid = _insert(conn, actor, "users",
                  {"login": login, "full_name": name, "role": role, "salt": salt,
                   "pwd_hash": _hash(password, salt)})
    return Result(uid)


def authenticate(conn, login, password):
    login = (login or "").strip()
    row = conn.execute("SELECT * FROM users WHERE login = %s", (login,)).fetchone()
    ok = row is not None and hmac.compare_digest(_hash(password or "", row["salt"]), row["pwd_hash"])
    if not ok:
        return None
    return {"id": row["id"], "login": row["login"], "full_name": row["full_name"], "role": row["role"]}


def _check_password(password):
    if len(password) < 6:
        raise ValidationError("Пароль должен содержать не менее 6 символов")


def _write_password(conn, user_id, password):
    salt = secrets.token_hex(16)
    with conn.transaction():
        conn.execute("UPDATE users SET salt = %s, pwd_hash = %s WHERE id = %s", (salt, _hash(password, salt), user_id))


def change_password(conn, user, d):
    "Смена собственного пароля: нужно ввести текущий пароль и новый пароль дважды."
    if user.get("id") is None:
        raise ValidationError("Системная учётная запись не имеет пароля")
    row = conn.execute("SELECT salt, pwd_hash FROM users WHERE id = %s", (user["id"],)).fetchone()
    old, new, repeat = str(d.get("old") or ""), str(d.get("new") or ""), str(d.get("repeat") or "")
    if row is None or not hmac.compare_digest(_hash(old, row["salt"]), row["pwd_hash"]):
        raise ValidationError("Текущий пароль указан неверно")
    _check_password(new)
    if new != repeat:
        raise ValidationError("Новый пароль и его повтор не совпадают")
    if new == old:
        raise ValidationError("Новый пароль совпадает с текущим")
    _write_password(conn, user["id"], new)
    return Result(user["id"], message="Пароль изменён")


def reset_password(conn, actor, d):
    "Администратор задаёт пользователю новый пароль"
    need(actor, "users.manage")
    uid = _ref_id(conn, "users", d.get("id"), "Пользователь")
    new = str(d.get("password") or "")
    _check_password(new)
    _write_password(conn, uid, new)
    return Result(uid, message="Новый пароль задан. Сообщите его пользователю.")


def delete_user(conn, actor, d):
    "Удаление учётной записи. Операции, внесённые пользователем, сохраняются."
    need(actor, "users.manage")
    uid = _ref_id(conn, "users", d.get("id"), "Пользователь")
    if uid == actor["id"]:
        raise ValidationError("Нельзя удалить собственную учётную запись")
    row = conn.execute("SELECT role FROM users WHERE id = %s", (uid,)).fetchone()
    if row["role"] == "admin" and conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0] <= 1:
        raise ValidationError("Нельзя удалить последнего администратора")
    with conn.transaction():
        for table in USER_REF_TABLES:
            conn.execute(f"UPDATE {table} SET user_id = NULL WHERE user_id = %s", (uid,))  # table — внутренняя константа
        conn.execute("DELETE FROM users WHERE id = %s", (uid,))
    return Result(uid)


#справочники
def add_vehicle(conn, user, d):
    need(user, "vehicle.edit")
    fuel = d.get("fuel_type")
    if fuel not in fuel_type_names(conn):
        raise ValidationError("Выберите вид топлива")
    plate = parse_text(d.get("plate"), "Гос. номер", maxlen=15).upper().replace(" ", "")
    data = {
        "plate": plate,
        "model": parse_text(d.get("model"), "Модель"),
        "fuel_type": fuel,
        "tank_capacity": parse_float(d.get("tank_capacity"), "Ёмкость бака, л", positive=True),
        "norm_per_100km": parse_float(d.get("norm_per_100km"), "Норма, л/100 км", positive=True),
        "initial_fuel": parse_float(d.get("initial_fuel") or 0, "Начальный остаток, л", nonneg=True),
    }
    if data["initial_fuel"] > data["tank_capacity"]:
        raise ValidationError("Начальный остаток больше ёмкости бака")
    return Result(_insert(conn, user, "vehicles", data))


def add_driver(conn, user, d):
    need(user, "driver.edit")
    data = {"full_name": parse_text(d.get("full_name"), "ФИО водителя"),
            "license_no": parse_text(d.get("license_no"), "Номер в/у", required=False, maxlen=30)}
    return Result(_insert(conn, user, "drivers", data))


def delete_driver(conn, actor, d):
    "Скрывает уволенного водителя из активного списка, сохраняя учётные документы."
    need(actor, "driver.edit")
    did = _ref_id(conn, "drivers", d.get("id"), "Водитель")
    with conn.transaction():
        conn.execute("UPDATE drivers SET is_active = FALSE WHERE id = %s", (did,))
    return Result(did, message="Водитель убран из активного списка. Исторические записи сохранены.")



def set_vehicle_norm(conn, user, d):
    "Изменение нормы расхода ТС. Действует для новых путевых листов."
    need(user, "norm.edit")
    vid = _ref_id(conn, "vehicles", d.get("id"), "Транспортное средство")
    norm = parse_float(d.get("norm"), "Норма, л/100 км", positive=True)
    with conn.transaction():
        conn.execute("UPDATE vehicles SET norm_per_100km = %s WHERE id = %s", (norm, vid))
    return Result(vid)


def _unique_name(conn, table, name, what):
    "Проверяет уникальность имени среди активных записей."
    # Проверяем наличие столбца is_active
    has_active = conn.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = 'is_active'",
        (table,)
    ).fetchone() is not None
    
    if has_active:
        taken = [r[0].casefold() for r in conn.execute(
            f"SELECT name FROM {table} WHERE is_active = TRUE"
        ).fetchall()]
    else:
        taken = [r[0].casefold() for r in conn.execute(
            f"SELECT name FROM {table}"
        ).fetchall()]
    
    if name.casefold() in taken:
        raise ValidationError(f"{what} «{name}» уже есть в списке")

def _restore_if_inactive(conn, table, name):
    "Если есть скрытая запись с таким именем, восстанавливает её. Возвращает True, если восстановлена."
    has_active = conn.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = 'is_active'",
        (table,)
    ).fetchone() is not None
    
    if not has_active:
        return False
    
    row = conn.execute(
        f"SELECT id FROM {table} WHERE name = %s AND is_active = FALSE",
        (name,)
    ).fetchone()
    
    if row:
        with conn.transaction():
            conn.execute(f"UPDATE {table} SET is_active = TRUE WHERE id = %s", (row[0],))
        return True
    return False



def add_supplier(conn, user, d):
    need(user, "supplier.edit")
    name = parse_text(d.get("name"), "Наименование поставщика")
    
    # Сначала пытаемся восстановить скрытую запись
    if _restore_if_inactive(conn, "suppliers", name):
        row = conn.execute("SELECT id FROM suppliers WHERE name = %s", (name,)).fetchone()
        return Result(row[0], message=f"Поставщик «{name}» восстановлен из архива.")
    
    # Если скрытой записи нет, проверяем уникальность среди активных
    _unique_name(conn, "suppliers", name, "Поставщик")
    return Result(_insert(conn, user, "suppliers", {"name": name}))

def delete_supplier(conn, actor, d):
    "Скрывает поставщика из активного списка, сохраняя учётные документы."
    need(actor, "supplier.edit")
    sid = _ref_id(conn, "suppliers", d.get("id"), "Поставщик")
    with conn.transaction():
        conn.execute("UPDATE suppliers SET is_active = FALSE WHERE id = %s", (sid,))
    return Result(sid, message="Поставщик убран из активного списка. Исторические записи сохранены.")

def list_fuel_types(conn, active_only=True):
    "Список видов топлива: [(id, name), ...]. По умолчанию — только активные."
    sql = "SELECT id, name FROM fuel_types"
    if active_only:
        sql += " WHERE is_active = TRUE"
    sql += " ORDER BY name"
    return [(r["id"], r["name"]) for r in conn.execute(sql).fetchall()]

def fuel_type_names(conn, active_only=True):
    "Только названия видов топлива"
    return [name for _, name in list_fuel_types(conn, active_only)]

def add_fuel_type(conn, user, d):
    need(user, "fuel_type.edit")
    name = parse_text(d.get("name"), "Вид топлива", maxlen=40)
    
    # Сначала пытаемся восстановить скрытую запись
    if _restore_if_inactive(conn, "fuel_types", name):
        row = conn.execute("SELECT id FROM fuel_types WHERE name = %s", (name,)).fetchone()
        return Result(row[0], message=f"Вид топлива «{name}» восстановлен из архива.")
    
    # Если скрытой записи нет, проверяем уникальность среди активных
    _unique_name(conn, "fuel_types", name, "Вид топлива")
    return Result(_insert(conn, user, "fuel_types", {"name": name}))

def delete_fuel_type(conn, user, d):
    "Скрывает вид топлива из активного списка, сохраняя учётные документы."
    need(user, "fuel_type.edit")
    fid = _ref_id(conn, "fuel_types", d.get("id"), "Вид топлива")
    with conn.transaction():
        conn.execute("UPDATE fuel_types SET is_active = FALSE WHERE id = %s", (fid,))
    return Result(fid, message="Вид топлива убран из активного списка. Исторические записи сохранены.")

def add_payment_method(conn, user, d):
    need(user, "method.edit")
    name = parse_text(d.get("name"), "Название способа оплаты", maxlen=80)
    low = name.casefold()
    if "карт" in low:
        kind = "card"
    elif "налич" in low or "cash" in low:
        kind = "cash"
    elif "талон" in low or "coupon" in low:
        kind = "coupon"
    else:
        kind = "other"
    _unique_name(conn, "payment_methods", name, "Способ оплаты")
    return Result(_insert(conn, user, "payment_methods", {"name": name, "kind": kind}))


def add_card(conn, user, d):
    "Добавить топливную карту; это зона ответственности бухгалтера по учёту ГСМ."
    need(user, "card.edit")
    data = {"card_no": normalize_card(d.get("card_no"))}
    return Result(_insert(conn, user, "fuel_cards", data), message=f"Топливная карта {data['card_no']} добавлена")


def add_processing_record(conn, user, d):
    "Добавить строку из отчёта процессингового центра для последующей сверки с чеками."
    need(user, "processing.manage")
    batch = parse_text(d.get("batch"), "Название / номер отчёта", maxlen=120)
    op_time = parse_datetime(d.get("op_time"))
    card_no = normalize_card(d.get("card_no"))
    place = parse_text(d.get("place"), "АЗС / место заправки", required=False, maxlen=120)
    volume = parse_float(d.get("volume"), "Объём, л", positive=True)
    amount = parse_float(d.get("amount"), "Сумма, руб", nonneg=True)
    details = parse_text(d.get("details"), "Комментарий", required=False, maxlen=500)
    rid = _insert(conn, user, "processing_records", {
        "batch": batch, "op_time": op_time, "place": place, "card_no": card_no,
        "volume": volume, "amount": amount, "status": "Не сверено", "details": details,
    })
    return Result(rid, message="Запись отчёта процессингового центра добавлена. Выполните сверку с чеками.")


def _read_processing_table(path):
    "Прочитать таблицу CSV или распространённые форматы Excel в список строк."
    ext = os.path.splitext(path)[1].lower()
    if ext in {".xlsx", ".xlsm", ".xltx", ".xltm"}:
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise ValidationError("Для чтения Excel установите зависимости: pip install -r requirements.txt") from None
        try:
            wb = load_workbook(path, read_only=True, data_only=True)
            try:
                for ws in wb.worksheets:
                    rows = [[cell for cell in row] for row in ws.iter_rows(values_only=True)]
                    rows = [row for row in rows if any(v is not None and str(v).strip() for v in row)]
                    if rows:
                        return rows
            finally:
                wb.close()
        except Exception as e:
            raise ValidationError(f"Не удалось прочитать файл Excel: {e}") from None
        return []
    if ext == ".xls":
        try:
            import xlrd
        except ImportError:
            raise ValidationError("Для файлов .xls установите зависимости: pip install -r requirements.txt") from None
        try:
            book = xlrd.open_workbook(path, on_demand=True)
            try:
                for sheet in book.sheets():
                    rows = [sheet.row_values(i) for i in range(sheet.nrows)]
                    rows = [row for row in rows if any(v is not None and str(v).strip() for v in row)]
                    if rows:
                        # Преобразуем числовые даты Excel в datetime.
                        for ri, row in enumerate(rows):
                            for ci, value in enumerate(row):
                                if isinstance(value, float) and ci < len(row):
                                    cell_type = sheet.cell_type(ri, ci) if ri < sheet.nrows and ci < sheet.ncols else None
                                    if cell_type == xlrd.XL_CELL_DATE:
                                        rows[ri][ci] = xlrd.xldate.xldate_as_datetime(value, book.datemode)
                        return rows
            finally:
                book.release_resources()
        except ValidationError:
            raise
        except Exception as e:
            raise ValidationError(f"Не удалось прочитать файл Excel .xls: {e}") from None
        return []
    if ext == ".xlsb":
        try:
            from pyxlsb import open_workbook
        except ImportError:
            raise ValidationError("Для файлов .xlsb установите зависимости: pip install -r requirements.txt") from None
        try:
            with open_workbook(path) as wb:
                for sheet_name in wb.sheets:
                    with wb.get_sheet(sheet_name) as sheet:
                        rows = [[cell.v for cell in row] for row in sheet.rows()]
                        rows = [row for row in rows if any(v is not None and str(v).strip() for v in row)]
                        if rows:
                            # Даты .xlsb часто приходят как серийные числа Excel; они
                            # будут обработаны ниже, если заголовок указывает на дату.
                            return rows
        except Exception as e:
            raise ValidationError(f"Не удалось прочитать файл Excel .xlsb: {e}") from None
        return []
    if ext in {".csv", ".txt", ""}:
        last_error = None
        for encoding in ("utf-8-sig", "cp1251", "utf-8", "latin-1"):
            try:
                with open(path, "r", encoding=encoding, newline="") as f:
                    sample = f.read(8192)
                    f.seek(0)
                    if not sample.strip():
                        return []
                    try:
                        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
                    except csv.Error:
                        delimiter = ";" if sample.count(";") >= sample.count(",") else ","
                        return list(csv.reader(f, delimiter=delimiter))
                    return list(csv.reader(f, dialect))
            except UnicodeDecodeError as e:
                last_error = e
            except csv.Error as e:
                raise ValidationError(f"Ошибка чтения CSV: {e}") from None
        raise ValidationError(f"Не удалось прочитать CSV: проверьте кодировку и формат файла ({last_error}).") from None
    raise ValidationError("Формат файла не поддерживается. Выберите CSV, XLS, XLSX, XLSM или XLSB.")


def import_processing_csv(conn, user, d):
    "Импорт CSV/Excel-отчёта процессингового центра. Нужны дата/время, карта, объём и сумма."
    need(user, "processing.manage")
    path = str(d.get("path") or "").strip()
    if not path or not os.path.isfile(path):
        raise ValidationError("Файл отчёта не выбран или не найден")
    aliases = {
        "batch": {"batch", "report", "отчёт", "отчет", "номер отчёта", "номер отчета", "название отчёта", "название отчета"},
        "op_time": {"op_time", "datetime", "дата и время", "дата/время", "время операции", "дата операции", "дата"},
        "op_date": {"op_date", "дата заправки", "дата операции", "дата"},
        "op_clock": {"time", "время", "время заправки", "время операции"},
        "place": {"place", "азс", "место", "станция", "место заправки"},
        "card_no": {"card_no", "card", "карта", "номер карты", "номер топливной карты"},
        "volume": {"volume", "объём", "объем", "литры", "количество", "объём, л", "объем, л"},
        "amount": {"amount", "сумма", "стоимость", "сумма, руб", "сумма руб"},
        "details": {"details", "комментарий", "примечание"},
    }
    filename = os.path.basename(path)
    rows = _read_processing_table(path)
    if not rows:
        raise ValidationError("Файл пуст или в нём нет строк с данными")

    def norm_header(value):
        return re.sub(r"\s+", " ", str(value or "").replace("\ufeff", "").strip().casefold())

    # Первая непустая строка считается заголовками.
    header_index = next((i for i, row in enumerate(rows) if any(norm_header(v) for v in row)), None)
    if header_index is None:
        raise ValidationError("Файл пуст или в нём отсутствует строка заголовков")
    headers = rows[header_index]
    field_map = {}
    for header in headers:
        normalized = norm_header(header)
        for key, names in aliases.items():
            if normalized in names and key not in field_map:
                field_map[key] = header
    # Если в таблице отдельные столбцы «Дата» и «Время», используем их вместе.
    if "op_time" not in field_map and "op_date" in field_map:
        field_map["op_time"] = field_map["op_date"]
    missing = [key for key in ("op_time", "card_no", "volume", "amount") if key not in field_map]
    if missing:
        raise ValidationError("Не найдены обязательные столбцы: дата/время, номер карты, объём, сумма. Проверьте строку заголовков.")

    parsed = []
    for line_no, values in enumerate(rows[header_index + 1:], start=header_index + 2):
        row = {headers[i]: values[i] if i < len(values) else None for i in range(len(headers))}
        if not any(v is not None and str(v).strip() for v in row.values()):
            continue
        def value(key, default=""):
            return row.get(field_map.get(key), default) if field_map.get(key) is not None else default
        try:
            raw_time = value("op_time")
            clock = value("op_clock")
            # В бинарных Excel-таблицах (.xlsb) даты/время могут храниться
            # как серийные числа Excel.
            if isinstance(raw_time, (int, float)) and not isinstance(raw_time, bool):
                try:
                    from openpyxl.utils.datetime import from_excel
                    raw_time = from_excel(raw_time)
                except Exception:
                    pass
            if isinstance(clock, (int, float)) and not isinstance(clock, bool):
                seconds = round(float(clock) * 86400) % 86400
                clock = time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)
            if isinstance(raw_time, datetime):
                if clock not in (None, ""):
                    if isinstance(clock, datetime):
                        raw_time = raw_time.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
                    elif isinstance(clock, time):
                        raw_time = raw_time.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
                    else:
                        t = str(clock).strip()
                        for fmt in ("%H:%M", "%H:%M:%S"):
                            try:
                                parsed_time = datetime.strptime(t, fmt).time()
                                raw_time = raw_time.replace(hour=parsed_time.hour, minute=parsed_time.minute, second=0, microsecond=0)
                                break
                            except ValueError:
                                pass
                op_time = parse_datetime(raw_time)
            else:
                raw_time = str(raw_time or "").strip()
                if clock not in (None, "") and raw_time:
                    if isinstance(clock, (datetime, time)):
                        clock_text = clock.strftime("%H:%M")
                    else:
                        clock_text = str(clock).strip()
                    raw_time = f"{raw_time} {clock_text}"
                if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", raw_time) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_time):
                    raw_time += " 00:00"
                op_time = parse_datetime(raw_time)
            parsed.append({
                "batch": parse_text(value("batch", filename) or filename, "Название отчёта", maxlen=120),
                "op_time": op_time,
                "place": parse_text(value("place"), "АЗС / место заправки", required=False, maxlen=120),
                "card_no": normalize_card(value("card_no")),
                "volume": parse_float(value("volume"), "Объём, л", positive=True),
                "amount": parse_float(value("amount"), "Сумма, руб", nonneg=True),
                "details": parse_text(value("details"), "Комментарий", required=False, maxlen=500),
            })
        except ValidationError as e:
            raise ValidationError(f"Строка {line_no}: {e}") from e
    if not parsed:
        raise ValidationError("В файле нет строк операций для импорта")
    # Отчёт можно загружать повторно после добавления новых строк. Уже импортированные
    # операции пропускаются по естественному ключу (карта, дата/время, объём, сумма),
    # а новые добавляются. Это также защищает от дублей внутри самого файла.
    inserted = 0
    skipped = 0
    try:
        with conn.transaction():
            for row in parsed:
                cols = list(row) + ["status"]
                values = [row[k] for k in row] + ["Не сверено"]
                cur = conn.execute(
                    f"INSERT INTO processing_records({', '.join(cols)}) "
                    f"VALUES ({', '.join(['%s'] * len(cols))}) "
                    "ON CONFLICT (card_no, op_time, volume, amount) DO NOTHING RETURNING id",
                    values,
                )
                if cur.fetchone() is None:
                    skipped += 1
                else:
                    inserted += 1
    except conn.IntegrityError as e:
        raise ValidationError(f"Не удалось импортировать отчёт: {e}") from e
    if inserted == 0 and skipped:
        message = f"Новых операций нет. Все {skipped} строк уже были загружены; повторные записи пропущены."
    elif skipped:
        message = (f"Добавлено новых операций: {inserted}. Повторных строк пропущено: {skipped}. "
                   "Существующие записи и результаты прежней сверки сохранены. Выполните сверку с чеками.")
    else:
        message = f"Добавлено новых операций: {inserted}. Выполните сверку с чеками."
    return Result(message=message)


def reconcile_processing(conn, user, d=None):
    "Сверить процессинговые операции с чеками и записать подробный статус каждой строки."
    need(user, "processing.manage")
    records = conn.execute("SELECT * FROM processing_records ORDER BY op_time, id").fetchall()
    refuels = conn.execute("""SELECT r.id, r.op_time, r.volume, r.amount, c.card_no, r.doc_no
        FROM refuels r JOIN fuel_cards c ON c.id = r.card_id
        WHERE r.source = 'card' ORDER BY r.op_time, r.id""").fetchall()
    used = set()
    matched_count = 0
    discrepancy_count = 0
    missing_count = 0
    with conn.transaction():
        for p in records:
            p_time = p["op_time"]
            if isinstance(p_time, str):
                p_time = parse_datetime(p_time)
            candidates = []
            for r in refuels:
                if r["id"] in used or normalize_card(r["card_no"]) != normalize_card(p["card_no"]):
                    continue
                r_time = r["op_time"]
                if isinstance(r_time, str):
                    r_time = parse_datetime(r_time)
                delta = abs((r_time - p_time).total_seconds())
                if delta <= 15 * 60:
                    vol_diff = abs(float(r["volume"]) - float(p["volume"]))
                    amt_diff = abs(float(r["amount"]) - float(p["amount"]))
                    exact = vol_diff <= 0.01 and amt_diff <= 0.01
                    candidates.append((0 if exact else 1, delta, r, exact, vol_diff, amt_diff))
            if not candidates:
                conn.execute("UPDATE processing_records SET matched_refuel_id = NULL, status = %s WHERE id = %s",
                             ("Нет чека", p["id"]))
                missing_count += 1
                continue
            candidates.sort(key=lambda x: (x[0], x[1]))
            _, _, chosen, exact, vol_diff, amt_diff = candidates[0]
            used.add(chosen["id"])
            if exact:
                status = "Совпадает"
                matched_count += 1
            else:
                mismatches = []
                if vol_diff > 0.01:
                    mismatches.append(f"литры: процессинг {float(p['volume']):.2f} л, чек {float(chosen['volume']):.2f} л")
                if amt_diff > 0.01:
                    mismatches.append(f"сумма: процессинг {float(p['amount']):.2f} руб., чек {float(chosen['amount']):.2f} руб.")
                status = "Не совпадает: " + "; ".join(mismatches)
                discrepancy_count += 1
            conn.execute("UPDATE processing_records SET matched_refuel_id = %s, status = %s WHERE id = %s",
                         (chosen["id"], status, p["id"]))

    # Чеки без строки процессинга учитываются только в диапазоне дат загруженного отчёта.
    unreported_count = 0
    if records:
        report_times = [parse_datetime(r["op_time"]) if isinstance(r["op_time"], str) else r["op_time"]
                        for r in records]
        period_start, period_end = min(report_times), max(report_times)
        for r in refuels:
            r_time = parse_datetime(r["op_time"]) if isinstance(r["op_time"], str) else r["op_time"]
            if (period_start - timedelta(minutes=15) <= r_time <= period_end + timedelta(minutes=15)
                    and r["id"] not in used):
                unreported_count += 1
    return Result(message=(
        "Итог сверки\n\n"
        f"Совпадает: {matched_count}\n"
        f"Не совпадает: {discrepancy_count}\n"
        f"Нет чека: {missing_count}\n"
        f"Чек есть, но в процессинге нет: {unreported_count}\n\n"
        "Подробный статус каждой операции показан в таблице."
    ))


# ---------------------------------------------------------------- остатки
def tank_balance(conn, vehicle_id, before: date = FAR):
    "Расчётный остаток в баке на начало даты `before` (сама дата не включается)."
    t = day_start(before)
    row = conn.execute(
        """SELECT v.initial_fuel
            + COALESCE((SELECT SUM(volume) FROM refuels
                        WHERE vehicle_id = v.id AND op_time < %s), 0)
            - COALESCE((SELECT SUM(volume) FROM drains
                        WHERE vehicle_id = v.id AND op_time < %s), 0)
            - COALESCE((SELECT SUM(fact_consumption) FROM waybills
                        WHERE vehicle_id = v.id AND wb_date < %s), 0)
            + COALESCE((SELECT SUM(diff) FROM inventories
                        WHERE vehicle_id = v.id AND kind = 'tank' AND inv_date < %s), 0)
           FROM vehicles v WHERE v.id = %s""",
        (t, t, before, before, vehicle_id),
    ).fetchone()
    return round(row[0], 2) if row and row[0] is not None else 0.0


def warehouse_stock(conn, fuel_type, before: date = FAR):
    t = day_start(before)
    row = conn.execute(
        """SELECT COALESCE((SELECT SUM(volume) FROM warehouse_receipts
                            WHERE fuel_type = %s AND doc_date < %s), 0)
                - COALESCE((SELECT SUM(volume) FROM refuels
                            WHERE source = 'warehouse' AND fuel_type = %s AND op_time < %s), 0)
                + COALESCE((SELECT SUM(diff) FROM inventories
                            WHERE kind = 'warehouse' AND fuel_type = %s AND inv_date < %s), 0)""",
        (fuel_type, before, fuel_type, t, fuel_type, before),
    ).fetchone()
    return round(row[0], 2)


# ---------------------------------------------------------------- операции
def next_issue_no(conn):
    "Следующий номер документа отпуска топлива вида ОТП-<число>."
    nums = []
    for r in conn.execute("SELECT doc_no FROM refuels WHERE doc_no LIKE %s", ("ОТП-%",)).fetchall():
        m = re.fullmatch(r"ОТП-(\d+)", r[0] or "")
        if m:
            nums.append(int(m.group(1)))
    return f"ОТП-{max(nums, default=0) + 1}"


def next_waybill_no(conn):
    "Следующий автоматический номер путевого листа."
    nums = []
    for r in conn.execute("SELECT number FROM waybills WHERE number LIKE %s", ("ПЛ-%",)).fetchall():
        m = re.fullmatch(r"ПЛ-(\d+)", r[0] or "")
        if m:
            nums.append(int(m.group(1)))
    return f"ПЛ-{max(nums, default=0) + 1}"


def next_receipt_no(conn):
    "Следующий номер накладной вида ТН-<число>."
    nums = []
    for r in conn.execute("SELECT doc_no FROM warehouse_receipts WHERE doc_no LIKE %s", ("ТН-%",)).fetchall():
        m = re.fullmatch(r"ТН-(\d+)", r[0] or "")
        if m:
            nums.append(int(m.group(1)))
    return f"ТН-{max(nums, default=0) + 1}"


def add_receipt(conn, user, d):
    need(user, "receipt.add")
    fuel = d.get("fuel_type")
    if fuel not in fuel_type_names(conn):
        raise ValidationError("Выберите вид топлива")
    sid = _ref_id(conn, "suppliers", d.get("supplier_id"), "Поставщик")
    supplier = conn.execute("SELECT name FROM suppliers WHERE id = %s", (sid,)).fetchone()[0]
    data = {
        "doc_date": parse_date(d.get("doc_date"), "Дата поступления"),
        "supplier": supplier,
        "fuel_type": fuel,
        "volume": parse_float(d.get("volume"), "Объём, л", positive=True),
        "price": parse_float(d.get("price") or 0, "Цена за литр, руб", nonneg=True),
        "user_id": user["id"],
    }
    with conn.transaction():
        conn.lock("receipt_no")                      # два кладовщика не получат один номер
        data["doc_no"] = next_receipt_no(conn)
        rid = _insert(conn, user, "warehouse_receipts", data)
    return Result(rid, message=f"Накладной присвоен номер {data['doc_no']}")


def _resolve_method(conn, d):
    "Способ заправки: (тип, id способа оплаты, название). Со склада либо способ оплаты из справочника."
    if d.get("method_id") not in (None, ""):
        row = conn.execute("SELECT id, name, kind FROM payment_methods WHERE id = %s", (d["method_id"],)).fetchone()
        if row is None:
            raise ValidationError("Способ оплаты не найден в справочнике")
        return row["kind"], row["id"], row["name"]
    source = d.get("source")
    if source == "warehouse":
        return "warehouse", None, SOURCES["warehouse"]
    if source in METHOD_KINDS:      # категория указана без конкретного способа — берётся способ по умолчанию
        row = conn.execute("SELECT id, name FROM payment_methods WHERE kind = %s ORDER BY id LIMIT 1", (source,)).fetchone()
        return source, (row["id"] if row else None), (row["name"] if row else SOURCES[source])
    raise ValidationError("Выберите способ заправки")


def add_refuel(conn, user, d):
    source, method_id, method_name = _resolve_method(conn, d)
    need(user, f"refuel.{source}")
    op_time = parse_datetime(d.get("op_time"))
    vid = _ref_id(conn, "vehicles", d.get("vehicle_id"), "Транспортное средство")
    did = _ref_id(conn, "drivers", d.get("driver_id"), "Водитель")
    veh = conn.execute("SELECT * FROM vehicles WHERE id = %s", (vid,)).fetchone()
    fuel = d.get("fuel_type") or veh["fuel_type"]
    if fuel != veh["fuel_type"]:
        raise ValidationError(f"Вид топлива «{fuel}» не соответствует ТС {veh['plate']} ({veh['fuel_type']})")
    volume = parse_float(d.get("volume"), "Объём, л", positive=True)
    amount = parse_float(d.get("amount") or 0, "Сумма, руб", nonneg=True)
    if source in ("cash", "card") and amount <= 0:
        raise ValidationError(f"Для способа «{method_name}» укажите сумму по чеку")
    card_id = None
    if source == "card":
        card_id = _ref_id(conn, "fuel_cards", d.get("card_id"), "Топливная карта")
    warnings = []
    with conn.transaction():
        if source == "warehouse":
            conn.lock(f"stock:{fuel}")  # проверка остатка и списание — без «гонки» между пользователями
            stock = warehouse_stock(conn, fuel)
            if volume > stock + 1e-9:
                raise ValidationError(f"Недостаточно топлива «{fuel}» на складе: остаток {stock:.2f} л, "
                                      f"требуется {volume:.2f} л")
        dup = conn.execute("SELECT id FROM refuels WHERE vehicle_id = %s AND op_time = %s "
                           "AND source = %s AND volume = %s", (vid, op_time, source, volume)).fetchone()
        if dup:
            raise ValidationError("Такая заправка уже зарегистрирована (дублирование операции)")
        bal = tank_balance(conn, vid)
        if bal + volume > veh["tank_capacity"] + 1e-9:
            warnings.append(f"Расчётный остаток в баке после заправки ({bal + volume:.2f} л) превышает ёмкость "
                            f"бака ({veh['tank_capacity']:.2f} л). Проверьте данные или проведите инвентаризацию.")
        doc_no = parse_text(d.get("doc_no"), "Номер документа", required=False, maxlen=40)
        if source == "warehouse":
            conn.lock("issue_no")
            doc_no = next_issue_no(conn)
        data = {"op_time": op_time, "vehicle_id": vid, "driver_id": did, "source": source, "fuel_type": fuel,
                "volume": volume, "amount": amount, "card_id": card_id, "method_id": method_id,
                "doc_no": doc_no, "user_id": user["id"]}
        rid = _insert(conn, user, "refuels", data)
    return Result(rid, warnings, message=f"Документу отпуска присвоен номер {doc_no}" if source == "warehouse" else "")


def add_drain(conn, user, d):
    need(user, "drain.add")
    op_time = parse_datetime(d.get("op_time"))
    vid = _ref_id(conn, "vehicles", d.get("vehicle_id"), "Транспортное средство")
    volume = parse_float(d.get("volume"), "Объём, л", positive=True)
    authorized = d.get("authorized") in (True, 1, "1", "True")
    reason = parse_text(d.get("reason"), "Причина")
    basis = parse_text(d.get("basis"), "Основание", required=authorized)
    warnings = []
    bal = tank_balance(conn, vid)
    if volume > bal + 1e-9:
        warnings.append(f"Объём слива ({volume:.2f} л) больше расчётного остатка в баке ({bal:.2f} л).")
    data = {"op_time": op_time, "vehicle_id": vid, "volume": volume, "authorized": authorized,
            "reason": reason, "basis": basis, "user_id": user["id"]}
    rid = _insert(conn, user, "drains", data)
    return Result(rid, warnings)


def add_inventory(conn, user, d):
    kind = d.get("kind")
    if kind not in ("tank", "warehouse"):
        raise ValidationError("Выберите объект инвентаризации")
    need(user, f"inventory.{kind}")
    inv_date = parse_date(d.get("inv_date"), "Дата инвентаризации")
    actual = parse_float(d.get("actual"), "Фактический остаток, л", nonneg=True)
    warnings = []
    if kind == "tank":
        vid = _ref_id(conn, "vehicles", d.get("vehicle_id"), "Транспортное средство")
        veh = conn.execute("SELECT * FROM vehicles WHERE id = %s", (vid,)).fetchone()
        fuel, book = veh["fuel_type"], tank_balance(conn, vid, next_day(inv_date))
        if actual > veh["tank_capacity"] + 1e-9:
            raise ValidationError(f"Фактический остаток больше ёмкости бака ({veh['tank_capacity']:.2f} л)")
    else:
        vid, fuel = None, d.get("fuel_type")
        if fuel not in fuel_type_names(conn):
            raise ValidationError("Для инвентаризации склада выберите вид топлива")
        book = warehouse_stock(conn, fuel, next_day(inv_date))
    diff = round(actual - book, 2)
    data = {"inv_date": inv_date, "kind": kind, "vehicle_id": vid, "fuel_type": fuel,
            "book_qty": book, "actual_qty": actual, "diff": diff,
            "comment": parse_text(d.get("comment"), "Комментарий", required=False, maxlen=300),
            "user_id": user["id"]}
    iid = _insert(conn, user, "inventories", data)
    if abs(diff) > TOL_VOLUME:
        warnings.append(f"Выявлено расхождение: учётный остаток {book:.2f} л, фактический {actual:.2f} л, "
                        f"разница {diff:+.2f} л ({'недостача' if diff < 0 else 'излишек'}). "
                        "Расхождение требует документального оформления и анализа.")
    return Result(iid, warnings)


def add_waybill(conn, user, d):
    need(user, "waybill.add")
    number = ""
    wb_date = parse_date(d.get("wb_date"), "Дата путевого листа")
    vid = _ref_id(conn, "vehicles", d.get("vehicle_id"), "Транспортное средство")
    did = _ref_id(conn, "drivers", d.get("driver_id"), "Водитель")
    veh = conn.execute("SELECT * FROM vehicles WHERE id = %s", (vid,)).fetchone()
    route = parse_text(d.get("route"), "Маршрут")
    odo_start = parse_float(d.get("odo_start"), "Одометр при выезде, км", nonneg=True)
    odo_end = parse_float(d.get("odo_end"), "Одометр при возвращении, км", nonneg=True)
    if odo_end < odo_start:
        raise ValidationError("Показание одометра при возвращении меньше, чем при выезде")
    f_start = parse_float(d.get("fuel_start"), "Остаток при выезде, л", nonneg=True)
    f_issued = parse_float(d.get("fuel_issued") or 0, "Выдано топлива, л", nonneg=True)
    f_end = parse_float(d.get("fuel_end"), "Остаток при возвращении, л", nonneg=True)
    coef = parse_float(d.get("season_coef") or 1, "Поправочный коэффициент", positive=True)
    if f_end > veh["tank_capacity"] + 1e-9:
        raise ValidationError(f"Остаток при возвращении больше ёмкости бака ({veh['tank_capacity']:.2f} л)")
    fact = round(f_start + f_issued - f_end, 2)
    if fact < 0:
        raise ValidationError("Остаток при возвращении больше суммы остатка при выезде и выданного топлива")
    km = odo_end - odo_start
    plan = round(veh["norm_per_100km"] * km / 100 * coef, 2)
    warnings = []
    book = tank_balance(conn, vid, wb_date)
    if abs(book - f_start) > TOL_VOLUME:
        warnings.append(f"Остаток при выезде ({f_start:.2f} л) не совпадает с учётным остатком в баке "
                        f"на начало дня ({book:.2f} л).")
    issued_db = conn.execute("SELECT COALESCE(SUM(volume), 0) FROM refuels WHERE vehicle_id = %s "
                             "AND op_time >= %s AND op_time < %s",
                             (vid, day_start(wb_date), day_start(next_day(wb_date)))).fetchone()[0]
    if abs(issued_db - f_issued) > TOL_VOLUME:
        warnings.append(f"Выдано по путевому листу {f_issued:.2f} л, а зарегистрированных заправок за "
                        f"{wb_date:%d.%m.%Y} — {issued_db:.2f} л.")
    with conn.transaction():
        conn.lock("waybill_no")
        number = next_waybill_no(conn)
        data = {"number": number, "wb_date": wb_date, "vehicle_id": vid, "driver_id": did, "route": route,
                "odo_start": odo_start, "odo_end": odo_end, "fuel_start": f_start, "fuel_issued": f_issued,
                "fuel_end": f_end, "season_coef": coef, "plan_consumption": plan, "fact_consumption": fact,
                "user_id": user["id"]}
        wid = _insert(conn, user, "waybills", data)
    return Result(wid, warnings, message=f"Путевому листу присвоен номер {number}")


# выборки для интерфейса
def _rows(conn, sql, params=()):
    return [tuple(disp(v) for v in r) for r in conn.execute(sql, params).fetchall()]


def list_vehicles(conn):
    out = []
    for r in conn.execute("SELECT * FROM vehicles ORDER BY plate").fetchall():
        out.append((r["id"], r["plate"], r["model"], r["fuel_type"], r["tank_capacity"],
                    r["norm_per_100km"], r["initial_fuel"], tank_balance(conn, r["id"])))
    return out


def list_drivers(conn):
    return _rows(conn, "SELECT id, full_name, COALESCE(license_no, '') FROM drivers WHERE is_active = TRUE ORDER BY full_name")


def list_cards(conn):
    return _rows(conn, "SELECT id, card_no FROM fuel_cards ORDER BY card_no")


def list_users(conn):
    return [(r["id"], r["login"], r["full_name"], ROLE_TITLES[r["role"]])
            for r in conn.execute("SELECT * FROM users ORDER BY id").fetchall()]


def list_suppliers(conn):
    return _rows(conn, "SELECT id, name FROM suppliers WHERE is_active = TRUE ORDER BY name")


def list_payment_methods(conn):
    return [(r["id"], r["name"], METHOD_KINDS[r["kind"]])
            for r in conn.execute("SELECT * FROM payment_methods ORDER BY id").fetchall()]


def list_receipts(conn):
    return _rows(conn, """SELECT id, doc_date, COALESCE(doc_no, ''), supplier, fuel_type, volume, price,
                          ROUND(volume * price, 2) FROM warehouse_receipts ORDER BY doc_date DESC, id DESC""")


def list_refuels(conn):
    out = []
    for r in conn.execute("""SELECT r.*, v.plate, d.full_name AS driver, c.card_no, pm.name AS method_name
                             FROM refuels r JOIN vehicles v ON v.id = r.vehicle_id
                             JOIN drivers d ON d.id = r.driver_id LEFT JOIN fuel_cards c ON c.id = r.card_id
                             LEFT JOIN payment_methods pm ON pm.id = r.method_id
                             ORDER BY r.op_time DESC, r.id DESC""").fetchall():
        method = r["method_name"] or SOURCES[r["source"]]
        out.append((r["id"], disp(r["op_time"]), r["plate"], r["driver"], method, r["fuel_type"],
                    r["volume"], r["amount"], r["card_no"] or "", r["doc_no"] or ""))
    return out


def list_drains(conn):
    return [(r["id"], disp(r["op_time"]), r["plate"], r["volume"],
             "Санкционирован" if r["authorized"] else "НЕсанкционирован", r["reason"], r["basis"] or "")
            for r in conn.execute("""SELECT x.*, v.plate FROM drains x JOIN vehicles v ON v.id = x.vehicle_id
                                     ORDER BY x.op_time DESC, x.id DESC""").fetchall()]


def list_inventories(conn, kind=None):
    "Результаты инвентаризации; kind — 'tank' (баки ТС), 'warehouse' (склад) или None (все)."
    out = []
    for r in conn.execute("""SELECT i.*, v.plate FROM inventories i LEFT JOIN vehicles v ON v.id = i.vehicle_id
                             ORDER BY i.inv_date DESC, i.id DESC""").fetchall():
        if kind and r["kind"] != kind:
            continue
        out.append((r["id"], disp(r["inv_date"]), "Бак ТС" if r["kind"] == "tank" else "Склад",
                    r["plate"] or "Склад ГСМ", r["fuel_type"], r["book_qty"], r["actual_qty"], r["diff"],
                    r["comment"] or ""))
    return out


def list_waybills(conn):
    return _rows(conn, """SELECT w.id, w.number, w.wb_date, v.plate, d.full_name, w.route,
                          ROUND(w.odo_end - w.odo_start, 1), w.fuel_start, w.fuel_issued, w.fuel_end,
                          w.plan_consumption, w.fact_consumption,
                          ROUND(w.fact_consumption - w.plan_consumption, 2)
                          FROM waybills w JOIN vehicles v ON v.id = w.vehicle_id
                          JOIN drivers d ON d.id = w.driver_id ORDER BY w.wb_date DESC, w.id DESC""")


def warehouse_summary(conn):
    parts = []
    for fuel in fuel_type_names(conn):
        has = conn.execute("SELECT 1 FROM warehouse_receipts WHERE fuel_type = %s LIMIT 1", (fuel,)).fetchone()
        if has:
            stock = warehouse_stock(conn,fuel)
            if stock > 0:
                parts.append((fuel,stock))
    parts.sort(key=lambda x: x[1],reverse=True)
    formatted = [f"{fuel}: {stock:.2f} л" for fuel, stock in parts]
    return "Остатки на складе — " + ("; ".join(formatted) if formatted else "нет данных")


def choices_vehicles(conn):
    return [(f"{r['plate']} — {r['model']}", r["id"])
            for r in conn.execute("SELECT * FROM vehicles ORDER BY plate").fetchall()]


def choices_drivers(conn):
    return [(r["full_name"], r["id"]) for r in conn.execute("SELECT * FROM drivers WHERE is_active = TRUE ORDER BY full_name").fetchall()]


def choices_suppliers(conn):
    return [(r["name"], r["id"]) for r in conn.execute("SELECT * FROM suppliers WHERE is_active = TRUE ORDER BY name").fetchall()]

def choices_methods(conn):
    return [(r["name"], r["id"]) for r in conn.execute("SELECT * FROM payment_methods ORDER BY id").fetchall()]


def choices_cards(conn):
    return [(r["card_no"], r["id"]) for r in conn.execute("SELECT * FROM fuel_cards ORDER BY card_no").fetchall()]


def list_processing(conn):
    "Отчёт процессинга со статусами и отдельными строками чеков, отсутствующих в процессинге."
    records = conn.execute("""SELECT id, COALESCE(batch, ''), op_time, card_no, COALESCE(place, ''), volume, amount,
                          status, COALESCE(details, ''), matched_refuel_id
                          FROM processing_records ORDER BY op_time DESC, id DESC""").fetchall()
    rows = [tuple(disp(r[i]) for i in range(9)) for r in records]

    # Не добавляем синтетические строки до первой сверки, чтобы не выдавать все чеки за отсутствующие.
    if not records or not any(r["status"] != "Не сверено" for r in records):
        return rows

    times = [parse_datetime(r["op_time"]) if isinstance(r["op_time"], str) else r["op_time"] for r in records]
    period_start, period_end = min(times), max(times)
    matched_ids = {r["matched_refuel_id"] for r in records if r["matched_refuel_id"] is not None}
    refuels = conn.execute("""SELECT r.id, r.op_time, r.volume, r.amount, c.card_no, r.doc_no
        FROM refuels r JOIN fuel_cards c ON c.id = r.card_id
        WHERE r.source = 'card' ORDER BY r.op_time DESC, r.id DESC""").fetchall()
    for r in refuels:
        r_time = parse_datetime(r["op_time"]) if isinstance(r["op_time"], str) else r["op_time"]
        if not (period_start - timedelta(minutes=15) <= r_time <= period_end + timedelta(minutes=15)):
            continue
        if r["id"] in matched_ids:
            continue
        rows.append(("—", "—", disp(r_time), disp(r["card_no"]), "—", disp(r["volume"]), disp(r["amount"]),
                     "Чек есть, но в процессинге нет", f"Номер чека: {r['doc_no'] or 'не указан'}"))
    return rows
