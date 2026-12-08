#!/usr/bin/env python3
"""Колко бързо безплатните източници дават числото на американската новина (за снайпера на EUR/USD).
Чака до 15 сек преди следващата новина на BLS и пита: API на BLS, страницата на BLS и FRED, и записва кога
за първи път се появява новият месец. python tools/latency.py [T] -> data/latency/YYYY-MM-DD_HHMM.json
Без маскиране: собствен User-Agent; ако някой източник откаже (403), това се записва като резултат."""
import calendar, hashlib, json, os, sys, threading, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ff_news, eu_sniper as eu
UA = {"User-Agent": "gold-news-bot demo (github.com/angelmalev9-creator/gold-news-bot)"}
PAGE = {"CPI": "https://www.bls.gov/news.release/cpi.nr0.htm", "PPI": "https://www.bls.gov/news.release/ppi.nr0.htm",
        "Non-Farm": "https://www.bls.gov/news.release/empsit.nr0.htm", "Unemployment Rate": "https://www.bls.gov/news.release/empsit.nr0.htm",
        "Average Hourly": "https://www.bls.gov/news.release/empsit.nr0.htm"}
FRED = {"CPI": "CPIAUCSL", "PPI": "PPIFIS", "Non-Farm": "PAYEMS", "Unemployment Rate": "UNRATE", "Average Hourly": "CES0500000003"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
log, lock = [], threading.Lock()
DRY = os.environ.get("DRY") == "1"      # проба: "новина" след 20 сек, само първите 20 сек от графика


def rec(src, t0, **kw):
    with lock:
        log.append(dict(src=src, sent=round(t0 - T, 3), got=round(time.time() - T, 3), **kw))


def get(url, data=None, headers=UA):
    r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=10)
    return r.status, r.read()


def at(off):
    if DRY and off > 20:
        raise StopIteration
    d = T + off - time.time()
    if d > 0:
        time.sleep(d)


def bls_api():
    for off in (-10, 0.3, 0.8, 1.3, 2, 3, 4, 5, 7, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600):   # лимит 25 на ден
        at(off); t0 = time.time()
        try:
            v = eu.bls_actuals(G, T)
            rec("BLS API", t0, ok=v is not None, val=v)
        except Exception as e:
            rec("BLS API", t0, ok=False, err=str(e)[:120])


def bls_page(url, ref):
    offs = [-5 + 0.5 * k for k in range(31)] + list(range(12, 62, 2)) + list(range(75, 301, 15))
    for off in offs:
        at(off); t0 = time.time()
        try:
            st, body = get(url)
            txt = body.decode("utf-8", "ignore")
            rec("BLS страница", t0, ok=ref in txt[:6000], status=st, h=hashlib.md5(body).hexdigest()[:8])
        except Exception as e:
            rec("BLS страница", t0, ok=False, err=str(e)[:120])


def fred(sid, ref_date):
    for off in list(range(0, 901, 20)):
        at(off); t0 = time.time()
        try:
            st, body = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={ref_date[:4]}-01-01")
            rec("FRED", t0, ok=ref_date in body.decode(), status=st)
        except Exception as e:
            rec("FRED", t0, ok=False, err=str(e)[:120])


def _safe(f, a):
    try:
        f(*a)
    except StopIteration:
        pass


if __name__ == "__main__":
    groups = eu.groups(ff_news.load()["events"], "live")
    now = time.time()
    T = int(sys.argv[1]) if len(sys.argv) > 1 else min((t for t in groups if t > now - 60), default=None)
    if DRY:
        G = [e for e in groups[T] if e["name"] in eu.BLS]; g = time.gmtime(T); T = int(now) + 20
    elif T is None or T not in groups or T - now > 3 * 3600 or now > T + 60:
        print("няма новина на BLS в следващите 3 часа", T); sys.exit(0)
    else:
        G = [e for e in groups[T] if e["name"] in eu.BLS]; g = time.gmtime(T)
    names = " ".join(e["name"] for e in G)
    key = next((k for k in PAGE if k in names), None)
    ry, rm = (g.tm_year, g.tm_mon - 1) if g.tm_mon > 1 else (g.tm_year - 1, 12)
    ref = f"{MONTHS[rm - 1]} {ry}"
    print("новина", time.strftime("%d.%m.%Y %H:%M:%S UTC", g), names, "| месец", ref, "| чакам", round(T - now), "сек", flush=True)
    th = [threading.Thread(target=bls_api)]
    if not G:
        th = []
    if key:
        th += [threading.Thread(target=bls_page, args=(PAGE[key], ref)), threading.Thread(target=fred, args=(FRED[key], f"{ry}-{rm:02d}-01"))]
    th = [threading.Thread(target=lambda f=x._target, a=x._args: _safe(f, a)) for x in th]
    for x in th: x.start()
    for x in th: x.join()
    log.sort(key=lambda r: r["sent"])
    first = {}
    for r in log:
        if r.get("ok") and r["sent"] >= 0 and r["src"] not in first:
            first[r["src"]] = r["got"]
    for r in log:
        print(r)
    print("ПЪРВО НОВОТО ЧИСЛО (секунди след новината):", first or "нито един източник", flush=True)
    os.makedirs("data/latency", exist_ok=True)
    if DRY:
        sys.exit(0)
    with open(time.strftime("data/latency/%Y-%m-%d_%H%M.json", g), "w") as f:
        json.dump({"T": T, "news": names, "first": first, "log": log}, f, ensure_ascii=False, indent=0)
