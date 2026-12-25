"Настольный интерфейс АвтоГСМ-Учёт."
import tkinter as tk
from datetime import date, datetime
from tkinter import filedialog, messagebox, ttk

import reports as R
import services as S

TODAY = lambda: date.today().strftime("%d.%m.%Y")
NOW = lambda: datetime.now().strftime("%d.%m.%Y %H:%M")


#виджеты
def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.2f}"
    return str(v)


def _sort_key(v):
    try:
        return (0, float(str(v).replace(",", ".")), "")
    except ValueError:
        return (1, 0.0, str(v).lower())


class DataTable(ttk.Frame):
    "Таблица с сортировкой по столбцам и поиском по всем полям."

    def __init__(self, parent, columns=()):
        super().__init__(parent)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 4))
        ttk.Label(bar, text="Поиск:").pack(side="left")
        self.query = tk.StringVar()
        self.query.trace_add("write", lambda *_: self._render())
        ttk.Entry(bar, textvariable=self.query, width=32).pack(side="left", padx=4)
        self.count = ttk.Label(bar, text="")
        self.count.pack(side="right")
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(body, show="headings")
        ys = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(body, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self._rows = []
        self._sort = (None, False)
        self.set_columns(columns)

    def set_columns(self, columns):
        self.tree["columns"] = [str(i) for i in range(len(columns))]
        for i, name in enumerate(columns):
            self.tree.heading(str(i), text=name, command=lambda i=i: self._sort_by(i))
            self.tree.column(str(i), width=max(90, 9 * len(name)), anchor="w", stretch=True)
        self._sort = (None, False)

    def set_rows(self, rows):
        self._rows = [tuple(r) for r in rows]
        self._render()

    def selected_id(self):
        "ID (первый столбец) выбранной строки или None."
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            return int(self.tree.item(sel[0], "values")[0])
        except (ValueError, IndexError, TypeError):
            return None

    def _sort_by(self, col):
        prev, desc = self._sort
        self._sort = (col, (not desc) if prev == col else False)
        self._render()

    def _render(self):
        q = self.query.get().strip().lower()
        rows = [r for r in self._rows if not q or any(q in _fmt(c).lower() for c in r)]
        col, desc = self._sort
        if col is not None:
            rows.sort(key=lambda r: _sort_key(r[col]), reverse=desc)
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            self.tree.insert("", "end", values=[_fmt(c) for c in r])
        self.count.config(text=f"Записей: {len(rows)}")


class FormDialog(tk.Toplevel):
    "Универсальная форма ввода. fields: key, label, kind (text|choice|bool|password|readonly), choices, default."

    def __init__(self, parent, title, fields, initial=None):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        self._fields = fields
        self._vars = {}
        initial = initial or {}
        frm = ttk.Frame(self, padding=14)
        frm.pack(fill="both", expand=True)
        for row, f in enumerate(fields):
            ttk.Label(frm, text=f["label"]).grid(row=row, column=0, sticky="w", pady=3, padx=(0, 10))
            kind = f.get("kind", "text")
            init = initial.get(f["key"], f.get("default"))
            if kind == "choice":
                label = next((lab for lab, val in f["choices"] if val == init), "")
                var = tk.StringVar(value=label)
                w = ttk.Combobox(frm, textvariable=var, values=[c[0] for c in f["choices"]],
                                 state="readonly", width=38)
            elif kind == "bool":
                var = tk.BooleanVar(value=bool(init))
                w = ttk.Checkbutton(frm, variable=var)
            else:
                var = tk.StringVar(value="" if init is None else str(init))
                w = ttk.Entry(frm, textvariable=var, width=41, show="*" if kind == "password" else "",
                              state="readonly" if kind == "readonly" else "normal")
            w.grid(row=row, column=1, sticky="we", pady=3)
            self._vars[f["key"]] = var
        btns = ttk.Frame(frm)
        btns.grid(row=len(fields), column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Сохранить", command=self._ok).pack(side="left", padx=4)
        ttk.Button(btns, text="Отмена", command=self.destroy).pack(side="left")
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.wait_window(self)

    def _ok(self):
        out = {}
        for f in self._fields:
            v = self._vars[f["key"]].get()
            if f.get("kind") == "choice":
                v = {lab: val for lab, val in f["choices"]}.get(v)
            out[f["key"]] = v
        self.result = out
        self.destroy()


def form_action(title, fields_fn, service_fn, precheck=None):
    "Обработчик кнопки"
    def handler(tab):
        if precheck:
            problem = precheck(tab.app.conn)
            if problem:
                messagebox.showinfo("Нельзя продолжить", problem, parent=tab)
                return
        initial = None
        while True:
            dlg = FormDialog(tab.winfo_toplevel(), title, fields_fn(tab.app.conn), initial)
            if dlg.result is None:
                return
            if tab.call(service_fn, dlg.result) is not None:
                return
            initial = dlg.result
    return handler


def _selected(tab, what):
    rec_id = tab.table.selected_id()
    if rec_id is None:
        messagebox.showinfo("Выбор записи", f"Выберите {what} в таблице.", parent=tab)
    return rec_id


def row_form_action(title, fields_fn, service_fn, what):
    "Форма для выбранной в таблице строки."
    def handler(tab):
        rec_id = _selected(tab, what)
        if rec_id is None:
            return
        initial = None
        while True:
            dlg = FormDialog(tab.winfo_toplevel(), title, fields_fn(tab.app.conn, rec_id), initial)
            if dlg.result is None:
                return
            if tab.call(service_fn, dict(dlg.result, id=rec_id)) is not None:
                return
            initial = dlg.result
    return handler


def delete_action(service_fn, what):
    "Кнопка удаления выбранной в таблице записи"
    def handler(tab):
        rec_id = _selected(tab, what)
        if rec_id is None:
            return
        if not messagebox.askyesno("Подтверждение", f"Удалить выбранную запись (ID {rec_id})? Действие необратимо.",
                                   parent=tab):
            return
        tab.call(service_fn, {"id": rec_id})
    return handler


class ListTab(ttk.Frame):
    def __init__(self, app, parent, columns, loader, actions=(), header=None):
        super().__init__(parent, padding=8)
        self.app, self.loader, self.header = app, loader, header
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        self.header_label = ttk.Label(top, text="", font=("TkDefaultFont", 10, "bold"))
        self.header_label.pack(side="left")
        for text, perm, handler in actions:
            btn = ttk.Button(top, text=text, command=lambda h=handler: h(self))
            btn.pack(side="right", padx=3)
            if perm and not S.can(app.user, perm):
                btn.state(["disabled"])
        self.table = DataTable(self, columns)
        self.table.pack(fill="both", expand=True)
        self.reload()

    def reload(self):
        self.table.set_rows(self.loader(self.app.conn))
        if self.header:
            self.header_label.config(text=self.header(self.app.conn))

    def call(self, func, data, show_success=True):
        "Выполняет сервис; ошибки показывает пользователю"
        try:
            res = func(self.app.conn, self.app.user, data)
        except S.AppError as e:
            messagebox.showerror("Ошибка", str(e), parent=self)
            return None
        except self.app.conn.Error as e:
            messagebox.showerror("Ошибка базы данных", str(e), parent=self)
            return None
        self.app.refresh_all()
        if show_success and getattr(res, "message", ""):
            messagebox.showinfo("Готово", res.message, parent=self)
        if getattr(res, "warnings", None):
            messagebox.showwarning("Внимание", "\n\n".join(res.warnings), parent=self)
        return res


#формы
def _choice(items, empty=False):
    return ([("— не выбрано —", None)] if empty else []) + list(items)


def FUELS(conn):
    "Виды топлива для выпадающих списков: только активные."
    return [(name, name) for _, name in S.list_fuel_types(conn)]


def f_vehicle(conn):
    return [dict(key="plate", label="Гос. номер"), dict(key="model", label="Модель"),
            dict(key="fuel_type", label="Вид топлива", kind="choice", choices=FUELS(conn)),
            dict(key="tank_capacity", label="Ёмкость бака, л"),
            dict(key="norm_per_100km", label="Норма, л/100 км")]


def f_driver(conn):
    return [dict(key="full_name", label="ФИО"), dict(key="license_no", label="Номер в/у")]


def f_card(conn):
    return [dict(key="card_no", label="Номер карты")]


def f_processing_record(conn):
    return [dict(key="batch", label="Название / номер отчёта процессингового центра"),
            dict(key="op_time", label="Дата и время операции (ДД.ММ.ГГГГ ЧЧ:ММ)", default=NOW()),
            dict(key="card_no", label="Номер топливной карты"),
            dict(key="place", label="АЗС / место заправки"),
            dict(key="volume", label="Объём по отчёту, л"),
            dict(key="amount", label="Сумма по отчёту, руб"),
            dict(key="details", label="Комментарий (необязательно)")]


def f_user(conn):
    return [dict(key="login", label="Логин"), dict(key="full_name", label="ФИО"),
            dict(key="role", label="Роль", kind="choice", choices=[(t, k) for k, t in S.ROLE_TITLES.items()]),
            dict(key="password", label="Пароль (от 6 символов)", kind="password")]


def f_reset_password(conn, rec_id):
    return [dict(key="password", label="Новый пароль (от 6 символов)", kind="password")]


def f_change_password(conn):
    return [dict(key="old", label="Текущий пароль", kind="password"),
            dict(key="new", label="Новый пароль (от 6 символов)", kind="password"),
            dict(key="repeat", label="Повторите новый пароль", kind="password")]


def f_supplier(conn):
    return [dict(key="name", label="Наименование поставщика")]


def f_method(conn):
    return [dict(key="name", label="Название способа оплаты")]


def f_receipt(conn):
    return [dict(key="doc_date", label="Дата (ДД.ММ.ГГГГ)", default=TODAY()),
            dict(key="doc_no", label="Номер накладной (присваивается автоматически)", kind="readonly",
                 default=S.next_receipt_no(conn)),
            dict(key="supplier_id", label="Поставщик", kind="choice", choices=S.choices_suppliers(conn)),
            dict(key="fuel_type", label="Вид топлива", kind="choice", choices=FUELS(conn)),
            dict(key="volume", label="Объём, л"), dict(key="price", label="Цена за литр, руб")]


def f_refuel_paid(conn):
    return [dict(key="op_time", label="Дата и время (ДД.ММ.ГГГГ ЧЧ:ММ)", default=NOW()),
            dict(key="method_id", label="Способ оплаты", kind="choice", choices=S.choices_methods(conn)),
            dict(key="vehicle_id", label="Транспортное средство", kind="choice", choices=S.choices_vehicles(conn)),
            dict(key="driver_id", label="Водитель", kind="choice", choices=S.choices_drivers(conn)),
            dict(key="volume", label="Объём, л"), dict(key="amount", label="Сумма по чеку, руб"),
            dict(key="card_id", label="Топливная карта (для типа «Топливная карта»)", kind="choice",
                 choices=_choice(S.choices_cards(conn), True)),
            dict(key="doc_no", label="Номер чека / талона")]


def f_refuel_warehouse(conn):
    return [dict(key="op_time", label="Дата и время (ДД.ММ.ГГГГ ЧЧ:ММ)", default=NOW()),
            dict(key="vehicle_id", label="Транспортное средство", kind="choice", choices=S.choices_vehicles(conn)),
            dict(key="driver_id", label="Водитель", kind="choice", choices=S.choices_drivers(conn)),
            dict(key="volume", label="Объём, л"),
            dict(key="doc_no", label="Номер документа отпуска (автоматически)", kind="readonly", default=S.next_issue_no(conn))]


def refuel_from_warehouse(conn, user, d):
    return S.add_refuel(conn, user, dict(d, source="warehouse"))


def f_drain(conn):
    return [dict(key="op_time", label="Дата и время (ДД.ММ.ГГГГ ЧЧ:ММ)", default=NOW()),
            dict(key="vehicle_id", label="Транспортное средство", kind="choice", choices=S.choices_vehicles(conn)),
            dict(key="volume", label="Объём, л"),
            dict(key="authorized", label="Слив санкционирован", kind="bool"),
            dict(key="reason", label="Причина"), dict(key="basis", label="Основание (обязательно для санкционированного)")]


def f_inventory_warehouse(conn):
    return [dict(key="inv_date", label="Дата (ДД.ММ.ГГГГ)", default=TODAY()),
            dict(key="fuel_type", label="Вид топлива", kind="choice", choices=FUELS(conn)),
            dict(key="actual", label="Фактический остаток на складе, л"), dict(key="comment", label="Комментарий")]


def f_inventory_tank(conn):
    return [dict(key="inv_date", label="Дата (ДД.ММ.ГГГГ)", default=TODAY()),
            dict(key="vehicle_id", label="Транспортное средство", kind="choice", choices=S.choices_vehicles(conn)),
            dict(key="actual", label="Фактический остаток в баке, л"), dict(key="comment", label="Комментарий")]


def inventory_warehouse(conn, user, d):
    return S.add_inventory(conn, user, dict(d, kind="warehouse"))


def inventory_tank(conn, user, d):
    return S.add_inventory(conn, user, dict(d, kind="tank"))


def f_waybill(conn):
    return [dict(key="number", label="Номер путевого листа (автоматически)", kind="readonly", default=S.next_waybill_no(conn)),
            dict(key="wb_date", label="Дата (ДД.ММ.ГГГГ)", default=TODAY()),
            dict(key="vehicle_id", label="Транспортное средство", kind="choice", choices=S.choices_vehicles(conn)),
            dict(key="driver_id", label="Водитель", kind="choice", choices=S.choices_drivers(conn)),
            dict(key="route", label="Маршрут"),
            dict(key="odo_start", label="Одометр при выезде, км"), dict(key="odo_end", label="Одометр при возвращении, км"),
            dict(key="fuel_start", label="Остаток при выезде, л"), dict(key="fuel_issued", label="Выдано топлива, л", default="0"),
            dict(key="fuel_end", label="Остаток при возвращении, л"),
            dict(key="season_coef", label="Поправочный коэффициент к норме", default="1")]


def f_norm(conn, rec_id):
    row = conn.execute("SELECT plate, norm_per_100km FROM vehicles WHERE id = %s", (rec_id,)).fetchone()
    return [dict(key="norm", label=f"Норма расхода ТС {row['plate']}, л/100 км", default=f"{row['norm_per_100km']:.2f}")]


def need_suppliers(conn):
    return None if S.choices_suppliers(conn) else "Список поставщиков пуст. Сначала добавьте поставщика на вкладке «Поставщики»."


def need_methods(conn):
    return None if S.choices_methods(conn) else "Список способов оплаты пуст. Сначала добавьте способ оплаты на вкладке «Способы оплаты»."


#вкладки
def tab_vehicles(app, p):
    return ListTab(app, p, ["ID", "Гос. номер", "Модель", "Топливо", "Ёмкость, л", "Норма, л/100 км",
                            "Расчётный остаток, л"], lambda conn: [r[:6] + r[7:] for r in S.list_vehicles(conn)],
                   [("Добавить ТС", "vehicle.edit", form_action("Новое транспортное средство", f_vehicle, S.add_vehicle))])


def tab_drivers(app, p):
    return ListTab(app, p, ["ID", "ФИО", "Номер в/у"], S.list_drivers,
                   [("Убрать водителя", "driver.edit", delete_action(S.delete_driver, "водителя")),
                    ("Добавить водителя", "driver.edit", form_action("Новый водитель", f_driver, S.add_driver))])


def tab_cards(app, p):
    return ListTab(app, p, ["ID", "Номер карты"], S.list_cards,
                   [("Добавить карту", "card.edit", form_action("Новая топливная карта", f_card, S.add_card))])


def tab_users(app, p):
    return ListTab(app, p, ["ID", "Логин", "ФИО", "Роль"], S.list_users,
                   [("Удалить", "users.manage", delete_action(S.delete_user, "пользователя")),
                    ("Сбросить пароль", "users.manage",
                     row_form_action("Новый пароль пользователя", f_reset_password, S.reset_password, "пользователя")),
                    ("Добавить пользователя", "users.manage", form_action("Новый пользователь", f_user, S.create_user))])


def tab_suppliers(app, p):
    return ListTab(app, p, ["ID", "Поставщик"], S.list_suppliers,
                   [("Убрать поставщика", "supplier.edit",
                     delete_action(S.delete_supplier, "поставщика")),
                    ("Добавить поставщика", "supplier.edit",
                     form_action("Новый поставщик", f_supplier, S.add_supplier))])

def f_fuel_type(conn):
    return [dict(key="name", label="Название вида топлива")]

def tab_fuel_types(app, p):
    """Справочник видов топлива: показываются только активные."""
    return ListTab(app, p, ["ID", "Вид топлива"],
                   lambda conn: [(id_, name) for id_, name in S.list_fuel_types(conn, active_only=True)],
                   [("Убрать вид топлива", "fuel_type.edit",
                     delete_action(S.delete_fuel_type, "вид топлива")),
                    ("Добавить вид топлива", "fuel_type.edit",
                     form_action("Новый вид топлива", f_fuel_type, S.add_fuel_type))])

def tab_methods(app, p):
    return ListTab(app, p, ["ID", "Способ оплаты"], S.list_payment_methods,
                   [("Добавить способ оплаты", "method.edit", form_action("Новый способ оплаты", f_method, S.add_payment_method))])


def tab_warehouse(app, p):
    return ListTab(app, p, ["ID", "Дата", "Накладная", "Поставщик", "Топливо", "Объём, л", "Цена, руб/л", "Сумма, руб"],
                   S.list_receipts, [("Принять топливо на склад", "receipt.add",
                                      form_action("Поступление топлива на склад", f_receipt, S.add_receipt, need_suppliers))],
                   header=S.warehouse_summary)

def tab_warehouse_readonly(app, p):
    "Склад ГСМ для бухгалтера: просмотр остатков и истории поступлений без возможности редактирования."
    return ListTab(app, p, ["ID", "Дата", "Накладная", "Поставщик", "Топливо", "Объём, л", "Цена, руб/л", "Сумма, руб"],
                   S.list_receipts, (), header=S.warehouse_summary)

REFUEL_COLUMNS = ["ID", "Дата и время", "ТС", "Водитель", "Способ", "Топливо", "Объём, л", "Сумма, руб", "Карта", "Документ"]


def tab_refuels_warehouse(app, p):
    return ListTab(app, p, REFUEL_COLUMNS, S.list_refuels,
                   [("Отпустить топливо со склада", "refuel.warehouse",
                     form_action("Заправка со склада", f_refuel_warehouse, refuel_from_warehouse))])


def tab_refuels_view(app, p):
    return ListTab(app, p, REFUEL_COLUMNS, S.list_refuels)


def tab_refuels_paid(app, p):
    return ListTab(app, p, REFUEL_COLUMNS, S.list_refuels,
                   [("Зарегистрировать заправку", ("refuel.cash", "refuel.card", "refuel.coupon", "refuel.other"),
                     form_action("Заправка ГСМ", f_refuel_paid, S.add_refuel, need_methods))],
                   header=lambda conn: "Заправки (чеки водителей)")


def tab_drains(app, p):
    return ListTab(app, p, ["ID", "Дата и время", "ТС", "Объём, л", "Тип", "Причина", "Основание"], S.list_drains,
                   [("Зарегистрировать слив", "drain.add", form_action("Слив топлива", f_drain, S.add_drain))])


INVENTORY_COLUMNS = ["ID", "Дата", "Объект", "ТС / склад", "Топливо", "Учётный остаток, л", "Фактический остаток, л",
                     "Расхождение, л", "Комментарий"]


def tab_inventory_warehouse(app, p):
    return ListTab(app, p, INVENTORY_COLUMNS, lambda conn: S.list_inventories(conn, "warehouse"),
                   [("Провести инвентаризацию склада", "inventory.warehouse",
                     form_action("Инвентаризация склада", f_inventory_warehouse, inventory_warehouse))])


def tab_inventory_tank(app, p):
    return ListTab(app, p, INVENTORY_COLUMNS, lambda conn: S.list_inventories(conn, "tank"),
                   [("Провести инвентаризацию бака", "inventory.tank",
                     form_action("Инвентаризация бака ТС", f_inventory_tank, inventory_tank))])


def tab_waybills(app, p):
    return ListTab(app, p, ["ID", "№", "Дата", "ТС", "Водитель", "Маршрут", "Пробег, км", "Остаток при выезде, л",
                            "Выдано, л", "Остаток при возвращении, л", "План, л", "Факт, л", "Откл., л"],
                   S.list_waybills, [("Оформить путевой лист", "waybill.add",
                                      form_action("Путевой лист", f_waybill, S.add_waybill))])


def tab_norms(app, p):
    return ListTab(app, p, ["ID", "Гос. номер", "Модель", "Топливо", "Ёмкость, л", "Норма, л/100 км",
                            "Расчётный остаток, л"], lambda conn: [r[:6] + r[7:] for r in S.list_vehicles(conn)],
                   [("Изменить норму расхода", "norm.edit",
                     row_form_action("Норма расхода", f_norm, S.set_vehicle_norm, "транспортное средство"))],
                   header=lambda conn: "Нормы расхода топлива (действуют для новых путевых листов)")



def processing_import_action(tab):
    path = filedialog.askopenfilename(parent=tab, title="Выберите отчёт процессингового центра",
                                      filetypes=[("Таблицы Excel и CSV", "*.xlsx *.xls *.xlsm *.xlsb *.xltx *.xltm *.csv *.txt"),
                                                 ("Excel .xlsx", "*.xlsx"), ("Excel .xls", "*.xls"),
                                                 ("Excel .xlsm", "*.xlsm"), ("Excel .xlsb", "*.xlsb"),
                                                 ("CSV", "*.csv"), ("Все файлы", "*.*")])
    if not path:
        return
    # После выбора файла импорт выполняется без информационных окон;
    # ошибки по-прежнему показываются через ListTab.call.
    tab.call(S.import_processing_csv, {"path": path}, show_success=False)


def processing_reconcile_action(tab):
    if not messagebox.askyesno("Сверка с чеками",
                               "Сопоставить записи процессинговых центров со всеми зарегистрированными заправками по картам?",
                               parent=tab):
        return
    tab.call(S.reconcile_processing, {})


def tab_processing_report(app, p):
    "Добавление строк отчётов процессинга и сверка с чеками на той же странице, что и заправки."
    return ListTab(app, p, ["ID", "Отчёт", "Дата и время", "Карта", "АЗС", "Объём, л", "Сумма, руб", "Статус", "Комментарий"],
                   S.list_processing,
                   [("Сверить с чеками", "processing.manage", processing_reconcile_action),
                    ("Загрузить отчёт", "processing.manage", processing_import_action)],
                   header=lambda conn: "Отчёты процессинговых центров — загрузите отчёт, затем выполните сверку с чеками")


class SplitTab(ttk.Frame):
    "Заправки и отчёты процессинговых центров на одном экране."
    def __init__(self, app, parent, builders):
        super().__init__(parent)
        pane = ttk.PanedWindow(self, orient="vertical")
        pane.pack(fill="both", expand=True)
        self.parts = []
        for build in builders:
            part = build(app, pane)
            pane.add(part, weight=1)
            self.parts.append(part)

    def reload(self):
        for part in self.parts:
            part.reload()


def tab_refuels_processing(app, p):
    return SplitTab(app, p, [tab_refuels_paid, tab_processing_report])


class ReportsTab(ttk.Frame):
    def __init__(self, app, parent, keys=None, autobuild=False):
        super().__init__(parent, padding=8)
        self.app, self.report = app, None
        self.reports = [r for r in R.REPORTS if not keys or r[0] in keys]
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        self.kind = tk.StringVar(value=self.reports[0][1])
        ttk.Combobox(top, textvariable=self.kind, values=[r[1] for r in self.reports], state="readonly",
                     width=46).pack(side="left")
        ttk.Label(top, text="  с").pack(side="left")
        self.d_from = tk.StringVar(value=date.today().replace(day=1).strftime("%d.%m.%Y"))
        ttk.Entry(top, textvariable=self.d_from, width=11).pack(side="left", padx=3)
        ttk.Label(top, text="по").pack(side="left")
        self.d_to = tk.StringVar(value=TODAY())
        ttk.Entry(top, textvariable=self.d_to, width=11).pack(side="left", padx=3)
        ttk.Button(top, text="Сформировать", command=self.build).pack(side="left", padx=8)
        self.note = ttk.Label(self, text="", wraplength=1000, foreground="#555")
        self.note.pack(fill="x", pady=(0, 4))
        self.table = DataTable(self)
        self.table.pack(fill="both", expand=True)
        if autobuild:
            self.build()

    def build(self):
        func = next(f for _, title, f in self.reports if title == self.kind.get())
        try:
            self.report = func(self.app.conn, self.d_from.get(), self.d_to.get())
        except S.AppError as e:
            messagebox.showerror("Ошибка", str(e), parent=self)
            return
        self.table.set_columns(self.report.columns)
        self.table.set_rows(self.report.rows)
        self.note.config(text=self.report.note)

    def reload(self):
        if self.report is not None:
            self.build()


REPORT_KEYS_BY_ROLE = {
    # Кладовщику нужны движение и контроль складских остатков, но не расчёты по путевым листам.
    "storekeeper": ("movement", "inventories_warehouse"),
    # Диспетчеру — расход по ТС, путевые листы, сливы, инвентаризация баков и заправки.
    "dispatcher": ("vehicles", "waybills", "drains", "inventories_tank", "refuels"),
    # Бухгалтеру — заправки, сверка процессинга с чеками, путевые листы и движение топлива.
    "accountant": ("refuels", "compare", "waybills", "movement"),
    # Администратор видит все операционные отчёты для поддержки и контроля системы.
    "admin": ("movement", "vehicles", "refuels", "compare", "waybills", "drains", "inventories"),
    "manager": ("movement", "vehicles", "refuels", "compare", "waybills", "drains", "inventories"),
}


def tab_reports(app, p):
    return ReportsTab(app, p, keys=REPORT_KEYS_BY_ROLE.get(app.user.get("role"), ()))


def tab_losses(app, p):
    return ReportsTab(app, p, keys=("losses",), autobuild=True)


ROLE_TABS = {  # вкладки каждой роли в порядке показа; первая открывается после входа
    "storekeeper": [("Склад ГСМ", tab_warehouse), ("Виды топлива", tab_fuel_types), ("Поставщики", tab_suppliers), ("Заправки", tab_refuels_warehouse),
                    ("Инвентаризация склада", tab_inventory_warehouse), ("Отчёты", tab_reports)],
    "dispatcher": [("Путевые листы", tab_waybills), ("Транспорт", tab_vehicles), ("Водители", tab_drivers),
                   ("Сливы", tab_drains), ("Инвентаризация баков", tab_inventory_tank), ("Заправки", tab_refuels_view),
                   ("Отчёты", tab_reports)],
    "accountant": [("Склад ГСМ", tab_warehouse_readonly),("Заправки и отчёты процессинговых центров", tab_refuels_processing), ("Топливные карты", tab_cards), ("Типы оплаты", tab_methods),
                   ("Путевые листы", tab_waybills), ("Отчёты", tab_reports)],
    "manager": [("Отчёты", tab_reports)],
    "admin": [("Пользователи", tab_users), ("Отчёты", tab_reports)],
}


#приложение
class App:
    def __init__(self, conn):
        self.conn, self.user, self.tabs = conn, None, []
        self.root = tk.Tk()
        self.root.title("АвтоГСМ-Учёт")
        self.root.geometry("1200x720")
        self.root.minsize(900, 540)
        self.show_login()

    def run(self):
        self.root.mainloop()

    def _clear(self):
        for w in self.root.winfo_children():
            w.destroy()
        self.tabs = []

    def show_login(self):
        self._clear()
        self.user = None
        box = ttk.Frame(self.root, padding=24)
        box.place(relx=0.5, rely=0.4, anchor="center")
        ttk.Label(box, text="АвтоГСМ-Учёт", font=("TkDefaultFont", 18, "bold")).grid(row=0, column=0, columnspan=2, pady=(0, 4))
        ttk.Label(box, text="Учёт горюче-смазочных материалов на автобазе").grid(row=1, column=0, columnspan=2, pady=(0, 14))
        self.login_var, self.pwd_var = tk.StringVar(), tk.StringVar()
        ttk.Label(box, text="Логин").grid(row=2, column=0, sticky="w", pady=4)
        entry = ttk.Entry(box, textvariable=self.login_var, width=26)
        entry.grid(row=2, column=1, pady=4)
        ttk.Label(box, text="Пароль").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(box, textvariable=self.pwd_var, show="*", width=26).grid(row=3, column=1, pady=4)
        ttk.Button(box, text="Войти", command=self.do_login).grid(row=4, column=0, columnspan=2, pady=(12, 0), sticky="we")
        self.root.bind("<Return>", lambda e: self.do_login())
        entry.focus_set()

    def do_login(self):
        user = S.authenticate(self.conn, self.login_var.get(), self.pwd_var.get())
        if user is None:
            messagebox.showerror("Вход", "Неверный логин или пароль")
            return
        self.user = user
        self.root.unbind("<Return>")
        self.build_main()

    def build_main(self):
        self._clear()
        head = ttk.Frame(self.root, padding=(10, 6))
        head.pack(fill="x")
        ttk.Label(head, text="АвтоГСМ-Учёт", font=("TkDefaultFont", 12, "bold")).pack(side="left")
        ttk.Button(head, text="Выйти", command=self.show_login).pack(side="right")
        ttk.Button(head, text="Сменить пароль", command=self.change_password).pack(side="right", padx=6)
        ttk.Label(head, text=f"{self.user['full_name']} · {S.ROLE_TITLES[self.user['role']]}").pack(side="right", padx=12)
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        for title, factory in ROLE_TABS[self.user["role"]]:
            tab = factory(self, nb)
            nb.add(tab, text=title)
            self.tabs.append(tab)

    def change_password(self):
        "Смена собственного пароля (доступна любому вошедшему пользователю)."
        while True:
            dlg = FormDialog(self.root, "Смена пароля", f_change_password(self.conn))
            if dlg.result is None:
                return
            try:
                res = S.change_password(self.conn, self.user, dlg.result)
            except S.AppError as e:
                messagebox.showerror("Ошибка", str(e), parent=self.root)
                continue                      # форма открывается заново; пароли не сохраняются на экране
            except self.conn.Error as e:
                messagebox.showerror("Ошибка базы данных", str(e), parent=self.root)
                return
            messagebox.showinfo("Пароль", res.message, parent=self.root)
            return

    def refresh_all(self):
        for t in self.tabs:
            t.reload()
