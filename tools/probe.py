"""Проверка: ABS (Австралия) - кои серии дават CPI и работната сила, както ги показва Forex Factory."""
import csv, io, time, urllib.request
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
def get(url):
    r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode()
    return list(csv.DictReader(io.StringIO(r)))
for url in ["https://data.api.abs.gov.au/rest/data/ABS,CPI,2.0.0/..50.M?startPeriod=2026-07&format=csvfilewithlabels",
            "https://data.api.abs.gov.au/rest/data/ABS,CPI,2.0.0/all?startPeriod=2026-08&format=csvfilewithlabels"]:
    try:
        rows = get(url); print("OK", url, len(rows))
        keep = [r for r in rows if r.get("REGION") == "50" and r.get("FREQ") == "M" and r.get("INDEX") in ("10001", "999902", "999903", "999905", "999904")]
        for r in sorted(keep, key=lambda r: (r["MEASURE"], r["INDEX"], r["TSEST"], r["TIME_PERIOD"]))[-60:]:
            print(r["MEASURE"], r.get("Measure", "")[:28], "|", r["INDEX"], r.get("Index", "")[:28], "|", r["TSEST"], r.get("Adjustment Type", ""), "|", r["TIME_PERIOD"], r["OBS_VALUE"])
        if keep: break
        print("columns", list(rows[0].keys())[:30] if rows else None)
    except Exception as e:
        print("ERR", url, str(e)[:200])
try:
    rows = get("https://data.api.abs.gov.au/rest/data/ABS,LF,1.0.0/M3+M13.3.1599.20.AUS.M?startPeriod=2026-06&format=csvfilewithlabels")
    for r in rows: print("LF", r["MEASURE"], r.get("Measure", "")[:40], r["TIME_PERIOD"], r["OBS_VALUE"])
except Exception as e:
    print("ERR LF", str(e)[:200])
