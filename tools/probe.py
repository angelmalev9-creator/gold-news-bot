"""Проверка: 2 години 1-часови свещи на EUR/USD от Yahoo (без дупки) за теста на стратегиите от GitHub."""
import base64, gzip, json, urllib.request
URL = "https://query1.finance.yahoo.com/v8/finance/chart/EURUSD=X?range=730d&interval=60m"
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
r = json.load(urllib.request.urlopen(urllib.request.Request(URL, headers=UA), timeout=30))["chart"]["result"][0]
q = r["indicators"]["quote"][0]
rows = [[t, round(o * 1e5), round(h * 1e5), round(l * 1e5), round(c * 1e5)]
        for t, o, h, l, c in zip(r["timestamp"], q["open"], q["high"], q["low"], q["close"]) if None not in (o, h, l, c)]
print("bars", len(rows), rows[0][0], rows[-1][0], flush=True)
b = base64.b64encode(gzip.compress(json.dumps(rows, separators=(",", ":")).encode())).decode()
for i in range(0, len(b), 4000):
    print("B64|" + b[i:i + 4000])
print("END")
