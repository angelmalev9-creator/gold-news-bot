"""Проверка: седмичните молби за помощ при безработица (Unemployment Claims) от FRED, от GitHub."""
import time, urllib.request
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
for url in ["https://fred.stlouisfed.org/graph/fredgraph.csv?id=ICSA&cosd=2026-10-01",
            "https://fred.stlouisfed.org/graph/fredgraph.csv?id=ICSA,CCSA&cosd=2026-10-01"]:
    t0 = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode()
        print("OK", round(time.time() - t0, 1), "s", url)
        print(r.strip().splitlines()[0], "...", r.strip().splitlines()[-4:])
    except Exception as e:
        print("ERR", url, str(e)[:200])
