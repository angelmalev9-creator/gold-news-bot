"""Фундаментален + технически анализ и вероятностна прогноза по таймфрейм.

Идеята: всеки фактор дава оценка от -1 (мечи) до +1 (бичи) и текстов аргумент.
Факторите са групирани; теглото на всяка група зависи от таймфрейма
(за 1 седмица тежи техниката и новините, за 3 години – оценката, растежът
и качеството на бизнеса). Сборната оценка измества очаквания ход спрямо
историческата волатилност, за да получим диапазон и вероятност за ръст.
Това е ориентир, не гаранция.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

TIMEFRAMES = {
    "1w": {"label": "1 седмица", "days": 5},
    "1m": {"label": "1 месец", "days": 21},
    "3m": {"label": "3 месеца", "days": 63},
    "6m": {"label": "6 месеца", "days": 126},
    "1y": {"label": "1 година", "days": 252},
    "3y": {"label": "3 години", "days": 756},
}

GROUPS = {
    "tech": "Тренд и импулс (графика)",
    "news": "Новинарски фон",
    "earn": "Печалби и ревизии",
    "analysts": "Анализатори",
    "growth": "Растеж",
    "value": "Оценка (евтина/скъпа)",
    "quality": "Качество на бизнеса",
    "balance": "Финансово здраве",
}

#            tech  news  earn  anal  grow  value qual  bal
WEIGHTS = {
    "1w": [0.45, 0.25, 0.10, 0.05, 0.05, 0.03, 0.04, 0.03],
    "1m": [0.38, 0.15, 0.15, 0.10, 0.07, 0.06, 0.05, 0.04],
    "3m": [0.25, 0.08, 0.17, 0.15, 0.12, 0.10, 0.08, 0.05],
    "6m": [0.18, 0.04, 0.12, 0.18, 0.15, 0.15, 0.11, 0.07],
    "1y": [0.10, 0.02, 0.08, 0.18, 0.18, 0.21, 0.14, 0.09],
    "3y": [0.05, 0.00, 0.04, 0.10, 0.23, 0.26, 0.19, 0.13],
}

MARKET_DRIFT = 0.07  # исторически среден годишен ръст на акциите (~7%)

POS = set("""beat beats surge surges soar soars jump jumps rally rallies upgrade upgraded upgrades record raises raised
strong growth gain gains outperform outperforms bullish profit profits tops exceeds exceeded approval approved
partnership wins win expands expansion higher rises rise boost boosts optimistic breakthrough buyback dividend
accelerates rebound rebounds climbs climb""".split())
NEG = set("""miss misses missed plunge plunges falls fall drop drops slump slumps downgrade downgraded downgrades cut cuts
lawsuit sued probe investigation recall weak loss losses bearish warning warns lower layoffs decline declines
tumble tumbles sinks sink fraud delay delays halt halted fine fined antitrust concern concerns slows slowdown
bankruptcy default crash crashes slashes slashed resigns plummets""".split())


# ---------------- помощни ----------------
def num(x):
    try:
        if x is None:
            return None
        x = float(x)
        return None if math.isnan(x) or math.isinf(x) else x
    except Exception:
        return None


def lin(x, bad, good):
    """Линейно x -> [-1, 1]; bad дава -1, good дава +1 (работи и обратно)."""
    if x is None:
        return None
    t = (x - bad) / (good - bad)
    return max(-1.0, min(1.0, 2 * t - 1))


def pct(x, d=1):
    return "—" if x is None else f"{x * 100:+.{d}f}%".replace("+-", "-")


def pctp(x, d=1):
    return "—" if x is None else f"{x * 100:.{d}f}%"


def f2(x, d=2):
    return "—" if x is None else f"{x:,.{d}f}".replace(",", " ")


def big(x):
    if x is None:
        return "—"
    a = abs(x)
    for div, s in ((1e12, " трлн"), (1e9, " млрд"), (1e6, " млн")):
        if a >= div:
            return f"{x / div:.2f}{s}"
    return f"{x:,.0f}".replace(",", " ")


def norm_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def sma(a, n):
    return sum(a[-n:]) / n if len(a) >= n else None


def rsi(c, n=14):
    if len(c) < n + 1:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, n + 1):
        d = c[i] - c[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(c)):
        d = c[i] - c[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def F(name, score, value, text):
    return {"name": name, "score": None if score is None else round(score, 3), "value": value, "text": text}


# ---------------- новини ----------------
def news_sentiment(title: str, summary: str = "") -> int:
    words = re.findall(r"[a-z]+", f"{title} {summary[:200]}".lower())
    p = sum(w in POS for w in words)
    n = sum(w in NEG for w in words)
    return (p > n) - (n > p)


def _parse_time(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


# ---------------- групи фактори ----------------
def tech_factors(closes, price, tf, vol):
    out = []
    s50, s200, s20 = sma(closes, 50), sma(closes, 200), sma(closes, 20)
    if s50 and s200:
        a = lin(price / s50 - 1, -0.08, 0.08) * 0.5
        b = 0.5 if s50 > s200 else -0.5
        cross = "„златен кръст“ – 50-дневната е над 200-дневната (дългосрочен възходящ тренд)" if s50 > s200 \
            else "„смъртен кръст“ – 50-дневната е под 200-дневната (дългосрочен низходящ тренд)"
        out.append(F("Тренд (средни цени)", a + b, f"{pct(price / s50 - 1)} спрямо SMA50",
                     f"Цената е {'над' if price > s50 else 'под'} 50-дневната средна ({f2(s50)}); {cross}."))
    elif s20:
        out.append(F("Тренд (средни цени)", lin(price / s20 - 1, -0.06, 0.06), f"{pct(price / s20 - 1)} спрямо SMA20",
                     "Малко история – гледаме само 20-дневната средна."))

    look = {"1w": 21, "1m": 63, "3m": 126}.get(tf, 252)
    if len(closes) > look + 1 and vol:
        if look == 252:
            ret = closes[-22] / closes[-look] - 1
            lbl = "12 месеца (без последния)"
        else:
            ret = closes[-1] / closes[-look] - 1
            lbl = {21: "1 месец", 63: "3 месеца", 126: "6 месеца"}[look]
        z = ret / (vol * math.sqrt(look / 252))
        out.append(F("Импулс", lin(z, -1.5, 1.5), f"{pct(ret)} за {lbl}",
                     f"Ръстът/спадът за последните {lbl} е {abs(z):.1f} пъти типичното колебание за такъв период – "
                     + ("силен импулс нагоре; акциите с импулс често продължават посоката си." if z > 0.5 else
                        "слаб импулс надолу – продавачите доминират." if z < -0.5 else "неутрален импулс.")))

    r = rsi(closes[-120:]) if len(closes) > 30 else None
    if r is not None:
        if r >= 75:
            s, t = -0.8, "силно „пренакупена“ – след такива нива често идва откат"
        elif r >= 70:
            s, t = -0.4, "„пренакупена“ – възможна краткосрочна корекция"
        elif r <= 25:
            s, t = 0.8, "силно „препродадена“ – чест е отскок нагоре"
        elif r <= 30:
            s, t = 0.4, "„препродадена“ – възможен отскок"
        else:
            s, t = (r - 50) / 50 * 0.4, "в нормална зона"
        if tf in ("1y", "3y"):
            s *= 0.3
        out.append(F("RSI (14)", s, f"{r:.0f}", f"RSI е {r:.0f} – {t}."))
    return out


def news_factors(news_list, annotated):
    now = datetime.now(timezone.utc)
    p = n = cnt = 0
    for a in news_list:
        d = _parse_time(a.get("time"))
        snt = news_sentiment(a.get("title", ""), a.get("summary", ""))
        annotated.append({**a, "sentiment": snt})
        if d and now - d > timedelta(days=10):
            continue
        cnt += 1
        p += snt > 0
        n += snt < 0
    if cnt == 0:
        return []
    s = (p - n) / (p + n + 2)
    return [F("Тон на заглавията", s * 1.5, f"{p} ➚ / {n} ➘ от {cnt}",
              f"От {cnt} новини за последните 10 дни {p} звучат позитивно и {n} негативно (автоматична оценка по ключови думи – "
              "прочети ги сам, тя е груба).")]


def earn_factors(fd, info):
    out = []
    eh = fd.get("earningsHistory") or []
    sp = [num(r.get("surprisePercent")) for r in eh if num(r.get("surprisePercent")) is not None][-4:]
    if sp:
        sp = [x / 100 if abs(x) > 2 else x for x in sp]
        avg = sum(sp) / len(sp)
        beats = sum(x > 0 for x in sp)
        s = lin(avg, -0.05, 0.05) * 0.6 + (beats - len(sp) / 2) / (len(sp) / 2) * 0.4
        out.append(F("Изненади в отчетите", s, f"{beats}/{len(sp)} над очакванията",
                     f"В последните {len(sp)} отчета компанията е надминала очакванията за печалба {beats} пъти, "
                     f"средно с {pct(avg)}. Редовните „изненади“ нагоре обикновено подкрепят цената."))
    rev = fd.get("epsRevisions") or []
    row = next((r for r in rev if r.get("_idx") in ("+1y", "0y")), None)
    if row:
        up = num(row.get("upLast30days")) or 0
        dn = num(row.get("downLast30days")) or num(row.get("downLast30Days")) or 0
        if up + dn > 0:
            out.append(F("Ревизии на прогнозите", (up - dn) / (up + dn + 1), f"{int(up)} нагоре / {int(dn)} надолу",
                         f"За последните 30 дни анализаторите са повишили прогнозата си за печалбата {int(up)} пъти и са я "
                         f"понижили {int(dn)} пъти. Посоката на ревизиите е един от най-силните краткосрочни сигнали."))
    fe, te = num(info.get("forwardEps")), num(info.get("trailingEps"))
    if fe is not None and te and te > 0:
        g = fe / te - 1
        out.append(F("Очакван ръст на печалбата/акция", lin(g, -0.1, 0.2), pct(g),
                     f"Очакваната печалба на акция за следващите 12 мес. ({f2(fe)}) е {pct(g)} спрямо последните 12 мес. ({f2(te)})."))
    return out


def analyst_factors(fd, info, price):
    out = []
    tm = num(info.get("targetMeanPrice"))
    n = info.get("numberOfAnalystOpinions")
    if tm and price:
        up = tm / price - 1
        out.append(F("Целева цена", lin(up, -0.1, 0.3), f"{f2(tm)} ({pct(up)})",
                     f"Средната 12-месечна целева цена на {n or 'няколко'} анализатори е {f2(tm)} – {pct(up)} от текущата "
                     f"(диапазон {f2(num(info.get('targetLowPrice')))}–{f2(num(info.get('targetHighPrice')))})."))
    rm = num(info.get("recommendationMean"))
    if rm:
        word = "Силно купувай" if rm <= 1.5 else "Купувай" if rm <= 2.2 else "Задръж" if rm <= 3.2 else "Продавай"
        out.append(F("Консенсус препоръка", lin(-rm, -3.5, -1.5), f"{rm:.2f} ({word})",
                     f"Средната препоръка е {rm:.2f} по скала 1 (силно купувай) – 5 (продавай), т.е. „{word}“."))
    recs = {r.get("period"): r for r in fd.get("recommendations") or []}
    a, b = recs.get("0m"), recs.get("-2m") or recs.get("-1m")
    if a and b:
        def share(r):
            tot = sum(num(r.get(k)) or 0 for k in ("strongBuy", "buy", "hold", "sell", "strongSell"))
            return ((num(r.get("strongBuy")) or 0) + (num(r.get("buy")) or 0)) / tot if tot else None
        sa, sb = share(a), share(b)
        if sa is not None and sb is not None:
            d = sa - sb
            out.append(F("Промяна в нагласите", lin(d, -0.15, 0.15), f"{pctp(sa, 0)} „купувай“ ({pct(d, 0)})",
                         f"Делът на препоръките „купувай“ е {pctp(sa, 0)} спрямо {pctp(sb, 0)} преди 1–2 месеца."))
    return out


def growth_factors(fd, info):
    out = []
    rg, eg = num(info.get("revenueGrowth")), num(info.get("earningsGrowth"))
    if rg is not None:
        out.append(F("Ръст на приходите", lin(rg, -0.05, 0.20), pct(rg),
                     f"Приходите в последното тримесечие са {pct(rg)} спрямо година по-рано."))
    if eg is not None:
        out.append(F("Ръст на печалбата", lin(eg, -0.15, 0.30), pct(eg),
                     f"Печалбата в последното тримесечие е {pct(eg)} спрямо година по-рано."))
    ann = [a for a in fd.get("annual") or [] if num(a.get("revenue"))]
    if len(ann) >= 3 and ann[0]["revenue"] > 0:
        yrs = len(ann) - 1
        cagr = (ann[-1]["revenue"] / ann[0]["revenue"]) ** (1 / yrs) - 1
        out.append(F("Ръст на приходите (няколко години)", lin(cagr, -0.02, 0.15), f"{pct(cagr)}/год.",
                     f"От {ann[0]['year']} до {ann[-1]['year']} приходите растат средно с {pct(cagr)} годишно – "
                     "по-надежден показател от едно тримесечие."))
    return out


def value_factors(info, price):
    out = []
    fpe, tpe = num(info.get("forwardPE")), num(info.get("trailingPE"))
    pe = fpe or tpe
    if pe is not None and pe > 0:
        out.append(F("P/E (цена/печалба)", lin(-pe, -40, -12), f"{pe:.1f}" + (" (бъдещ)" if fpe else ""),
                     f"Плащаш {pe:.1f}$ за всеки 1$ годишна печалба. Под ~15 е евтино за средна компания, над ~35 – скъпо, "
                     "освен ако растежът е много висок."))
    elif num(info.get("trailingEps")) is not None and num(info.get("trailingEps")) < 0:
        out.append(F("P/E (цена/печалба)", -0.6, "на загуба", "Компанията е на загуба – цената се крепи само на очаквания за бъдещето."))
    peg = num(info.get("pegRatio")) or num(info.get("trailingPegRatio"))
    if peg is not None and peg > 0:
        out.append(F("PEG (P/E спрямо растеж)", lin(-peg, -2.5, -1.0), f"{peg:.2f}",
                     f"PEG {peg:.2f}: около 1 означава, че цената е „справедлива“ спрямо растежа; над 2 – плащаш скъпо за растежа."))
    mc, fcf = num(info.get("marketCap")), num(info.get("freeCashflow"))
    if mc and fcf is not None:
        if fcf > 0:
            pf = mc / fcf
            out.append(F("Цена / свободен паричен поток", lin(-pf, -45, -12), f"{pf:.1f}",
                         f"Доходност от свободен паричен поток {pctp(1 / pf)} – колко реални пари генерира бизнесът спрямо цената му."))
        else:
            out.append(F("Цена / свободен паричен поток", -0.7, "отрицателен", "Компанията гори пари (отрицателен свободен паричен поток)."))
    ev = num(info.get("enterpriseToEbitda"))
    if ev is not None and ev > 0:
        out.append(F("EV/EBITDA", lin(-ev, -25, -8), f"{ev:.1f}",
                     f"Стойност на цялата фирма (с дълга) спрямо оперативната печалба: {ev:.1f}. Под ~10 е евтино, над ~20 – скъпо."))
    fv = graham_value(info)
    if fv and price:
        d = fv / price - 1
        out.append(F("Груба справедлива стойност", lin(d, -0.35, 0.35) * 0.7, f"{f2(fv)} ({pct(d)})",
                     f"По формулата на Греъм (печалба × (8.5 + 2×растеж)) справедливата цена е около {f2(fv)}. "
                     "Това е много грубо – ползвай го само като ориентир."))
    return out


def graham_value(info):
    eps = num(info.get("forwardEps")) or num(info.get("trailingEps"))
    if not eps or eps <= 0:
        return None
    g = num(info.get("earningsGrowth"))
    if g is None:
        g = num(info.get("revenueGrowth"))
    g = max(0.0, min(20.0, (g or 0.05) * 100))
    return eps * (8.5 + 2 * g)


def quality_factors(info):
    out = []
    roe = num(info.get("returnOnEquity"))
    if roe is not None:
        out.append(F("Възвращаемост на капитала (ROE)", lin(roe, 0.0, 0.25), pctp(roe),
                     f"За всеки 100$ собствен капитал компанията изкарва {roe * 100:.0f}$ печалба годишно. Над 15% е добре."))
    om = num(info.get("operatingMargins"))
    if om is not None:
        out.append(F("Оперативен марж", lin(om, 0.0, 0.25), pctp(om),
                     f"От всеки 100$ продажби остават {om * 100:.0f}$ оперативна печалба. Високият марж показва ценова сила."))
    pm = num(info.get("profitMargins"))
    if pm is not None:
        out.append(F("Нетен марж", lin(pm, -0.05, 0.20), pctp(pm), f"Нетната печалба е {pctp(pm)} от приходите."))
    fcf, rev = num(info.get("freeCashflow")), num(info.get("totalRevenue"))
    if fcf is not None and rev:
        m = fcf / rev
        out.append(F("Марж на свободния паричен поток", lin(m, -0.02, 0.15), pctp(m),
                     f"{pctp(m)} от приходите се превръщат в реални свободни пари."))
    return out


def balance_factors(info):
    out = []
    fin = (info.get("sector") or "") == "Financial Services"
    de = num(info.get("debtToEquity"))
    if de is not None and not fin:
        out.append(F("Дълг / капитал", lin(-de, -200, -30), f"{de / 100:.2f}",
                     f"Дългът е {de / 100:.2f} пъти собствения капитал. Под 0.5 е консервативно, над 2 – рисково."))
    cr = num(info.get("currentRatio"))
    if cr is not None and not fin:
        out.append(F("Текуща ликвидност", lin(cr, 0.8, 2.0), f"{cr:.2f}",
                     f"Краткосрочните активи покриват краткосрочните задължения {cr:.2f} пъти (над 1.5 е спокойно)."))
    cash, debt, mc = num(info.get("totalCash")), num(info.get("totalDebt")), num(info.get("marketCap"))
    if cash is not None and debt is not None and mc:
        nc = (cash - debt) / mc
        out.append(F("Нетни пари", lin(nc, -0.4, 0.1), big(cash - debt),
                     f"Пари минус дълг = {big(cash - debt)} ({pct(nc)} от пазарната стойност)."))
    return out


# ---------------- основна функция ----------------
def analyze(fd: dict, tf: str, live_price: float | None = None) -> dict:
    tf = tf if tf in TIMEFRAMES else "3m"
    info = fd.get("info") or {}
    daily = fd.get("daily") or []
    closes = [d["close"] for d in daily]
    price = live_price or num(info.get("currentPrice")) or num(info.get("regularMarketPrice")) or (closes[-1] if closes else None)
    if not price:
        return {"error": "Няма ценови данни за този символ."}

    rets = [math.log(closes[i] / closes[i - 1]) for i in range(max(1, len(closes) - 252), len(closes)) if closes[i - 1] > 0]
    vol = (sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / (len(rets) - 1)) ** 0.5 * math.sqrt(252) if len(rets) > 20 else None
    vol = vol or 0.35

    annotated_news = []
    groups_f = {
        "tech": tech_factors(closes, price, tf, vol),
        "news": news_factors(fd.get("news") or [], annotated_news),
        "earn": earn_factors(fd, info),
        "analysts": analyst_factors(fd, info, price),
        "growth": growth_factors(fd, info),
        "value": value_factors(info, price),
        "quality": quality_factors(info),
        "balance": balance_factors(info),
    }
    w = dict(zip(GROUPS.keys(), WEIGHTS[tf]))
    groups, num_, den, contribs = [], 0.0, 0.0, []
    for k, name in GROUPS.items():
        fs = [f for f in groups_f[k] if f["score"] is not None]
        sc = sum(f["score"] for f in fs) / len(fs) if fs else None
        groups.append({"key": k, "name": name, "weight": w[k], "score": None if sc is None else round(sc, 3),
                       "factors": groups_f[k]})
        if sc is not None and w[k] > 0:
            num_ += w[k] * sc
            den += w[k]
            for f in fs:
                contribs.append((w[k] * f["score"] / len(fs), f, name))
    composite = num_ / den if den else 0.0
    coverage = den / sum(WEIGHTS[tf])
    agree = 0.5
    if contribs:
        tot = sum(abs(c) for c, _, _ in contribs) or 1
        agree = sum(abs(c) for c, _, _ in contribs if (c > 0) == (composite > 0)) / tot

    days = TIMEFRAMES[tf]["days"]
    T = days / 252
    sd = vol * math.sqrt(T)
    exp_log = MARKET_DRIFT * T + composite * 0.35 * sd
    prob_up = norm_cdf(exp_log / sd)
    center = price * math.exp(exp_log)

    if composite > 0.15:
        verdict, vkey = ("Бичи" if composite > 0.35 else "Умерено бичи"), "bull"
    elif composite < -0.15:
        verdict, vkey = ("Мечи" if composite < -0.35 else "Умерено мечи"), "bear"
    else:
        verdict, vkey = "Неутрален", "flat"
    strength = abs(composite) * (0.5 + agree / 2) * coverage
    conf = "висока" if strength > 0.4 else "средна" if strength > 0.18 else "ниска"

    contribs.sort(key=lambda c: c[0], reverse=True)
    pros = [{"name": f["name"], "group": g, "text": f["text"], "value": f["value"]} for c, f, g in contribs if c > 0.005][:5]
    cons = [{"name": f["name"], "group": g, "text": f["text"], "value": f["value"]} for c, f, g in reversed(contribs) if c < -0.005][:5]

    risks = []
    ne = _parse_time(fd.get("nextEarnings"))
    if ne:
        dd = (ne.date() - datetime.now(timezone.utc).date()).days
        if 0 <= dd <= days * 1.45:
            risks.append(f"Отчет за печалбата след ~{dd} дни ({ne.date().isoformat()}) – попада в хоризонта. "
                         "Около отчети цената често прави резки ходове ±5–10% в която и да е посока.")
    beta = num(info.get("beta"))
    if beta is not None and beta > 1.3:
        risks.append(f"Бета {beta:.2f} – акцията се движи по-силно от пазара; при общ спад обикновено пада повече.")
    if vol > 0.45:
        risks.append(f"Висока волатилност ({pctp(vol, 0)} годишно) – диапазонът на възможните цени е широк.")
    sf = num(info.get("shortPercentOfFloat"))
    if sf and sf > 0.1:
        risks.append(f"{pctp(sf)} от акциите в обращение са продадени на късо – възможни резки движения (short squeeze или натиск).")
    if coverage < 0.6:
        risks.append("Липсват част от фундаменталните данни – прогнозата стъпва на по-малко информация.")
    if tf in ("1w", "1m"):
        risks.append("На кратък хоризонт цената е доминирана от шум и общия пазар – фундаментът тежи малко.")

    hz = TIMEFRAMES[tf]["label"]
    summary = (f"За хоризонт {hz} моделът е {verdict.lower()} (оценка {composite:+.2f} от −1 до +1, увереност {conf}). "
               f"Очаквана централна цена ≈ {f2(center)} ({pct(center / price - 1)}), "
               f"а в ~68% от случаите цената би била между {f2(price * math.exp(exp_log - sd))} и {f2(price * math.exp(exp_log + sd))}. "
               f"Изчислена вероятност да е по-високо от сега: {prob_up * 100:.0f}%.")

    return {
        "tf": tf, "label": hz, "days": days, "price": price,
        "composite": round(composite, 3), "verdict": verdict, "verdictKey": vkey,
        "confidence": conf, "agreement": round(agree, 2), "coverage": round(coverage, 2),
        "probUp": round(prob_up, 3), "vol": round(vol, 4),
        "expectedReturn": round(math.exp(exp_log) - 1, 4), "center": center,
        "range1": [price * math.exp(exp_log - sd), price * math.exp(exp_log + sd)],
        "range2": [price * math.exp(exp_log - 2 * sd), price * math.exp(exp_log + 2 * sd)],
        "expLog": exp_log, "sd": sd,
        "summary": summary, "pros": pros, "cons": cons, "risks": risks, "groups": groups,
        "news": annotated_news,
        "fair": {"graham": graham_value(info), "analystMean": num(info.get("targetMeanPrice")),
                 "analystLow": num(info.get("targetLowPrice")), "analystHigh": num(info.get("targetHighPrice")),
                 "analysts": info.get("numberOfAnalystOpinions")},
    }


def profile(fd: dict) -> dict:
    """Ключови показатели и описание на компанията за таблото."""
    info = fd.get("info") or {}
    price = num(info.get("currentPrice")) or num(info.get("regularMarketPrice"))
    dr = num(info.get("dividendRate"))
    M = [
        ("Пазарна капитализация", big(num(info.get("marketCap"))), "Общата пазарна стойност на всички акции."),
        ("P/E (последни 12 мес.)", f2(num(info.get("trailingPE")), 1), "Цена ÷ печалба на акция. Колко години печалба плащаш."),
        ("P/E (бъдещ)", f2(num(info.get("forwardPE")), 1), "Същото, но с очакваната печалба за следващите 12 мес."),
        ("PEG", f2(num(info.get("pegRatio")) or num(info.get("trailingPegRatio"))), "P/E ÷ растеж. ~1 = справедливо."),
        ("Цена / продажби", f2(num(info.get("priceToSalesTrailing12Months"))), "Пазарна стойност ÷ годишни приходи."),
        ("Цена / балансова ст.", f2(num(info.get("priceToBook"))), "Цена ÷ счетоводна стойност на капитала."),
        ("EV/EBITDA", f2(num(info.get("enterpriseToEbitda")), 1), "Стойност на фирмата ÷ оперативна печалба."),
        ("Ръст приходи (г/г)", pct(num(info.get("revenueGrowth"))), "Последно тримесечие спрямо същото миналата година."),
        ("Ръст печалба (г/г)", pct(num(info.get("earningsGrowth"))), "Последно тримесечие спрямо същото миналата година."),
        ("Оперативен марж", pctp(num(info.get("operatingMargins"))), "Колко от продажбите остава като оперативна печалба."),
        ("Нетен марж", pctp(num(info.get("profitMargins"))), "Колко от продажбите остава като чиста печалба."),
        ("ROE", pctp(num(info.get("returnOnEquity"))), "Печалба ÷ собствен капитал."),
        ("Дълг / капитал", f2((num(info.get("debtToEquity")) or 0) / 100) if num(info.get("debtToEquity")) is not None else "—",
         "Колко дълг има на всеки 1$ собствен капитал."),
        ("Свободен паричен поток", big(num(info.get("freeCashflow"))), "Парите, които остават след инвестициите."),
        ("Дивидентна доходност", pctp(dr / price, 2) if dr and price else "—", "Годишен дивидент ÷ цена."),
        ("Бета", f2(num(info.get("beta"))), "Колко силно се движи спрямо пазара (1 = като пазара)."),
        ("52-седмичен диапазон", f"{f2(num(info.get('fiftyTwoWeekLow')))} – {f2(num(info.get('fiftyTwoWeekHigh')))}", "Най-ниска и най-висока цена за година."),
        ("Продадени на късо", pctp(num(info.get("shortPercentOfFloat"))), "Дял от акциите, заложени срещу компанията."),
    ]
    return {
        "name": info.get("longName") or info.get("shortName"),
        "sector": info.get("sector"), "industry": info.get("industry"),
        "country": info.get("country"), "exchange": info.get("fullExchangeName") or info.get("exchange"),
        "currency": info.get("currency"), "website": info.get("website"),
        "summary": info.get("longBusinessSummary") or "",
        "employees": info.get("fullTimeEmployees"),
        "nextEarnings": fd.get("nextEarnings"),
        "metrics": [{"label": a, "value": b, "explain": c} for a, b, c in M],
        "annual": fd.get("annual") or [],
    }


# ---------------- оценка за суинг бота ----------------
FUND_W = {"growth": 0.25, "quality": 0.25, "value": 0.20, "balance": 0.15, "earn": 0.15}


def fundamentals_score(fd: dict) -> dict:
    """Само финансите на компанията, без графика и новини: от -1 (слаба) до +1 (силна).
    Връща None за оценката, ако са налични по-малко от 3 от 5-те групи."""
    info = fd.get("info") or {}
    price = num(info.get("currentPrice")) or num(info.get("regularMarketPrice"))
    got = {"growth": growth_factors(fd, info), "quality": quality_factors(info), "value": value_factors(info, price),
           "balance": balance_factors(info), "earn": earn_factors(fd, info)}
    groups, a, w = [], 0.0, 0.0
    for k, fs in got.items():
        sc = [f["score"] for f in fs if f["score"] is not None]
        m = sum(sc) / len(sc) if sc else None
        groups.append({"key": k, "name": GROUPS[k], "score": None if m is None else round(m, 2), "factors": fs})
        if m is not None:
            a += FUND_W[k] * m
            w += FUND_W[k]
    n = sum(g["score"] is not None for g in groups)
    return {"score": round(a / w, 2) if n >= 3 else None, "groups": groups}
