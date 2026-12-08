#!/usr/bin/env python3
"""Пише fx_engine/RESULTS.md от data/fx_engine/report.json (автоматично, без LLM): python -m fx_engine.results_md"""
import json
import os

from . import config as C
from .modules import MODULES


def f(x, d=2):
    return "-" if x is None else f"{x:+.{d}f}"


def p(x):
    return "-" if x is None else f"{x * 100:+.1f}%"


def main():
    r = json.load(open(os.path.join(C.OUT, "report.json")))
    per = r["periods"]
    fam = {k: v[1] for k, v in MODULES.items()}
    mods = sorted(r["modules"], key=lambda m: -m["oos"]["sharpe"])
    real = [m for m in mods if m["module"] != "random"]
    rnd = next((m for m in mods if m["module"] == "random"), None)
    c = r["combined"]
    fu = c["fused"]
    L = []
    L.append("# Резултати от изследването (генерирани автоматично)\n")
    L.append(f"Обновено: {r['generated']}. Данни до {per['last'][:16]} UTC. Пробвани комбинации: {r['n_trials']}. "
             f"In-sample: {per['start'][:4]}-{int(per['is_end'][:4]) - 1}, out-of-sample: {per['is_end'][:4]}-днес, "
             f"walk-forward от {per['wf_start'][:4]}. Всички числа са **след** спред, комисионна, приплъзване и суап.\n")
    n_pos = sum(1 for m in real if m["oos"]["sharpe"] > 0)
    n_pass = sum(1 for m in real if m["status"].startswith("ПРЕМИНАВА"))
    n_dub = sum(1 for m in real if m["status"].startswith("СЪМН"))
    L.append("## Накратко\n")
    L.append(f"* {n_pos} от {len(real)} модула/интервала са на печалба out-of-sample; Скептикът пуска **{n_pass}**, "
             f"съмнителни {n_dub}, отхвърля {len(real) - n_pass - n_dub}.")
    acc = r.get("account", 10000.0)

    def usd(k):
        cv = c[k].get("curve") or [[None, 0.0]]
        return f"${acc * (1 + cv[-1][1]):,.0f}".replace(",", " ")
    tmin = r.get("model_now", {}).get("t_min")
    L.append(f"* **Обединеният двигател (строг Скептик, праг t ≥ {tmin})** в walk-forward от {per['wf_start'][:4]}: Sharpe **{f(fu['wf']['sharpe'])}**, "
             f"{fu['wf'].get('trades', '-')} сделки, $10 000 → **{usd('fused')}**. Ако нито един модул не мине прага, двигателят не търгува.")
    if "loose" in c:
        lo = c["loose"]
        L.append(f"* Старата версия v1 (праг t ≥ 1, без поправка за многото опити): Sharpe **{f(lo['wf']['sharpe'])}**, годишно {p(lo['wf']['ret_pa'])}, "
                 f"{lo['wf'].get('trades', '-')} сделки, $10 000 → **{usd('loose')}**; само 2022+: Sharpe {f(lo['holdout']['sharpe'])}; "
                 f"+1 час: {f(lo.get('delay_sharpe'))}; 2× разходи: {f(lo.get('cost2_sharpe'))}.")
    L.append(f"* За сравнение (същия период): равни тегла {f(c['equal']['wf']['sharpe'])} ({usd('equal')}), "
             f"„най-добрият модул от миналото“ {f(c['best']['wf']['sharpe'])} ({usd('best')}), купи-и-дръж {f(c['buyhold']['wf']['sharpe'])} ({usd('buyhold')}).")
    nl = r.get("null")
    if nl:
        above = [m for m in real if m["oos"].get("sharpe_gross", -9) > nl["gross_p95"]]
        L.append(f"* Контролна група от 20 стратегии със случайни сделки: OOS Sharpe преди разходи медиана {f(nl['gross_p50'])}, 95-ти перцентил {f(nl['gross_p95'])} "
                 f"(след разходи {f(nl['net_p50'])} / {f(nl['net_p95'])}). Над 95-ия перцентил преди разходи: {len(above)} от {len(real)} модула"
                 + (f" ({', '.join(fam[m['module']] + ' ' + m['tf'] for m in above)})." if above else "."))
    if rnd:
        L.append(f"* Контрола: случайни входове OOS Sharpe {f(rnd['oos']['sharpe'])} (бруто {f(rnd['oos']['sharpe_gross'])}): толкова струват разходите.")
    ok = fu["wf"]["sharpe"] > 0.5 and (fu.get("dsr") or 0) > 0.95 and fu["wf"].get("trades", 0) > 0
    L.append("* **Извод:** " + ("двигателят минава статистическия праг в бектеста; нужни са месеци paper търговия преди каквото и да е доверие."
                                 if ok else "няма надеждно доказано предимство. Системата не е готова за реални пари и не трябва да се продава като печеливша.") + "\n")
    L.append("## Всеки модул (параметър, избран само in-sample)\n")
    L.append("| Модул | Инт. | Параметър | Вярност | IS Sharpe | OOS Sharpe | OOS бруто | OOS год. | $10 000 → (OOS) | Сделки OOS | Разходи x | +1 час | DSR | p | Бие случайни | Присъда |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    mc = r.get("module_curves_oos", {})
    for m in mods:
        o = m["oos"]
        cv = mc.get(f"{m['module']} {m['tf']}") or [[None, 0.0]]
        np_ = m.get("null_pct")
        L.append(f"| {fam[m['module']]} | {m['tf']} | `{m['param']}` | {m.get('fidelity', '-')} | {f(m['is']['sharpe'])} | {f(o['sharpe'])} | {f(o['sharpe_gross'])} | "
                 f"{p(o['ret_pa'])} | ${r.get('account', 10000.0) * (1 + cv[-1][1]):,.0f} | {o.get('trades', '-')} | {m['breakeven_cost'] if m['breakeven_cost'] is not None else '-'} | "
                 f"{f(m['delay_sharpe'])} | {m['dsr'] if m['dsr'] is not None else '-'} | {m['boot_p'] if m['boot_p'] is not None else '-'} | "
                 f"{'-' if np_ is None else f'{np_ * 100:.0f}%'} | {m['status']} |")
    L.append("\n„Вярност“ = доколко правилата следват описаната методология (виж AUDIT.md). „Бие случайни“ = какъв дял от 20-те случайни стратегии модулът бие преди разходи (нужно ≥ 95%). „Разходи x“ = бруто печалба / разходи (под 1 = губи дори преди суапа). „+1 час“ = OOS Sharpe при 1 час закъснение. "
             "DSR = Deflated Sharpe Ratio (вероятност резултатът да не е случаен след всички опити; праг 0.95).\n")
    L.append("## Всеки модул сам в същия walk-forward\n")
    L.append("| Модул | Инт. | Sharpe | Годишно | Макс. спад |")
    L.append("|---|---|---|---|---|")
    for m in r["per_module_wf"]:
        L.append(f"| {fam[m['module']]} | {m['tf']} | {f(m['sharpe'])} | {p(m['ret_pa'])} | {m['maxdd'] * 100:.1f}% |")
    L.append(f"| **Обединен двигател** | | **{f(fu['wf']['sharpe'])}** | {p(fu['wf']['ret_pa'])} | {fu['wf']['maxdd'] * 100:.1f}% |\n")
    L.append("## Обединеният двигател по години и по режими\n")
    yrs = sorted(fu["by_year"])
    L.append("| Система | " + " | ".join(yrs) + " |")
    L.append("|---|" + "---|" * len(yrs))
    for name, k in (("Обединен (строг)", "fused"), ("v1 (хлабав праг)", "loose"), ("Равни тегла", "equal"), ("Най-добрият от миналото", "best"), ("Купи и дръж", "buyhold")):
        if k in c:
            L.append(f"| {name} | " + " | ".join(p(c[k]["by_year"].get(y)) for y in yrs) + " |")
    L.append("\nWF Sharpe по режими: " + ", ".join(f"{k}: {f(v)}" for k, v in fu.get("by_regime", {}).items()) + "\n")
    L.append("## Какво каза Скептикът (най-важното)\n")
    for m in real[:8]:
        if m["notes"]:
            L.append(f"* **{fam[m['module']]} {m['tf']}**: " + "; ".join(n[1] for n in m["notes"]))
    la_bad = [m for m in mods if not m["lookahead"]["ok"]]
    L.append(f"* Look-ahead тест: {'всички модули минават' if not la_bad else 'ГРЕШКА в ' + ', '.join(m['module'] + ' ' + m['tf'] for m in la_bad)} "
             f"({sum(m['lookahead']['checked'] for m in mods)} проверки).\n")
    if r.get("wf_history"):
        L.append("## История на walk-forward (всеки 6 месеца, $ върху $10 000)\n")
        L.append("| Търговия | Обучение | Строг: модули | Строг $ | v1: модули | v1 $ | v1 сделки |")
        L.append("|---|---|---|---|---|---|---|")
        for h in r["wf_history"]:
            sl = lambda a: ", ".join(f"{x['module']} {x['tf']}" for x in a) or "нищо"
            L.append(f"| {h['refit'][:10]} .. {h.get('to', '')[:10]} | {h['train']} | {sl(h.get('streams', []))} | {h.get('usd', 0):+.2f} | "
                     f"{sl(h.get('loose_streams', []))} | {h.get('loose_usd', 0):+.2f} | {h.get('loose_trades', 0)} |")
        L.append("")
    last = r["wf_history"][-1] if r["wf_history"] else None
    if last:
        L.append(f"## Текущ модел за paper търговията (обучение {r['model_now']['from']} .. {r['model_now']['to']})\n")
        if r["model_now"]["streams"]:
            for s in r["model_now"]["streams"]:
                L.append(f"* {fam[s['module']]} {s['tf']} `{s['param']}`: Sharpe {f(s['sr'])}, t {s['t']}, тегла по режим {s['w']}, инструменти: {' '.join(s['allowed'])}")
        else:
            L.append("* Нито един модул не минава филтъра на скептика: paper ботът стои вън от пазара.")
        L.append("")
    L.append("## Данни\n")
    L.append("| Инструмент | от | до | H1 бара | дупки > 4 дни | медианен спред |")
    L.append("|---|---|---|---|---|---|")
    for s, i in r["instruments"].items():
        L.append(f"| {i['name']} | {i['from']} | {i['to'][:10]} | {i['bars']} | {i.get('gaps', '-')} | {i['spread_median']:.5g} |")
    txt = "\n".join(L) + "\n"
    txt = txt.replace("$10,", "$10 ").replace("$9,", "$9 ").replace("$8,", "$8 ").replace("$7,", "$7 ").replace("$6,", "$6 ").replace("$5,", "$5 ").replace("$4,", "$4 ").replace("$11,", "$11 ").replace("$12,", "$12 ")
    with open(os.path.join(os.path.dirname(__file__), "RESULTS.md"), "w", encoding="utf-8") as fh:
        fh.write(txt)
    print("RESULTS.md готов")


if __name__ == "__main__":
    main()
