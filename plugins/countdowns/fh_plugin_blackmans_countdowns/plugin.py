from datetime import datetime, date
from zoneinfo import ZoneInfo
from app.plugins import Plugin, get_setting

KEYS = tuple(f"BLACKMANS_COUNTDOWNS_EVENT_{i}" for i in range(1, 7))

def parse_event(value):
    if not value or not str(value).strip():
        return None
    raw, sep, name = str(value).partition("|")
    name = name.strip()
    if not sep or not name or len(name) > 100 or any(ord(c) < 32 for c in name):
        raise ValueError("Use DD/MM/YYYY | Event name (maximum 100 characters)")
    day = datetime.strptime(raw.strip(), "%d/%m/%Y").date()
    return day, name

def build_card(values, today):
    events = []
    invalid = 0
    for value in values:
        try:
            event = parse_event(value)
            if event and event[0] >= today:
                events.append(event)
        except ValueError:
            invalid += 1
    lines = []
    for day, name in sorted(events):
        days = (day - today).days
        remaining = "Today" if days == 0 else "Tomorrow" if days == 1 else f"{days} days"
        lines.append({"text": name, "secondary": remaining})
    if not lines:
        lines = [{"text": "No upcoming countdowns. Add events in administration."}]
    if invalid and len(lines) < 6:
        lines.append({"text": "Check countdown date format in administration."})
    return {"id": "countdowns", "title": "Countdowns", "icon": "event", "lines": lines[:6], "badge": f"{len(events)} upcoming"}

class CountdownPlugin(Plugin):
    def __init__(self):
        super().__init__(id="blackmans_countdowns", name="HomeHub Countdowns", version="0.1.0")

    async def today_cards(self, user, db):
        today = datetime.now(ZoneInfo("Australia/Perth")).date()
        return [build_card([get_setting(k, "") for k in KEYS], today)]

    async def test_settings(self, values):
        for i, key in enumerate(KEYS, 1):
            try:
                parse_event(values.get(key, ""))
            except ValueError:
                return {"ok": False, "level": "error", "message": f"Countdown {i}: use DD/MM/YYYY | Event name"}
        return {"ok": True, "level": "ok", "message": "Countdown formats are valid"}
