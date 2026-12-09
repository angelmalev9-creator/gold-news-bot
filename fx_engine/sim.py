#!/usr/bin/env python3
"""Виртуални сметки за всеки агент (само PAPER, без брокер, без LLM): python -m fx_engine.sim

Всеки източник от forward теста (всеки модул по таймфрейм, двигателят, „купи и дръж“ и случайната
контрола) има своя независима сметка с $10 000, разделени поравно между 8-те инструмента ($1 250 на
инструмент, без ливъридж; страницата може да покаже и с ливъридж).

Правила (същите като във forward теста, само че като сделки):
  * позицията се отваря на затварянето на свещта, на която е направена прогнозата, и се държи, докато
    агентът не смени посоката; тогава се затваря на затварянето на свещта със смяната;
  * при всеки вход и изход се плаща половин спред + приплъзване (както в бектеста и forward теста);
  * ако между две оценки има прекъсване > 96 ч (празници), позицията се затваря на последната цена
    преди прекъсването;
  * нищо не се преизчислява назад: сметките се изграждат последователно от лога на forward теста,
    в който всяка прогноза е записана ПРЕДИ следващата свещ.
Файл: data/fx_engine/sim/accounts.json
"""
import json
import os

import pandas as pd

from . import config as C
from . import forward as FW

SDIR = os.path.join(C.OUT, "sim")
ACC = os.path.join(SDIR, "accounts.json")
KEEP_TRADES = 300           # последните сделки на сметка (броячите пазят всичко)
CAPITAL = 10000.0


def _blank():
    return {"open": {}, "trades": [], "n": 0, "wins": 0, "gross": 0.0, "cost": 0.0, "net": 0.0,
            "best": None, "worst": None, "hours": 0.0}


def _close(acc, sym, t, px, hc, why):
    pos = acc["open"].pop(sym)
    cost = pos["cost_in"] + hc
    net = pos["gross"] - cost
    tr = {"sym": sym, "dir": pos["dir"], "t_in": pos["t_in"], "px_in": pos["px_in"], "t_out": str(t), "px_out": px,
          "hours": round(pos["hours"], 1), "gross": round(pos["gross"], 2), "cost": round(cost, 2), "net": round(net, 2),
          "mfe": round(pos["mfe"], 2), "mae": round(pos["mae"], 2), "regime_in": pos.get("regime_in"),
          "regime_out": pos.get("regime_now"), "why": why, "events": pos.get("events", [])[:6]}
    acc["trades"] = (acc["trades"] + [tr])[-KEEP_TRADES:]
    acc["n"] += 1
    acc["wins"] += int(net > 0)
    acc["gross"] = round(acc["gross"] + pos["gross"], 3)
    acc["cost"] = round(acc["cost"] + cost, 3)
    acc["net"] = round(acc["net"] + net, 3)
    acc["hours"] = round(acc["hours"] + pos["hours"], 1)
    acc["best"] = round(net, 2) if acc["best"] is None else max(acc["best"], round(net, 2))
    acc["worst"] = round(net, 2) if acc["worst"] is None else min(acc["worst"], round(net, 2))
    return tr


