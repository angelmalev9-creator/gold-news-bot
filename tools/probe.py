"""Проверка: стига ли GitHub до страниците с факта на новините (за снайпера на EUR/USD)."""
import time, urllib.request
URLS = ["https://www.forexfactory.com/calendar?day=dec5.2026",
        "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
        "https://www.bls.gov/news.release/empsit.nr0.htm",
        "https://query1.finance.yahoo.com/v8/finance/chart/EURUSD=X?range=1d&interval=1m",
        "https://datafeed.dukascopy.com/datafeed/EURUSD/2026/11/05/13h_ticks.bi5"]
for u in URLS:
    t0 = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "text/html,application/json,*/*"}), timeout=30)
        b = r.read()
        txt = b[:200000].decode("utf-8", "replace")
        print(u, r.status, len(b), round(time.time() - t0, 1), "s", "calendarComponentStates" in txt, '"actual"' in txt, flush=True)
    except Exception as e:
        print(u, "ERR", str(e)[:120], round(time.time() - t0, 1), "s", flush=True)
