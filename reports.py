"Отчётные формы: формирование данных для просмотра на экране."
from __future__ import annotations

from dataclasses import dataclass

import services as S


@dataclass
class Report:
    title: str
    columns: list
    rows: list
    note: str = ""


def _period(d1, d2):
    a = S.parse_date(d1, "Начало периода")
    b = S.parse_date(d2, "Конец периода")
    if a > b:
        raise S.ValidationError("Начало периода позже его конца")
    return a, b


def _sum(conn, sql, params):
    return round(conn.execute(sql, params).fetchone()[0] or 0.0, 2)


def _bounds(a, b):
    "Границы периода [a; b] включительно для столбцов TIMESTAMP: [00:00 дня a; 00:00 дня b+1)."
    return S.day_start(a), S.day_start(S.next_day(b))


def _vehicle_figures(conn, vid, a, b):
    t1, t2 = _bounds(a, b)
    return {
        "start": S.tank_balance(conn, vid, a),
        "end": S.tank_balance(conn, vid, S.next_day(b)),
        "refueled": _sum(conn, "SELECT SUM(volume) FROM refuels WHERE vehicle_id = %s "
                               "AND op_time >= %s AND op_time < %s", (vid, t1, t2)),
        "drained": _sum(conn, "SELECT SUM(volume) FROM drains WHERE vehicle_id = %s "
                              "AND op_time >= %s AND op_time < %s", (vid, t1, t2)),
        "consumed": _sum(conn, "SELECT SUM(fact_consumption) FROM waybills WHERE vehicle_id = %s "
                               "AND wb_date BETWEEN %s AND %s", (vid, a, b)),
        "adj": _sum(conn, "SELECT SUM(diff) FROM inventories WHERE vehicle_id = %s AND kind = 'tank' "
                          "AND inv_date BETWEEN %s AND %s", (vid, a, b)),
    }


def report_movement(conn, d1, d2):
    "Ведомость движения ГСМ: склад и баки ТС в разрезе видов топлива."
    a, b = _period(d1, d2)
    t1, t2 = _bounds(a, b)
    rows = []
    for fuel in S.fuel_type_names(conn):
        start, end = S.warehouse_stock(conn, fuel, a), S.warehouse_stock(conn, fuel, S.next_day(b))
        rec = _sum(conn, "SELECT SUM(volume) FROM warehouse_receipts WHERE fuel_type = %s "
                         "AND doc_date BETWEEN %s AND %s", (fuel, a, b))
        out = _sum(conn, "SELECT SUM(volume) FROM refuels WHERE source = 'warehouse' AND fuel_type = %s "
                         "AND op_time >= %s AND op_time < %s", (fuel, t1, t2))
        adj = _sum(conn, "SELECT SUM(diff) FROM inventories WHERE kind = 'warehouse' AND fuel_type = %s "
                         "AND inv_date BETWEEN %s AND %s", (fuel, a, b))
        if any(abs(x) > 1e-9 for x in (start, end, rec, out, adj)):
            rows.append(("Склад ГСМ", fuel, start, rec, out, adj, end))
    for fuel in S.fuel_type_names(conn):
        tot = dict.fromkeys(("start", "end", "refueled", "drained", "consumed", "adj"), 0.0)
        for v in conn.execute("SELECT id FROM vehicles WHERE fuel_type = %s", (fuel,)).fetchall():
            for k, val in _vehicle_figures(conn, v["id"], a, b).items():
                tot[k] += val
        if any(abs(x) > 1e-9 for x in tot.values()):
            rows.append(("Баки ТС (весь парк)", fuel, round(tot["start"], 2), round(tot["refueled"], 2),
                         round(tot["drained"] + tot["consumed"], 2), round(tot["adj"], 2), round(tot["end"], 2)))
    return Report("Ведомость движения ГСМ",
                  ["Объект", "Топливо", "Остаток на начало, л", "Приход, л", "Расход, л",
                   "Корректировка (инвентаризация), л", "Остаток на конец, л"], rows,
                  "Склад: приход — поступления от поставщиков, расход — отпуск в баки. "
                  "Баки ТС: приход — заправки всех способов, расход — списание по путевым листам и сливы.")


