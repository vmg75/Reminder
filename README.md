### Reminder (macOS, Python, SQLite, Tkinter)

Simple reminder app for macOS with SQLite storage and macOS notifications.

### Features
- Add, delete reminders
- Mark as "Готово" or "Отменено"
- Automatic "Просрочено" for overdue
- Filter list by status
- Background notifications via pync or osascript

### Requirements
- Python 3.10+
- macOS (for notifications)
- Optional: `pync` for native Notification Center

### Virtual environment (macOS, zsh)
```bash
# go to project
cd ~/software/Reminder

# create venv (once)
python3 -m venv .venv

# activate (each session)
source .venv/bin/activate

# install optional dependency
pip install -r requirements.txt
```

If you skip `pync`, the app falls back to `osascript -e 'display notification …'`.

### Run
```bash
python3 ~/software/Reminder/main.py
```

### Date/time format
- In the Add dialog use local time format: `YYYY-MM-DD HH:MM`
- App stores times in UTC internally.

### Notes
- First notification may prompt macOS permission. Approve in System Settings → Notifications.
- The app runs background checks every 5s for due reminders and every 30s to auto-mark overdue.
- Window can be minimized; notifications still appear.