def apply_row(state, row, spread_at, events_at=None):
    """Прилага един час от лога: първо оценява отворените позиции до новата цена, после изпълнява
    новите прогнози (смяна на посоката = затваряне + отваряне)."""
    accs = state.setdefault("accounts", {})
    for it in row.get("items", []):
        sym = it["sym"]
        for src, d in it.get("dirs", {}).items():
            acc = accs.setdefault(src, _blank())
            pos = acc["open"].get(sym)
            if not pos:
                continue
            if it.get("skipped"):
                hc = FW.half_cost_bps(sym, it["p0"], spread_at(sym, it["t0"]))
                _close(acc, sym, it["t0"], it["p0"], hc, "прекъсване в данните (> 96 ч)")
                continue
            hrs = (pd.Timestamp(it["t1"]) - pd.Timestamp(it["t0"])).total_seconds() / 3600
            pos["gross"] += pos["dir"] * it["ret_bps"]
            pos["hours"] += hrs
            pos["mfe"] = max(pos["mfe"], pos["gross"])
            pos["mae"] = min(pos["mae"], pos["gross"])
            pos["px_now"], pos["t_now"] = it["p1"], it["t1"]
            if events_at:
                for e in events_at(sym, it["t0"], it["t1"]):
                    if e not in pos.setdefault("events", []):
                        pos["events"].append(e)
    for sym, f in row.get("forecasts", {}).items():
        hc = FW.half_cost_bps(sym, f["close"], spread_at(sym, f["t"]))
        dirs = f.get("dirs", {})
        for src in set(accs) | set(dirs):
            acc = accs.setdefault(src, _blank())
            nd = int(dirs.get(src, 0))
            pos = acc["open"].get(sym)
            cd = pos["dir"] if pos else 0
            if pos:
                pos["regime_now"] = f.get("regime")
            if nd == cd:
                continue
            if pos:
                why = "агентът обърна посоката" if nd == -cd else "агентът стана неутрален"
                _close(acc, sym, f["t"], f["close"], hc, why)
            if nd:
                acc["open"][sym] = {"dir": nd, "t_in": f["t"], "px_in": f["close"], "cost_in": hc, "gross": 0.0,
                                    "hours": 0.0, "mfe": 0.0, "mae": 0.0, "regime_in": f.get("regime"),
                                    "px_now": f["close"], "t_now": f["t"]}
    state["last_eval"] = row["t_eval"]


def equity_bps(acc, nsym):
    """Капиталът на сметката спрямо началото, в б.т. от целия капитал (затворени + отворени позиции)."""
    open_ = sum(p["gross"] - p["cost_in"] for p in acc["open"].values())
    return (acc["net"] + open_) / max(nsym, 1)


def _events_fn():
    from . import data as D
    try:
        cal = D.load_calendar()
    except Exception:
        cal = []
    ccy = {"EURUSD": ("EUR", "USD"), "GBPUSD": ("GBP", "USD"), "USDJPY": ("USD", "JPY"), "AUDUSD": ("AUD", "USD"),
           "USDCAD": ("USD", "CAD"), "XAUUSD": ("USD",), "XAGUSD": ("USD",), "NAS100": ("USD",)}
    hi = [e for e in cal if str(e.get("impact", "")).lower() == "high"]

    def at(sym, t0, t1):
        a, b = pd.Timestamp(t0).timestamp() + 3600, pd.Timestamp(t1).timestamp() + 3600   # свещта t покрива [t, t+1ч)
        return [f"{e.get('cur')} {e.get('name')}" for e in hi if a <= e.get("t", 0) < b and e.get("cur") in ccy.get(sym, ())]
    return at


def main():
    os.makedirs(SDIR, exist_ok=True)
    if not os.path.exists(FW.LOG):
        print("sim: няма лог на forward теста (първо python -m fx_engine.forward)")
        return
    rows = [json.loads(x) for x in open(FW.LOG, encoding="utf-8").read().splitlines() if x.strip()]
    state = FW._load(ACC, {})
    fst = FW._load(FW.STATE, {})
    if not state or state.get("forward_start") != fst.get("start"):
        state = {"start": rows[0]["t_eval"] if rows else None, "forward_start": fst.get("start"), "accounts": {},
                 "capital": CAPITAL}
    last = state.get("last_eval")
    new = [r for r in rows if last is None or r["t_eval"] > last]
    ev = _events_fn()
    for r in new:
        apply_row(state, r, FW._spread_at, ev)
    nsym = fst.get("n_sym") or 8
    state["n_sym"] = nsym
    state["updated"] = str(pd.Timestamp.now(tz="UTC").floor("s"))
    state["equity_bps"] = {src: round(equity_bps(a, nsym), 3) for src, a in state["accounts"].items()}
    with open(ACC, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"))
    eng = state["accounts"].get(FW.ENGINE)
    print(f"sim: {len(new)} нови часа, {len(state['accounts'])} сметки; "
          f"сделки общо {sum(a['n'] for a in state['accounts'].values())}"
          + (f"; двигател {eng['n']} сделки, отворени {len(eng['open'])}" if eng else ""))


if __name__ == "__main__":
    main()