def report_vehicles(conn, d1, d2):
    "Ведомость прихода-расхода ГСМ на транспортные средства."
    a, b = _period(d1, d2)
    rows, tot = [], [0.0] * 6
    for v in conn.execute("SELECT * FROM vehicles ORDER BY plate"):
        f = _vehicle_figures(conn, v["id"], a, b)
        vals = [f["start"], f["refueled"], f["drained"], f["consumed"], f["adj"], f["end"]]
        rows.append((v["plate"], v["model"], v["fuel_type"], *vals))
        tot = [t + x for t, x in zip(tot, vals)]
    if rows:
        rows.append(("ИТОГО", "", "", *[round(t, 2) for t in tot]))
    return Report("Ведомость прихода-расхода ГСМ на транспортные средства",
                  ["Гос. номер", "Модель", "Топливо", "Остаток на начало, л", "Заправлено, л", "Слито, л",
                   "Израсходовано по путевым, л", "Корректировка (инвентаризация), л", "Остаток на конец, л"], rows)


def report_refuels(conn, d1, d2):
    "Документ «Заправки ГСМ»."
    a, b = _period(d1, d2)
    lo, hi = a.isoformat(), b.isoformat()
    rows = [tuple(r) for r in S.list_refuels(conn) if lo <= r[1][:10] <= hi]
    rows.sort(key=lambda r: r[1])
    if rows:
        rows.append(("", "ИТОГО", "", "", "", "", round(sum(r[6] for r in rows), 2),
                     round(sum(r[7] for r in rows), 2), "", ""))
    return Report("Заправки ГСМ",
                  ["№", "Дата и время", "ТС", "Водитель", "Способ", "Топливо", "Объём, л", "Сумма, руб",
                   "Карта", "Документ"], rows)


def report_card_compare(conn, d1, d2):
    "Отчёт о сопоставлении данных процессинговых центров и заправок по картам."
    a, b = _period(d1, d2)
    t1, t2 = _bounds(a, b)
    rows, matched = [], set()
    q = """SELECT p.*, r.volume AS r_vol, r.amount AS r_amt, v.plate FROM processing_records p
           LEFT JOIN refuels r ON r.id = p.matched_refuel_id LEFT JOIN vehicles v ON v.id = r.vehicle_id
           WHERE p.op_time >= %s AND p.op_time < %s ORDER BY p.op_time"""
    for p in conn.execute(q, (t1, t2)).fetchall():
        if p["matched_refuel_id"]:
            matched.add(p["matched_refuel_id"])
        dv = round(float(p["volume"] - p["r_vol"]), 2) if p["r_vol"] is not None else None
        da = round(float(p["amount"] - p["r_amt"]), 2) if p["r_amt"] is not None else None
        rows.append((S.disp(p["op_time"]), p["card_no"], p["plate"], p["volume"], p["r_vol"], dv,
                     p["amount"], p["r_amt"], da, p["status"]))
    q2 = """SELECT r.id, r.op_time, r.volume, r.amount, c.card_no, v.plate FROM refuels r
            JOIN fuel_cards c ON c.id=r.card_id JOIN vehicles v ON v.id=r.vehicle_id
            WHERE r.source = 'card' AND r.op_time >= %s AND r.op_time < %s"""
    for r in conn.execute(q2, (t1, t2)).fetchall():
        if r["id"] not in matched:
            rows.append((S.disp(r["op_time"]), r["card_no"], r["plate"], None, r["volume"], None,
                         None, r["amount"], None, "Нет в отчёте процессинга"))
    rows.sort(key=lambda x: x[0])
    return Report("Отчёт процессинговых центров",
                  ["Дата и время", "Карта", "ТС", "Объём (процессинг), л", "Объём (заправка), л", "Δ объём, л",
                   "Сумма (процессинг), руб", "Сумма (заправка), руб", "Δ сумма, руб", "Статус"], rows,
                  "")

