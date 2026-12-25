"Точка входа АвтоГСМ-Учёт (PostgreSQL)"

import sys

import db
import demo


def fatal(message):
    "Сообщение об ошибке"
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("АвтоГСМ-Учёт", message)
        root.destroy()
    except Exception:
        pass
    print(message, file=sys.stderr)
    sys.exit(1)


def main():
    args = sys.argv[1:]
    try:
        if "--create-db" in args:
            created = db.create_database()
            print("База данных создана." if created else "База данных уже существует.")
        try:
            conn = db.connect()
        except db.DatabaseMissing:          # первый запуск: базы ещё нет — создаём автоматически
            db.create_database()
            print("База данных создана.")
            conn = db.connect()
        db.init_schema(conn)
    except db.DatabaseUnavailable as e:
        fatal(str(e))
    if db.is_empty(conn):
        (demo.seed_admin_only if "--empty" in args else demo.seed)(conn)
    try:
        import gui
    except ImportError:
        fatal("Не найден модуль tkinter. Установите Python с компонентом tcl/tk "
              "(в Linux: sudo apt install python3-tk).")
    gui.App(conn).run()


if __name__ == "__main__":
    main()
