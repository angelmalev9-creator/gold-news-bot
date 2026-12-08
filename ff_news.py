#!/usr/bin/env python3
"""
Икономическият календар на Forex Factory.

  - На живо: официалният седмичен фийд на Forex Factory (nfs.faireconomy.media, XML, часовете са по UTC).
    Чете се най-много веднъж на час и се трупа в data/ff_calendar.json.
  - История за бектеста: седмичните страници на календара (forexfactory.com/calendar?week=...),
    събитията са в JSON вътре в страницата, с unix време ("dateline").

  python ff_news.py parse DIR      # DIR/ff_*.html -> добавя в data/ff_calendar.json
  python ff_news.py                # обновява от фийда и показва събитията тази седмица

Събитие: {"t": unix, "cur": "USD", "impact": "high|medium|low|holiday", "name": ..., "actual", "forecast", "previous"}
"""
import glob
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import gold_bot as gb

PATH = os.path.join(gb.DATA, "ff_calendar.json")       # само средните и силните събития (оранжеви и червени)
STATE = os.path.join(gb.DATA, "ff_state.json")          # кога е четен фийдът (отделно, за да не се пренаписва календарът)
FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.xml"
KEEP = ("high", "medium")


def load():
    cal = {"events": []}
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as f:
            cal = json.load(f)
    cal["updated"] = 0
    if os.path.exists(STATE):
        with open(STATE, encoding="utf-8") as f:
            cal["updated"] = json.load(f).get("updated", 0)
    return cal


def save(cal):
    by = {}
    for e in cal["events"]:
        if e["impact"] not in KEEP and e["name"] != "Unemployment Claims":    # молбите трябват на EUR/USD снайпера (FF ги вече дава с ниско значение)
            continue
        k = (e["t"], e["cur"], e["name"])
        if k not in by or e.get("actual"):                  # записът с actual печели
            by[k] = e
    ev = sorted(by.values(), key=lambda e: (e["t"], e["cur"], e["name"]))
    old = None
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as f:
            old = json.load(f).get("events")
    if ev != old:
        with open(PATH, "w", encoding="utf-8") as f:
            json.dump({"events": ev}, f, ensure_ascii=False, separators=(",", ":"))
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump({"updated": cal.get("updated", 0)}, f)
    cal["events"] = ev


def merge(cal, new):
    """Заменя събитията от същите дни (UTC) с новите, за да не остават стари часове.
    Старите записи с фактическа стойност остават (фийдът няма фактическите стойности)."""
    days = {time.strftime("%Y-%m-%d", time.gmtime(e["t"])) for e in new}
    cal["events"] = [e for e in cal["events"] if e.get("actual") or time.strftime("%Y-%m-%d", time.gmtime(e["t"])) not in days] + new
    return cal


# ------------------------------------------------------------------ история (страниците на календара)
def parse_week_html(html):
    i = html.find("calendarComponentStates[1] = {")
    j = html.find("days: [", i)
    if i < 0 or j < 0:
        return []
    days, _ = json.JSONDecoder().raw_decode(html[j + 6:])
    out = []
    for d in days:
        for e in d.get("events", []):
            if not e.get("dateline") or e.get("timeLabel") in ("All Day", "Tentative", "Day 1", "Day 2", "Day 3"):
                continue
            imp = e.get("impactName") or ""
            out.append({"t": int(e["dateline"]), "cur": e.get("currency", ""), "impact": imp,
                        "name": e.get("name") or e.get("prefixedName", ""), "actual": e.get("actual") or "",
                        "forecast": e.get("forecast") or "", "previous": e.get("previous") or ""})
    return out


def parse_dir(path):
    cal = load()
    n = 0
    for p in sorted(glob.glob(os.path.join(path, "ff_*.html"))):
        with open(p, encoding="utf-8") as f:
            ev = parse_week_html(f.read())
        cal = merge(cal, ev)
        n += len(ev)
    save(cal)
    return n


# ------------------------------------------------------------------ на живо (фийдът)
def parse_feed(xml):
    out = []
    for e in ET.fromstring(xml).iter("event"):
        g = lambda k: (e.findtext(k) or "").strip()
        d, tm = g("date"), g("time").lower()
        if not d or not re.match(r"\d{1,2}:\d{2}(am|pm)$", tm):
            continue                                       # "All Day", "Tentative" и т.н.
        dt = datetime.strptime(f"{d} {tm}", "%m-%d-%Y %I:%M%p").replace(tzinfo=timezone.utc)
        out.append({"t": int(dt.timestamp()), "cur": g("country"), "impact": g("impact").lower(), "name": g("title"),
                    "actual": "", "forecast": g("forecast"), "previous": g("previous")})
    return out


def refresh(max_age=3600):
    """Чете фийда най-много веднъж на max_age секунди. Връща календара (и при грешка - стария)."""
    cal = load()
    if time.time() - cal.get("updated", 0) < max_age:
        return cal
    try:
        req = urllib.request.Request(FEED, headers={"User-Agent": "gold-news-bot"})
        ev = parse_feed(urllib.request.urlopen(req, timeout=30).read())
        if ev:
            cal = merge(cal, ev)
        cal["updated"] = int(time.time())
        save(cal)
    except Exception as e:
        print("Forex Factory фийд грешка", e)
        cal["updated"] = int(time.time()) - max_age + 900   # нов опит след 15 мин
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump({"updated": cal["updated"]}, f)
    return cal


def red_usd(events):
    """Времената на силните (червени) новини за долара."""
    return sorted(e["t"] for e in events if e["cur"] == "USD" and e["impact"] == "high")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 2 and sys.argv[1] == "parse":
        print("събития:", parse_dir(sys.argv[2]))
    else:
        c = refresh(0)
        now = time.time()
        for e in c["events"]:
            if e["t"] >= now - 3 * 86400 and e["impact"] == "high":
                print(time.strftime("%a %d.%m %H:%M UTC", time.gmtime(e["t"])), e["cur"], e["name"], e["forecast"], e["previous"])