def report_waybills(conn, d1, d2):
    "Сопоставление нормативного и фактического расхода по путевым листам."
    a, b = _period(d1, d2)
    rows = []
    for r in conn.execute("""SELECT w.*, v.plate, d.full_name FROM waybills w
                             JOIN vehicles v ON v.id=w.vehicle_id JOIN drivers d ON d.id=w.driver_id
                             WHERE w.wb_date BETWEEN %s AND %s ORDER BY w.wb_date, w.number""",
                          (a, b)).fetchall():
        dev = round(r["fact_consumption"] - r["plan_consumption"], 2)
        verdict = "Перерасход" if dev > S.TOL_VOLUME else "Экономия" if dev < -S.TOL_VOLUME else "По норме"
        rows.append((r["number"], S.disp(r["wb_date"]), r["plate"], r["full_name"], round(r["odo_end"] - r["odo_start"], 1),
                     r["plan_consumption"], r["fact_consumption"], dev, verdict))
    if rows:
        rows.append(("ИТОГО", "", "", "", round(sum(r[4] for r in rows), 1), round(sum(r[5] for r in rows), 2),
                     round(sum(r[6] for r in rows), 2), round(sum(r[7] for r in rows), 2), ""))
    return Report("Путевые листы: норма и факт",
                  ["№ путевого листа", "Дата", "ТС", "Водитель", "Пробег, км", "План, л", "Факт, л",
                   "Отклонение, л", "Результат"], rows)


def report_drains(conn, d1, d2):
    a, b = _period(d1, d2)
    lo, hi = a.isoformat(), b.isoformat()
    rows = [tuple(r) for r in S.list_drains(conn) if lo <= r[1][:10] <= hi]
    rows.sort(key=lambda r: r[1])
    if rows:
        rows.append(("", "ИТОГО", "", round(sum(r[3] for r in rows), 2), "", "", ""))
    return Report("Сливы топлива", ["№", "Дата и время", "ТС", "Объём, л", "Тип", "Причина", "Основание"], rows)


def _report_inventories(conn, d1, d2, kind=None, title="Результаты инвентаризации"):
    a, b = _period(d1, d2)
    lo, hi = a.isoformat(), b.isoformat()
    rows = []
    for r in S.list_inventories(conn, kind):
        if lo <= r[1] <= hi:
            concl = "Недостача" if r[7] < -S.TOL_VOLUME else "Излишек" if r[7] > S.TOL_VOLUME else "Совпадает"
            rows.append((r[1], r[2], r[3], r[4], r[5], r[6], r[7], concl, r[8]))
    rows.sort(key=lambda r: r[0])
    return Report(title,
                  ["Дата", "Объект", "ТС / склад", "Топливо", "Учётный остаток, л", "Фактический остаток, л",
                   "Расхождение, л", "Вывод", "Комментарий"], rows)


def report_inventories(conn, d1, d2):
    return _report_inventories(conn, d1, d2)


def report_inventories_warehouse(conn, d1, d2):
    return _report_inventories(conn, d1, d2, "warehouse", "Инвентаризация склада")


def report_inventories_tank(conn, d1, d2):
    return _report_inventories(conn, d1, d2, "tank", "Инвентаризация баков ТС")


REPORTS = [
    ("movement", "Ведомость движения ГСМ", report_movement),
    ("vehicles", "Ведомость прихода-расхода ГСМ на ТС", report_vehicles),
    ("refuels", "Заправки ГСМ", report_refuels),
    ("compare", "Отчёт процессинговых центров", report_card_compare),
    ("waybills", "Путевые листы: норма и факт", report_waybills),
    ("drains", "Сливы топлива", report_drains),
    ("inventories", "Результаты инвентаризации (все объекты)", report_inventories),
    ("inventories_warehouse", "Инвентаризация склада", report_inventories_warehouse),
    ("inventories_tank", "Инвентаризация баков ТС", report_inventories_tank),
]
