"""Проверка: фактите за Австралия от ABS през eu_sniper.abs_actuals срещу Forex Factory."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ff_news, eu_sniper as eu
G = eu.au_groups(ff_news.load()["events"])
for T in sorted(G)[-8:]:
    grp = G[T]
    try:
        act = eu.abs_actuals(grp, T)
    except Exception as e:
        act = "ERR " + str(e)[:150]
    print(time.strftime("%d.%m %H:%M", time.gmtime(T)), "FF:", {e["name"]: e.get("actual") for e in grp}, "ABS:", act, flush=True)
