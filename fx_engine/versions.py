#!/usr/bin/env python3
"""Архив на резултатите от всички версии (нищо не се изтрива и не се презаписва с по-хубави числа).

  python -m fx_engine.versions backfill   # v1 и v2 от историята на git -> data/fx_engine/versions/
  (research.py записва текущата версия автоматично)

data/fx_engine/versions.json = [{version, generated, code, criteria, headline, modules}, ...]
data/fx_engine/versions/report_<v>.json.gz = пълният отчет на версията.
"""
import gzip
import json
import os
import subprocess
import sys

from . import config as C

VFILE = os.path.join(C.OUT, "versions.json")
VDIR = os.path.join(C.OUT, "versions")

# Критериите за валидност по версии. Променят се САМО с нова версия и остават описани тук.
CRITERIA = {
    "v1": {"gate_t": "t >= 1.0 (без поправка за многото кандидати)", "dsr_min": 0.95, "boot_p_max": 0.05,
           "breakeven_cost_min": 1.25, "sym_sharpe_min": -0.3, "null_pct_min": None,
           "costs": "реален спред (под. медиана за часа) + EXTRA на страна, плосък суап 2%/г.",
           "bars": "календарни UTC дни (неделни стъбла)"},
    "v2": {"gate_t": "t >= праг на Бонферони (alpha 10%, ~2.7 за 29 кандидата)", "dsr_min": 0.95, "boot_p_max": 0.05,
           "breakeven_cost_min": 1.25, "sym_sharpe_min": -0.3, "null_pct_min": 0.95,
           "costs": "реален спред (под. медиана за часа) + EXTRA на страна, плосък суап 2%/г.",
           "bars": "календарни UTC дни (неделни стъбла)"},
    "v3": {"gate_t": "t >= праг на Бонферони (alpha 10%, ~2.7 за 29 кандидата) - НЕПРОМЕНЕН от v2", "dsr_min": 0.95,
           "boot_p_max": 0.05, "breakeven_cost_min": 1.25, "sym_sharpe_min": -0.3, "null_pct_min": 0.95,
           "costs": "реален спред + EXTRA на страна; суап = лихвена разлика (BIS) + надценка 1% (Nasdaq 2.5%)",
           "bars": "търговски сесии 17:00 Ню Йорк; ново: проверка 'решение на живо = бектест' като откриване на грешки"},
}


def summarize(rep, label):
    c = rep.get("combined", {})
    acc = rep.get("account", 10000.0)

    def var(k):
        x = c.get(k)
        if not x:
            return None
        cv = x.get("curve") or [[None, 0.0]]
        return {"sharpe": x["wf"].get("sharpe"), "ret_pa": x["wf"].get("ret_pa"), "trades": x["wf"].get("trades"),
                "usd_end": round(acc * (1 + cv[-1][1]), 2), "holdout_sharpe": (x.get("holdout") or {}).get("sharpe")}
    real = [m for m in rep.get("modules", []) if m["module"] != "random"]
    st = [m["status"] for m in real]
    return {"version": label, "generated": rep.get("generated"), "code": rep.get("code"),
            "criteria": rep.get("criteria") or CRITERIA.get(label),
            "headline": {"modules": len(real), "pass": sum(s == "ПРЕМИНАВА" for s in st),
                         "doubtful": sum(s == "СЪМНИТЕЛЕН" for s in st), "rejected": sum(s.startswith("ОТХВЪРЛЕН") for s in st),
                         "errors": sum(s == "ОТХВЪРЛЕН (грешка)" for s in st),
                         "gross_positive": sum(1 for m in real if m["oos"].get("sharpe_gross", 0) > 0),
                         "null_gross_p95": (rep.get("null") or {}).get("gross_p95"),
                         "fused": var("fused"), "loose": var("loose"), "equal": var("equal"), "best": var("best"),
                         "buyhold": var("buyhold"), "data_last": (rep.get("periods") or {}).get("last")},
            "modules": [{"m": m["module"], "tf": m["tf"], "param": m["param"], "status": m["status"],
                         "oos_sharpe": m["oos"].get("sharpe"), "oos_gross": m["oos"].get("sharpe_gross"),
                         "is_sharpe": m["is"].get("sharpe"), "trades": m["oos"].get("trades")} for m in rep.get("modules", [])]}


def _load():
    if os.path.exists(VFILE):
        with open(VFILE, encoding="utf-8") as f:
            return json.load(f)
    return []


def record(rep, label):
    os.makedirs(VDIR, exist_ok=True)
    allv = [v for v in _load() if v["version"] != label]
    allv.append(summarize(rep, label))
    allv.sort(key=lambda v: v["version"])
    with open(VFILE, "w", encoding="utf-8") as f:
        json.dump(allv, f, ensure_ascii=False, indent=1)
    with open(os.path.join(C.OUT, "versions_runs.jsonl"), "a", encoding="utf-8") as f:   # всяко пускане, само добавяне
        f.write(json.dumps({k: v for k, v in allv[[x["version"] for x in allv].index(label)].items() if k != "modules"},
                           ensure_ascii=False) + "\n")
    with gzip.GzipFile(os.path.join(VDIR, f"report_{label}.json.gz"), "wb", mtime=0) as g:
        g.write(json.dumps(rep, ensure_ascii=False, separators=(",", ":")).encode())


def backfill():
    """v1 = последният отчет, генериран от кода преди одита; v2 = отчетът от първия одит."""
    for label, commit in (("v1", "9defcbf"), ("v2", "436bb47")):
        raw = subprocess.run(["git", "show", f"{commit}:data/fx_engine/report.json"], capture_output=True, cwd=C.ROOT).stdout
        if not raw:
            print("няма", label)
            continue
        rep = json.loads(raw)
        rep["code"] = commit
        record(rep, label)
        print(label, "<-", commit, rep.get("generated"))


if __name__ == "__main__":
    if sys.argv[1:] == ["backfill"]:
        backfill()
