#!/usr/bin/env python3
"""Пуска всички FVG/ICT стратегии на всички пазари. Параметри: избрани само на 2019-2022 (общо за всички
пазари, за да няма напасване по пазар). Отчита 2023-2026 out-of-sample, бруто/нето, контрола със случайна
посока и 2x разходи.  python fvg/run.py -> fvg/results.json"""
import itertools, json, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E

IS_YEARS = range(2019, 2023)
OOS_YEARS = range(2023, 2027)
SYMS = [s for s in E.COST if os.path.isdir(f"{E.ROOT}/data/m5fx/{s}")]


def grid(spec):
    keys = list(spec)
    for v in itertools.product(*[spec[k] for k in keys]):
        yield dict(zip(keys, v))


def main():
    t0 = time.time()
    data = {s: E.load(s) for s in SYMS}
    print("loaded", {s: len(d) for s, d in data.items()}, round(time.time() - t0), "s", flush=True)
    out = {"syms": SYMS, "strategies": {}}
    for name, (fn, spec) in E.STRATS.items():
        cache = {}
        rows = []
        for p in grid(spec):
            key = tuple(sorted((k, v) for k, v in p.items() if k not in ("rr", "exit")))
            if key not in cache:
                cache[key] = {s: fn(d, p) for s, d in data.items()}
            tr = []
            for s, d in data.items():
                tr += [x for x in E.sim(d, cache[key][s], p, E.COST[s]) if x[0] in IS_YEARS]
            st = E.stats(tr)
            rows.append((p, st))
            print(f"  {name} {p} IS n={st['n']} avgR={st['avgR']:+.3f} gross={st['avgR_gross']:+.3f}", flush=True)
        ok = [r for r in rows if r[1]["n"] >= 200] or rows
        best_p, best_is = max(ok, key=lambda r: r[1]["avgR"])
        key = tuple(sorted((k, v) for k, v in best_p.items() if k not in ("rr", "exit")))
        res = {"params": best_p, "is": best_is, "grid_is": [[p, st["avgR"], st["n"]] for p, st in rows],
               "oos": {}, "oos_gross_avgR": {}, "oos_random": {}, "oos_2xcost": {}, "years": {}}
        all_oos, all_rand, all_2x = [], [], []
        rng = np.random.default_rng(7)
        for s, d in data.items():
            st_all = E.sim(d, cache[key][s], best_p, E.COST[s])
            oos = [x for x in st_all if x[0] in OOS_YEARS]
            rand = [x for x in E.sim(d, cache[key][s], best_p, E.COST[s], flip=True, rng=rng) if x[0] in OOS_YEARS]
            two = [x for x in E.sim(d, cache[key][s], best_p, 2 * E.COST[s]) if x[0] in OOS_YEARS]
            res["oos"][s] = E.stats(oos)
            res["oos_random"][s] = E.stats(rand)
            res["oos_2xcost"][s] = E.stats(two)
            res["years"][s] = {int(y): E.stats([x for x in st_all if x[0] == y]) for y in range(2019, 2027)}
            all_oos += oos; all_rand += rand; all_2x += two
        for gname in ["FX", "Злато", "Индекси"]:
            gs = [s for s in data if E.GROUP[s] == gname]
            tr = [x for s in gs for x in E.sim(data[s], cache[key][s], best_p, E.COST[s]) if x[0] in OOS_YEARS]
            res["oos"]["група " + gname] = E.stats(tr)
        res["oos"]["ОБЩО"] = E.stats(all_oos)
        res["oos_random"]["ОБЩО"] = E.stats(all_rand)
        res["oos_2xcost"]["ОБЩО"] = E.stats(all_2x)
        # пермутационен тест: колко често случайна посока (същите входове, стопове, цели) дава >= реалния резултат
        sims = []
        for k in range(200):
            r2 = np.random.default_rng(1000 + k); tot = []
            for s, d in data.items():
                tot += [x[2] for x in E.sim(d, cache[key][s], best_p, E.COST[s], flip=True, rng=r2) if x[0] in OOS_YEARS]
            sims.append(np.mean(tot) if tot else 0)
        res["perm_p"] = float(np.mean(np.array(sims) >= res["oos"]["ОБЩО"]["avgR"]))
        out["strategies"][name] = res
        o = res["oos"]["ОБЩО"]
        print(f"== {name} best {best_p}: IS avgR {best_is['avgR']:+.3f} | OOS n={o['n']} avgR={o['avgR']:+.3f} "
              f"gross={o['avgR_gross']:+.3f} wr={o['wr']:.0%} eq=${o['eq']:.0f} p={res['perm_p']:.2f}", flush=True)
    json.dump(out, open(f"{E.ROOT}/fvg/results.json", "w"), ensure_ascii=False, indent=1, default=float)
    print("done", round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
