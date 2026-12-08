"""Проверка: официалното API на ABS (Австралия) от GitHub: списък на наборите за CPI и работната сила."""
import re, time, urllib.request
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)", "Accept": "application/vnd.sdmx.structure+json"}
t0 = time.time()
try:
    r = urllib.request.urlopen(urllib.request.Request("https://data.api.abs.gov.au/rest/dataflow/ABS", headers=UA), timeout=60).read().decode()
    print("OK dataflow list", len(r), round(time.time() - t0, 1), "s")
    import json
    d = json.loads(r)
    for f in d["data"]["dataflows"]:
        n = f.get("name", "")
        if re.search(r"CPI|Consumer Price|Labour Force|LF|Wage", f["id"] + " " + n):
            print(f["id"], f.get("version"), "|", n[:90])
except Exception as e:
    print("ERR", str(e)[:300])
for url in ["https://data.api.abs.gov.au/rest/data/ABS,CPI_M/all?startPeriod=2026-08&format=csvfilewithlabels",
            "https://data.api.abs.gov.au/rest/data/ABS,LF/all?startPeriod=2026-09&format=csvfilewithlabels"]:
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]}), timeout=60).read().decode()
        lines = r.splitlines(); print("OK", url, len(lines), "lines"); print(lines[0][:400])
        for l in lines[1:4]: print(l[:400])
    except Exception as e:
        print("ERR", url, str(e)[:200])
