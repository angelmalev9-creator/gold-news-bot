"""Проверка: официалното API на BLS (факта на NFP, CPI, PPI) от GitHub."""
import json, time, urllib.request
body = json.dumps({"seriesid": ["CES0000000001", "LNS14000000", "CUSR0000SA0", "WPSFD4"], "startyear": "2026", "endyear": "2026"}).encode()
t0 = time.time()
try:
    r = urllib.request.urlopen(urllib.request.Request("https://api.bls.gov/publicAPI/v1/timeseries/data/", data=body,
                               headers={"Content-Type": "application/json", "User-Agent": "gold-news-bot demo"}), timeout=30)
    d = json.loads(r.read())
    print("bls", d.get("status"), d.get("message"), round(time.time() - t0, 1), "s")
    for s in d["Results"]["series"]:
        print(s["seriesID"], [(x["year"], x["period"], x["value"], x.get("latest")) for x in s["data"][:3]])
except Exception as e:
    print("bls ERR", str(e)[:200])
