"""Централният двигател: обединява модулите според режима и надеждността им.

fit(): само върху обучителния прозорец (без поглед напред):
  - за всеки модул/интервал избира параметъра с най-добър Sharpe (общо за 8-те инструмента);
  - Skeptic филтър: t-stat >= праг с корекция за многото кандидати (Bonferroni, 10%; ~2.7 за 30 кандидата;
    версия 1 ползваше 1.0 - това пропуска ~16% от безполезните модули по чиста случайност),
    разходите могат да нараснат поне BE_MIN пъти, без look-ahead грешка;
  - тегло за всеки режим = max(0, Sharpe в този режим) * доверие (брой сделки);
  - инструментът се изключва за модула, ако там модулът е губил (Sharpe < SYM_MIN).
combine(): на всеки бар претеглено гласуване -> позиция с хистерезис; вето при противоречие.
"""
import numpy as np
import pandas as pd

T_MIN = 1.0          # старият (хлабав) праг - оставен за сравнение
T_STRICT = None      # строг праг: Bonferroni за броя кандидати (сметнат във fit), виж AUDIT.md
BE_MIN = 1.25
SYM_MIN = -0.3
ENTER, EXIT = 0.30, 0.10
CONFLICT = 0.35


def _sr(x):
    x = np.asarray(x, dtype=float)
    s = x.std()
    return float(x.mean() / s * np.sqrt(252)) if s > 0 and len(x) > 20 else 0.0


def _t(x):
    x = np.asarray(x, dtype=float)
    s = x.std()
    return float(x.mean() / s * np.sqrt(len(x))) if s > 0 and len(x) > 20 else 0.0


def bonferroni_t(n_candidates, alpha=0.10):
    """t-праг, над който поне един от n кандидата би минал по случайност само с вероятност alpha."""
    from statistics import NormalDist
    return NormalDist().inv_cdf(1 - alpha / max(n_candidates, 1))


def fit(pooled, per_sym, lookahead_ok, t0, t1, exclude=("random",), gate=True, t_min=None):
    """pooled[(m, tf, pk)] = DataFrame (дни x колони pnl, gross, cost, r0..r3, ntr) средно за инструментите.
    per_sym[(m, tf, pk)][sym] = същото за един инструмент. Връща модела (dict)."""
    model = {"from": str(t0.date()), "to": str(t1.date()), "streams": [], "rejected": []}
    groups = {}
    for (m, tf, pk) in pooled:
        groups.setdefault((m, tf), []).append(pk)
    if t_min is None:
        t_min = bonferroni_t(len([g for g in groups if g[0] not in exclude]))
    model["t_min"] = round(t_min, 2)
    for (m, tf), pks in sorted(groups.items()):
        best, best_sr = None, -9
        for pk in pks:
            d = pooled[(m, tf, pk)]
            w = d[(d.index >= t0) & (d.index < t1)]
            sr = _sr(w["pnl"])
            if sr > best_sr:
                best, best_sr, bw = pk, sr, w
        if best is None or len(bw) < 120:
            continue
        t = _t(bw["pnl"])
        cost = float(bw["cost"].sum())
        be = float(bw["gross"].sum() / cost) if cost > 0 else 9.0
        reason = None
        if m in exclude:
            reason = "контролна група"
        elif not lookahead_ok.get((m, tf), True):
            reason = "look-ahead грешка"
        elif gate and t < t_min:
            reason = f"t-stat {t:.2f} < {t_min:.2f} (праг за {len(groups) - 1} кандидата)"
        elif gate and be < BE_MIN:
            reason = f"разходи: печалба/разходи {be:.2f} < {BE_MIN}"
        if reason:
            model["rejected"].append({"module": m, "tf": tf, "param": best, "sr": round(best_sr, 2), "t": round(t, 2), "why": reason})
            continue
        trades = float(bw["ntr"].sum())
        conf = min(1.0, trades / 300.0)
        wr = [round(max(0.0, _sr(bw[f"r{r}"])) * conf, 4) if gate else 1.0 for r in range(4)]
        syms = {}
        for sym, ds in per_sym[(m, tf, best)].items():
            ws = ds[(ds.index >= t0) & (ds.index < t1)]
            syms[sym] = round(_sr(ws["pnl"]), 2)
        allowed = [s for s, v in syms.items() if v >= SYM_MIN] if gate else list(syms)
        model["streams"].append({"module": m, "tf": tf, "param": best, "sr": round(best_sr, 2), "t": round(t, 2),
                                 "breakeven": round(be, 2), "w": wr, "sym_sr": syms, "allowed": allowed})
    return model


def combine(tgts, regime, model, sym, gate=True, explain=False):
    """tgts[(m, tf, pk)] = масив позиции на H1 решетката на sym; regime = масив режими (-1..3)."""
    n = len(regime)
    num = np.zeros(n)
    den = np.zeros(n)
    lw = np.zeros(n)
    sw = np.zeros(n)
    used = []
    for s in model["streams"]:
        if sym not in s["allowed"]:
            continue
        x = tgts.get((s["module"], s["tf"], s["param"]))
        if x is None:
            continue
        w = np.array(s["w"] + [0.0])[regime]          # режим -1 -> тегло 0
        x = np.sign(x)
        num += w * x
        den += w
        lw += w * (x > 0)
        sw += w * (x < 0)
        used.append(s)
    e = np.divide(num, den, out=np.zeros(n), where=den > 0)
    conflict = (np.minimum(lw, sw) > CONFLICT * (lw + sw)) & (den > 0) if gate else np.zeros(n, bool)
    out = np.zeros(n)
    p = 0.0
    for i in range(n):
        if conflict[i]:
            p = 0.0
        elif p != 0 and (np.sign(e[i]) != p or abs(e[i]) < EXIT):
            p = 0.0
        if p == 0 and not conflict[i] and abs(e[i]) >= ENTER:
            p = float(np.sign(e[i]))
        out[i] = p
    if explain:
        return out, e, conflict, used
    return out
