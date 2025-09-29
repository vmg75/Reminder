import os
import subprocess
import threading
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import tkinter as tk
from tkinter import ttk, messagebox

try:
    # Optional: pync for macOS notifications
    from pync import Notifier  # type: ignore
except Exception:  # pragma: no cover
    Notifier = None  # Fallback to osascript

from db import Database, STATUS_PENDING, STATUS_DONE, STATUS_OVERDUE, STATUS_CANCELED


NOTIFY_POLL_SECONDS = 5
OVERDUE_POLL_SECONDS = 30


def show_macos_notification(title: str, subtitle: Optional[str] = None, message: Optional[str] = None) -> None:
    """Use pync if available, otherwise fallback to osascript display notification."""
    if Notifier is not None:
        try:
            Notifier.notify(message or "", title=title, subtitle=subtitle or "")
            return
        except Exception:
            pass
    # Fallback via osascript
    parts = ["osascript", "-e"]
    # Escape quotes safely
    notif_title = title.replace('"', '\\"')
    notif_subtitle = (subtitle or "").replace('"', '\\"')
    notif_message = (message or "").replace('"', '\\"')
    script = f'display notification "{notif_message}" with title "{notif_title}" subtitle "{notif_subtitle}"'
    try:
        subprocess.run(parts + [script], check=False)
    except Exception:
        pass


class ReminderApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Напоминания")
        self.geometry("900x500")

        self.db = Database()

        self._build_ui()

        # Start background worker thread for notifications and overdue auto-marking
        self._stop_event = threading.Event()
        self._worker_thread = threading.Thread(target=self._background_worker, name="reminder-worker", daemon=True)
        self._worker_thread.start()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        # Top controls: filter + buttons
        top_frame = ttk.Frame(self)
        top_frame.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(top_frame, text="Фильтр статуса:").pack(side=tk.LEFT)
        self.status_var = tk.StringVar(value="Все")
        status_options = ["Все", STATUS_PENDING, STATUS_DONE, STATUS_OVERDUE, STATUS_CANCELED]
        self.status_filter = ttk.Combobox(top_frame, textvariable=self.status_var, values=status_options, state="readonly", width=15)
        self.status_filter.pack(side=tk.LEFT, padx=8)
        self.status_filter.bind("<<ComboboxSelected>>", lambda e: self.refresh_list())

        ttk.Button(top_frame, text="Обновить", command=self.refresh_list).pack(side=tk.LEFT, padx=4)
        ttk.Button(top_frame, text="Добавить", command=self._open_add_dialog).pack(side=tk.LEFT, padx=4)
        ttk.Button(top_frame, text="Удалить", command=self._delete_selected).pack(side=tk.LEFT, padx=4)
        ttk.Button(top_frame, text="Готово", command=lambda: self._mark_selected(STATUS_DONE)).pack(side=tk.LEFT, padx=4)
        ttk.Button(top_frame, text="Отменить", command=lambda: self._mark_selected(STATUS_CANCELED)).pack(side=tk.LEFT, padx=4)

        # Treeview
        columns = ("id", "title", "description", "due_at", "repeat", "status")
        self.tree = ttk.Treeview(self, columns=columns, show="headings")
        self.tree.heading("id", text="ID")
        self.tree.heading("title", text="Название")
        self.tree.heading("description", text="Описание")
        self.tree.heading("due_at", text="Когда (местное)")
        self.tree.heading("repeat", text="Повтор")
        self.tree.heading("status", text="Статус")

        self.tree.column("id", width=50, anchor=tk.CENTER)
        self.tree.column("title", width=200, anchor=tk.W)
        self.tree.column("description", width=300, anchor=tk.W)
        self.tree.column("due_at", width=160, anchor=tk.CENTER)
        self.tree.column("repeat", width=90, anchor=tk.CENTER)
        self.tree.column("status", width=100, anchor=tk.CENTER)

        self.tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        self.refresh_list()

    def refresh_list(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)

        status_filter = self.status_var.get()
        status_filter_val = None if status_filter == "Все" else status_filter
        rows = self.db.list_reminders(status_filter_val)
        def _repeat_label(val: Optional[str]) -> str:
            if not val:
                return "Нет"
            if str(val).lower() == "hour":
                return "Час"
            if str(val).lower() == "day":
                return "День"
            return str(val)
        for row in rows:
            local_when = self._format_local_time(row["due_at"]) if row.get("due_at") else ""
            self.tree.insert("", tk.END, values=(row["id"], row["title"], row["description"], local_when, _repeat_label(row.get("repeat_interval")), row["status"]))

    def _format_local_time(self, utc_iso: str) -> str:
        try:
            # Convert stored UTC ISO to local human-readable
            from db import Database as _DB  # local import to avoid cycle at top
            utc_dt = _DB.parse_iso(utc_iso)
            ts = utc_dt.timestamp()
            local_dt = datetime.fromtimestamp(ts)
            return local_dt.strftime("%Y-%m-%d %H:%M")
        except Exception:
            return utc_iso

    def _open_add_dialog(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Добавить напоминание")
        dialog.geometry("504x300")
        dialog.transient(self)
        dialog.grab_set()

        frm = ttk.Frame(dialog)
        frm.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)
        try:
            frm.columnconfigure(0, weight=0)
            frm.columnconfigure(1, weight=1)
            # Make a flexible spacer row so buttons stick to bottom
            frm.rowconfigure(5, weight=1)
        except Exception:
            pass

        ttk.Label(frm, text="Название:").grid(row=0, column=0, sticky=tk.W)
        title_var = tk.StringVar()
        ttk.Entry(frm, textvariable=title_var).grid(row=0, column=1, sticky=tk.EW)

        ttk.Label(frm, text="Описание:").grid(row=1, column=0, sticky=tk.W, pady=(6, 0))
        desc_var = tk.StringVar()
        ttk.Entry(frm, textvariable=desc_var).grid(row=1, column=1, sticky=tk.EW, pady=(6, 0))

        # Quick offsets
        quick_frame = ttk.Frame(frm)
        quick_frame.grid(row=2, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))
        ttk.Label(quick_frame, text="Через:").pack(side=tk.LEFT)
        def _apply_offset(minutes: int) -> None:
            now_ts = time.time() + minutes * 60
            local_dt = datetime.fromtimestamp(now_ts)
            date_var.set(local_dt.strftime("%Y-%m-%d"))
            hour_var.set(local_dt.strftime("%H"))
            minute_var.set(local_dt.strftime("%M"))
        for label, mins in [("1 мин", 1), ("5 мин", 5), ("15 мин", 15), ("1 час", 60)]:
            ttk.Button(quick_frame, text=label, command=lambda m=mins: _apply_offset(m)).pack(side=tk.LEFT, padx=4)

        # Date + time inputs
        ttk.Label(frm, text="Дата:").grid(row=3, column=0, sticky=tk.W, pady=(8, 0))
        date_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        # Try to use tkcalendar.DateEntry if available
        date_row = ttk.Frame(frm)
        date_row.grid(row=3, column=1, sticky=tk.EW, pady=(8, 0))
        date_entry: tk.Widget
        _has_dateentry = False
        try:
            from tkcalendar import DateEntry  # type: ignore
            date_entry = DateEntry(date_row, textvariable=date_var, date_pattern='y-mm-dd', width=14)
            date_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
            _has_dateentry = True
        except Exception:
            date_entry = ttk.Entry(date_row, textvariable=date_var)
            date_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        def _calendar_click() -> None:
            if _has_dateentry:
                try:
                    # Open tkcalendar popup if available
                    date_entry.drop_down()  # type: ignore[attr-defined]
                except Exception:
                    pass
            else:
                messagebox.showinfo("Календарь", "Для выбора даты установите пакет tkcalendar или введите дату вручную (YYYY-MM-DD)")
        ttk.Button(date_row, text="📅", width=3, command=_calendar_click).pack(side=tk.LEFT, padx=(6, 0))

        ttk.Label(frm, text="Время:").grid(row=4, column=0, sticky=tk.W, pady=(8, 0))
        time_row = ttk.Frame(frm)
        time_row.grid(row=4, column=1, sticky=tk.EW, pady=(8, 0))
        vcmd_hour = (self.register(lambda s: (s == '' or s.isdigit()) and (s == '' or 0 <= int(s) <= 23)), '%P')
        vcmd_min = (self.register(lambda s: (s == '' or s.isdigit()) and (s == '' or 0 <= int(s) <= 59)), '%P')
        hour_var = tk.StringVar(value=datetime.now().strftime("%H"))
        minute_var = tk.StringVar(value=(datetime.now().replace(second=0) + timedelta(minutes=1)).strftime("%M"))
        hour_entry = ttk.Entry(time_row, textvariable=hour_var, width=4, validate='key', validatecommand=vcmd_hour)
        hour_entry.pack(side=tk.LEFT)
        ttk.Label(time_row, text=":").pack(side=tk.LEFT, padx=2)
        minute_entry = ttk.Entry(time_row, textvariable=minute_var, width=4, validate='key', validatecommand=vcmd_min)
        minute_entry.pack(side=tk.LEFT)

        # Repeat selector
        ttk.Label(frm, text="Повторять:").grid(row=5, column=0, sticky=tk.W, pady=(8, 0))
        repeat_var = tk.StringVar(value="none")
        repeat_box = ttk.Combobox(frm, textvariable=repeat_var, state="readonly",
                                  values=["Нет", "Час", "День"])
        repeat_box.grid(row=5, column=1, sticky=tk.W, pady=(8, 0))
        repeat_box.set("none")

        def _compose_due_at() -> Optional[datetime]:
            try:
                y, m, d = map(int, date_var.get().split('-'))
                hh = int(hour_var.get())
                mm = int(minute_var.get())
                local_dt = datetime(year=y, month=m, day=d, hour=hh, minute=mm)
                ts = time.mktime(local_dt.timetuple())
                return datetime.fromtimestamp(ts, tz=timezone.utc)
            except Exception:
                return None

        def on_submit() -> None:
            title = title_var.get().strip()
            description = desc_var.get().strip()
            if not title:
                messagebox.showerror("Ошибка", "Заголовок обязателен")
                return
            due_at = _compose_due_at()
            if not due_at:
                messagebox.showerror("Ошибка", "Некорректные дата/время. Форматы: дата YYYY-MM-DD, время HH и MM")
                return
            repeat_value = repeat_var.get()
            repeat_interval = None if repeat_value == "none" else repeat_value
            self.db.add_reminder(title=title, description=description, due_at=due_at, status=STATUS_PENDING, repeat_interval=repeat_interval)
            dialog.destroy()
            self.refresh_list()

        def on_test() -> None:
            title = title_var.get().strip() or "Тестовое уведомление"
            description = desc_var.get().strip()
            due_at = _compose_due_at() or datetime.now(timezone.utc)
            # System notification
            show_macos_notification(title=title, subtitle="Напоминание", message=description or "")
            # Custom popup
            fake_row = {"id": -1, "title": title, "description": description, "due_at": due_at.isoformat(), "status": STATUS_PENDING}
            self._show_popup_for_reminder(fake_row)

        btns = ttk.Frame(frm)
        btns.grid(row=6, column=0, columnspan=2, pady=12, sticky=tk.E)
        ttk.Button(btns, text="Сохранить", command=on_submit).pack(side=tk.LEFT, padx=6)
        ttk.Button(btns, text="Тест уведомления", command=on_test).pack(side=tk.LEFT, padx=6)
        ttk.Button(btns, text="Отмена", command=dialog.destroy).pack(side=tk.LEFT, padx=6)

    def _get_selected_id(self) -> Optional[int]:
        sel = self.tree.selection()
        if not sel:
            return None
        item = self.tree.item(sel[0])
        try:
            return int(item["values"][0])
        except Exception:
            return None

    def _delete_selected(self) -> None:
        rid = self._get_selected_id()
        if rid is None:
            messagebox.showinfo("Удаление", "Выберите напоминание")
            return
        if messagebox.askyesno("Подтверждение", "Удалить выбранное напоминание?"):
            self.db.delete_reminder(rid)
            self.refresh_list()

    def _mark_selected(self, status: str) -> None:
        rid = self._get_selected_id()
        if rid is None:
            messagebox.showinfo("Статус", "Выберите напоминание")
            return
        self.db.update_status(rid, status)
        self.refresh_list()

    # Background worker handles:
    # - auto-mark overdue periodically
    # - trigger notifications for due reminders
    def _background_worker(self) -> None:
        last_overdue_check = 0.0
        while not self._stop_event.is_set():
            now_monotonic = time.monotonic()

            # Notifications: run every NOTIFY_POLL_SECONDS
            try:
                due = self.db.get_due_for_notification()
                if due:
                    # Split into recurring and one-time
                    recurring = [r for r in due if (r.get("repeat_interval") or "").strip()]
                    one_time = [r for r in due if not (r.get("repeat_interval") or "").strip()]

                    # Notify all
                    for row in due:
                        show_macos_notification(title=row["title"], subtitle="Напоминание", message=row.get("description") or "")
                        try:
                            self.after(0, lambda r=row: self._show_popup_for_reminder(r))
                        except Exception:
                            pass

                    # For recurring: advance next due time
                    if recurring:
                        self.db.advance_recurring(recurring)
                    # For one-time: mark notified
                    if one_time:
                        self.db.mark_notified([r["id"] for r in one_time])
            except Exception:
                # Avoid crashing the worker
                pass

            # Auto-overdue every OVERDUE_POLL_SECONDS
            if now_monotonic - last_overdue_check >= OVERDUE_POLL_SECONDS:
                try:
                    self.db.auto_mark_overdue()
                except Exception:
                    pass
                last_overdue_check = now_monotonic

            # Refresh UI periodically, but from main thread via after
            try:
                self.after(0, self.refresh_list)
            except Exception:
                pass

            self._stop_event.wait(NOTIFY_POLL_SECONDS)

    def _on_close(self) -> None:
        self._stop_event.set()
        try:
            self.db.close()
        except Exception:
            pass
        self.destroy()

    def _show_popup_for_reminder(self, row: dict) -> None:
        # Create a small always-on-top window near the top-right corner
        top = tk.Toplevel(self)
        top.title("Напоминание")
        top.resizable(False, False)
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass

        # Position
        try:
            screen_w = self.winfo_screenwidth()
            x = max(20, screen_w - 380)
            y = 80
            top.geometry(f"360x180+{x}+{y}")
        except Exception:
            pass

        container = ttk.Frame(top, padding=10)
        container.pack(fill=tk.BOTH, expand=True)

        title_lbl = ttk.Label(container, text=row.get("title") or "(без заголовка)", font=("TkDefaultFont", 12, "bold"))
        title_lbl.pack(anchor=tk.W)

        when_lbl = ttk.Label(container, text=f"Когда: {self._format_local_time(row.get('due_at', ''))}")
        when_lbl.pack(anchor=tk.W, pady=(4, 0))

        desc_text = row.get("description") or ""
        desc_lbl = ttk.Label(container, text=desc_text, wraplength=330, justify=tk.LEFT)
        desc_lbl.pack(anchor=tk.W, pady=(8, 12))

        btns = ttk.Frame(container)
        btns.pack(anchor=tk.E, fill=tk.X)

        def do_done() -> None:
            try:
                rid = int(row["id"]) if isinstance(row.get("id"), int) and row["id"] >= 0 else None
                if rid is not None:
                    self.db.update_status(rid, STATUS_DONE)
            except Exception:
                pass
            self.refresh_list()
            try:
                top.destroy()
            except Exception:
                pass

        def do_snooze() -> None:
            try:
                rid = int(row["id"]) if isinstance(row.get("id"), int) and row["id"] >= 0 else None
                if rid is not None:
                    new_due = datetime.now(timezone.utc) + timedelta(minutes=1)
                    self.db.set_due_at(rid, new_due, reset_notified=True)
            except Exception:
                pass
            self.refresh_list()
            try:
                top.destroy()
            except Exception:
                pass

        ttk.Button(btns, text="Готово", command=do_done).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Напомнить через 1 минуту", command=do_snooze).pack(side=tk.RIGHT, padx=(0, 8))

        # Auto-close after 12 seconds if untouched
        try:
            top.after(12000, lambda: top.destroy() if top.winfo_exists() else None)
        except Exception:
            pass


def run_app() -> None:
    app = ReminderApp()
    app.mainloop()


