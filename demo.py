"демонстрационный набор данных"
import services as S

SYS = S.SYSTEM_USER

USERS = [
    ("admin", "Попов М. А.", "admin"),
    ("storekeeper", "Иванов И. И.", "storekeeper"),
    ("dispatcher", "Петрова А. С.", "dispatcher"),
    ("accountant", "Сидорова Н. В.", "accountant"),
    ("manager", "Смирнов А. А.", "manager"),
]


def seed_admin_only(conn):
    S.create_user(conn, SYS, dict(login="admin", full_name="Администратор системы",
                                  role="admin", password="admin123"))


def seed(conn):
    "Создаёт пользователей (пароль = логин + «123») и сценарий для демонстрации"
    for login, name, role in USERS:
        S.create_user(conn, SYS, dict(login=login, full_name=name, role=role, password=login + "123"))

    v1 = S.add_vehicle(conn, SYS, dict(plate="А123ВС43", model="ГАЗель Next", fuel_type="ДТ",
                                       tank_capacity=70, norm_per_100km=12.5, initial_fuel=20)).id
    v2 = S.add_vehicle(conn, SYS, dict(plate="В456КМ43", model="КАМАЗ-5320", fuel_type="ДТ",
                                       tank_capacity=250, norm_per_100km=32, initial_fuel=60)).id
    v3 = S.add_vehicle(conn, SYS, dict(plate="Е789ТХ43", model="Lada Largus", fuel_type="АИ-92",
                                       tank_capacity=50, norm_per_100km=9, initial_fuel=15)).id
    d1 = S.add_driver(conn, SYS, dict(full_name="Иванов Сергей Петрович", license_no="43 12 345678")).id
    d2 = S.add_driver(conn, SYS, dict(full_name="Петров Алексей Николаевич", license_no="43 13 765432")).id
    d3 = S.add_driver(conn, SYS, dict(full_name="Сидоров Михаил Андреевич", license_no="43 14 111222")).id
    c1 = S.add_card(conn, SYS, dict(card_no="7005000100010001")).id
    c2 = S.add_card(conn, SYS, dict(card_no="7005000100010002")).id

    s1 = S.add_supplier(conn, SYS, dict(name="ООО «Нефтеснаб»")).id
    S.add_supplier(conn, SYS, dict(name="АО «ТопливоТрейд»"))
    S.add_receipt(conn, SYS, dict(doc_date="2026-10-01", supplier_id=s1, fuel_type="ДТ", volume=5000, price=62.5))
    S.add_receipt(conn, SYS, dict(doc_date="2026-10-01", supplier_id=s1, fuel_type="АИ-92", volume=2000, price=55))

    def refuel(**kw):
        r = S.add_refuel(conn, SYS, kw)
        assert not r.warnings, r.warnings

    def waybill(**kw):
        r = S.add_waybill(conn, SYS, kw)
        assert not r.warnings, r.warnings

    refuel(op_time="2026-10-02 08:00", vehicle_id=v2, driver_id=d2, source="coupon", volume=50, amount=3125,
           doc_no="Талон 0045")
    refuel(op_time="2026-10-02 09:30", vehicle_id=v1, driver_id=d1, source="warehouse", volume=40, doc_no="ОТП-001")
    refuel(op_time="2026-10-03 08:30", vehicle_id=v3, driver_id=d3, source="warehouse", volume=30, doc_no="ОТП-002")
    refuel(op_time="2026-10-03 08:45", vehicle_id=v2, driver_id=d2, source="warehouse", volume=100, doc_no="ОТП-003")

    waybill(number="ПЛ-0001", wb_date="2026-10-03", vehicle_id=v1, driver_id=d1, route="База — Яранск — База",
            odo_start=10000, odo_end=10240, fuel_start=60, fuel_issued=0, fuel_end=28)
    waybill(number="ПЛ-0002", wb_date="2026-10-03", vehicle_id=v2, driver_id=d2, route="База — Котельнич — База",
            odo_start=54000, odo_end=54300, fuel_start=110, fuel_issued=100, fuel_end=120)
    waybill(number="ПЛ-0003", wb_date="2026-10-04", vehicle_id=v3, driver_id=d3, route="Городской маршрут",
            odo_start=80000, odo_end=80300, fuel_start=45, fuel_issued=0, fuel_end=10)

    refuel(op_time="2026-10-04 08:15", vehicle_id=v1, driver_id=d1, source="card", card_id=c1,
           volume=35, amount=2275, doc_no="Чек 4417")
    refuel(op_time="2026-10-04 12:40", vehicle_id=v2, driver_id=d2, source="card", card_id=c2,
           volume=120.5, amount=7832.5, doc_no="Чек 0983")
    refuel(op_time="2026-10-05 09:05", vehicle_id=v3, driver_id=d3, source="card", card_id=c1,
           volume=28, amount=1540, doc_no="Чек 2210")
    refuel(op_time="2026-10-05 14:00", vehicle_id=v3, driver_id=d3, source="cash", volume=10, amount=550,
           doc_no="Чек 5521")

    waybill(number="ПЛ-0004", wb_date="2026-10-05", vehicle_id=v1, driver_id=d1, route="База — Нолинск — База",
            odo_start=10240, odo_end=10440, fuel_start=63, fuel_issued=0, fuel_end=36)

    refuel(op_time="2026-10-06 17:30", vehicle_id=v1, driver_id=d1, source="card", card_id=c1,
           volume=20, amount=1300, doc_no="Чек 4452")

    S.add_drain(conn, SYS, dict(op_time="2026-10-06 10:00", vehicle_id=v2, volume=15, authorized=False,
                                reason="Выявлен при контрольном замере", basis=""))
    S.add_inventory(conn, SYS, dict(inv_date="2026-10-06", kind="tank", vehicle_id=v3, actual=44,
                                    comment="Контрольный замер мерной линейкой"))
