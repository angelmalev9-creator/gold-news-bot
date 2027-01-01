"""Двайсет професионални техники за Nasdaq, S&P 500, DAX, злато, EUR/USD и GBP/USD на 5 минути. Пише data/swing/pro_test.json.

    python -m swing.pro_test DIR       DIR: *.csv.gz от клона scalp-data (data/scalp) с цялото злато. Иска и numba и lightgbm.

1. Всяка техника сама: какво носи средно една сделка след спреда.
2. Модел (LightGBM), който гледа всички техники и още около 60 признака и казва кои сигнали да се вземат. Учи се само върху миналото и се проверява
   на следващото тримесечие, от 2022 до 2026. Прагът му също е само от минали прогнози.
3. Какво добавя моделът към правилото, което вече върви (rush.py): сделките му в моментите, когато правилото мълчи.
"""
from __future__ import annotations

import json
import os
import sys
import warnings

import numba as nb
import numpy as np
import pandas as pd

from .scalp import atr as atr_, higher, pivots, structure
from .scalp_bot import DATA
from .scalp_test import hours, read

warnings.filterwarnings("ignore")
MK={"NASDAQ":("USATECHIDXUSD",2.0),"SP500":("USA500IDXUSD",.6),"DAX":("DEUIDXEUR",1.6),"GOLD":("XAUUSD",.57),"EURUSD":("EURUSD",.00006),"GBPUSD":("GBPUSD",.00010)}
S=pd.Series; ema=lambda x,n:S(x).ewm(span=n,adjust=False).mean().values
lag=lambda x,n:np.r_[np.full(n,np.nan),x[:-n]]
def rsi(c,n):
    d=np.r_[0,np.diff(c)]; u=S(np.maximum(d,0)).ewm(alpha=1/n,adjust=False).mean(); v=S(np.maximum(-d,0)).ewm(alpha=1/n,adjust=False).mean(); return (100*u/(u+v+1e-12)).values
@nb.njit(cache=True)
def outcome(idx,side,o,h,l,c,a,late,t,sl,tp,hold,cost):
    R=np.full(len(idx),np.nan); K=np.zeros(len(idx),np.int64)
    for q in range(len(idx)):
        i=idx[q]; j=i+1
        if j+1>=len(c) or t[j]-t[i]>900: continue
        s=side[q]; e=o[j]; r=sl*a[i]; st=e-s*r; tg=e+s*tp*a[i]; x=np.nan; k=j
        for k in range(j,min(j+hold,len(c))):
            if s*(o[k]-st)<=0: x=o[k];break
            if (s>0 and l[k]<=st) or (s<0 and h[k]>=st): x=st;break
            if (s>0 and h[k]>=tg) or (s<0 and l[k]<=tg): x=tg;break
            if late[k]: x=c[k];break
        if np.isnan(x): x=c[k]
        R[q]=(s*(x-e)-cost)/r; K[q]=k
    return R,K
@nb.njit(cache=True)
def profile(day,h,l,c,w,bins):
    """Пазарен профил по време за последните w свещи: POC, VAH, VAL (70%)"""
    n=len(c); P=np.full((n,3),np.nan)
    for i in range(w,n,6):
        lo=l[i-w+1:i+1].min(); hi=h[i-w+1:i+1].max()
        if hi<=lo: continue
        H=np.zeros(bins); d=(hi-lo)/bins
        for k in range(i-w+1,i+1):
            x=int((l[k]-lo)/d); y=min(bins-1,int((h[k]-lo)/d))
            for z in range(x,y+1): H[z]+=1/(y-x+1)
        p=int(np.argmax(H)); u=p; v=p; tot=H[p]; T=H.sum()*.7
        while tot<T:
            a=H[u+1] if u+1<bins else -1; b=H[v-1] if v>0 else -1
            if a>=b: u+=1; tot+=a
            else: v-=1; tot+=b
        for z in range(i,min(i+6,n)): P[z,0]=lo+(p+.5)*d; P[z,1]=lo+(u+1)*d; P[z,2]=lo+v*d
    return P
def build(d0,name):
    f,cost=MK[name]; a=read(os.path.join(d0,f+".csv.gz")); t=a[:,0].astype(int); o,h,l,c=a[:,1:5].T.copy(); n=len(c)
    A=atr_(h,l,c); ny=hours(t+300,"America/New_York"); ld=hours(t+300,"Europe/London"); gap=np.r_[t[1:]-t[:-1]>1800,False]; late=((ny>=16.5)&(ny<18))|gap
    d=(pd.to_datetime(t,unit="s",utc=True).tz_convert("America/New_York")+pd.Timedelta(hours=7)).normalize().asi8       # ден от 17:00 Ню Йорк
    F={}   # признаци, които имат посока (умножават се по посоката на сделката)
    N={}   # без посока
    for k in (12,24,96,288): F[f"ema{k}"]=(c-ema(c,k))/A; F[f"slope{k}"]=(ema(c,k)-lag(ema(c,k),6))/A
    for k in (1,3,6,12,48,288): F[f"mom{k}"]=(c-lag(c,k))/A/np.sqrt(k)
    for k in (2,7,14): F[f"rsi{k}"]=rsi(c,k)-50
    mac=ema(c,12)-ema(c,26); F["macd"]=(mac-ema(mac,9))/A
    sd=S(c).rolling(20).std().values; F["boll"]=(c-S(c).rolling(20).mean().values)/(sd+1e-12); N["squeeze"]=sd/A
    g=pd.DataFrame(dict(d=d,h=h,l=l,c=c,o=o,tp=(h+l+c)/3)); G=g.groupby("d"); vw=(G.tp.cumsum()/(G.cumcount()+1)).values; F["vwap"]=(c-vw)/A
    D=G.agg(h=("h","max"),l=("l","min"),c=("c","last"),o=("o","first")); pv=D.shift(1).reindex(d); hh,ll,cc=pv.h.values,pv.l.values,pv.c.values
    dr=(D.h-D.l).rolling(14).mean().shift(1).reindex(d).values
    F["pdh"]=(c-hh)/A; F["pdl"]=(c-ll)/A; F["pdc"]=(c-cc)/dr; F["pivot"]=(c-(hh+ll+cc)/3)/A; F["dayopen"]=(c-D.o.reindex(d).values)/dr
    dayh,dayl=G.h.cummax().values,G.l.cummin().values; F["dayrange"]=(c-dayl)/(dayh-dayl+1e-12)-.5; N["used"]=(dayh-dayl)/dr
    # отварящ диапазон (първите 30 мин след 9:30 и след 8:00 Лондон)
    for lab,clock,x in (("ny",ny,9.5),("ldn",ld,8.0)):
        inr=(clock>x)&(clock<=x+.5); q=pd.DataFrame(dict(d=d,h=np.where(inr,h,np.nan),l=np.where(inr,l,np.nan))).groupby("d"); oh,ol=q.h.cummax().groupby(d).ffill().values,q.l.cummin().groupby(d).ffill().values
        done=clock>x+.5; F[f"or_{lab}_h"]=np.where(done,(c-oh)/A,np.nan); F[f"or_{lab}_l"]=np.where(done,(c-ol)/A,np.nan)
        op=np.where((clock>x)&(lag(clock,1)<=x),o,np.nan); op=S(op).groupby(d).ffill().values; F[f"open_{lab}"]=(c-op)/dr
    P=profile(d,h,l,c,288*2,60); 
    for z,lab in enumerate(("poc","vah","val")): F[lab]=(c-P[:,z])/A
    _,bo,bh,bl,bc,kn=higher(t,o,h,l,c); j=np.maximum(kn-1,0)
    for k in (3,8): F[f"str30_{k}"]=structure(bh,bl,bc,k)[j].astype(float)
    F["str5"]=structure(h,l,c,5).astype(float)
    _,eo,eh,el,ec,kn4=higher(t,o,h,l,c,tf=14400); j4=np.maximum(kn4-1,0); F["str4h"]=structure(eh,el,ec,3)[j4].astype(float); F["ema4h"]=((ec-ema(ec,20))/(atr_(eh,el,ec)+1e-12))[j4]
    # взета ликвидност, FVG, равни нива, свещи
    PH,PL=pivots(h,l,5); lsw,lsh=np.full(n,np.nan),np.full(n,np.nan); lsw[np.minimum(PL+5,n-1)]=l[PL]; lsh[np.minimum(PH+5,n-1)]=h[PH]; lsw,lsh=S(lsw).ffill().values,S(lsh).ffill().values
    F["swl"]=(c-lsw)/A; F["swh"]=(c-lsh)/A
    body=(c-o)/A; F["body"]=body; F["wick"]=((np.minimum(o,c)-l)-(h-np.maximum(o,c)))/A; F["body3"]=body+lag(body,1)+lag(body,2)
    fu,fd=(l-lag(h,2))/A,(lag(l,2)-h)/A; F["fvg"]=np.where(fu>0,fu,np.where(fd>0,-fd,0))
    N["range"]=(h-l)/A; N["atrrel"]=A/S(A).rolling(288*5,min_periods=500).median().values; N["atrday"]=A/dr; N["ny"]=ny; N["ldn"]=ld; N["dow"]=pd.to_datetime(d).dayofweek.values.astype(float); N["cost"]=cost/A
    # кандидати: сигналите на отделните техники
    pc=lag(c,1); up=lambda x:x&~np.r_[False,x[:-1]]
    C={}
    def sig(nm,b,s): C[nm]=up(np.nan_to_num(b).astype(bool)).astype(int)-up(np.nan_to_num(s).astype(bool)).astype(int)
    z=F["ema24"]; sig("momentum",z>2.5,z<-2.5); sig("vwap break",(c>vw)&(body>.8),(c<vw)&(body<-.8)); sig("vwap fade",F["vwap"]<-6,F["vwap"]>6)
    sig("prev day break",c>hh,c<ll); sig("prev day sweep",(l<ll)&(c>ll),(h>hh)&(c<hh)); sig("OR NY",F["or_ny_h"]>0,F["or_ny_l"]<0); sig("OR London",F["or_ldn_h"]>0,F["or_ldn_l"]<0)
    sig("rsi2",F["rsi2"]<-45,F["rsi2"]>45); sig("bollinger fade",F["boll"]<-2.5,F["boll"]>2.5); sig("macd",F["macd"]>0,F["macd"]<0)
    sq=S(N["squeeze"]).rolling(96).rank(pct=True).values; sig("squeeze break",(lag(sq,1)<.15)&(F["boll"]>2),(lag(sq,1)<.15)&(F["boll"]<-2))
    sig("liquidity sweep",(l<lsw)&(c>lsw)&(F["wick"]>.3),(h>lsh)&(c<lsh)&(F["wick"]<-.3)); sig("structure break",F["str5"]>0,F["str5"]<0); sig("fvg",F["fvg"]>.3,F["fvg"]<-.3)
    sig("poc reclaim",(c>P[:,0])&(pc<P[:,0])&(body>.5),(c<P[:,0])&(pc>P[:,0])&(body<-.5)); sig("value area break",(c>P[:,1]),(c<P[:,2])); sig("value area return",(c>P[:,2])&(pc<P[:,2]),(c<P[:,1])&(pc>P[:,1]))
    H48=S(h).rolling(48).max().shift(1).values; L48=S(l).rolling(48).min().shift(1).values; sig("4h breakout",c>H48,c<L48)
    sig("pullback",(F["str30_8"]>0)&(F["rsi7"]<-20),(F["str30_8"]<0)&(F["rsi7"]>20)); eng=(body>.6)&(c>lag(h,1)); eng2=(body<-.6)&(c<lag(l,1)); sig("engulfing",eng,eng2)
    ok=np.isfinite(A)&(ny>=3)&(ny<15.5)&(np.arange(n)>3000)
    X=[]
    V=np.column_stack([C[k] for k in C]); net=V.sum(1)
    for s in (1,-1):
        i=np.flatnonzero(ok&((V==s).any(1)))
        x=pd.DataFrame({k:(F[k][i]*s) for k in F}|{k:N[k][i] for k in N}|{"sig_"+k:C[k][i]*s for k in C}); x["agree"]=net[i]*s; x["i"]=i; x["side"]=s; x["t"]=t[i+1] if i[-1]+1<n else np.r_[t[i[:-1]+1],t[-1]]; X.append(x)
    X=pd.concat(X,ignore_index=True).sort_values("i",kind="stable").reset_index(drop=True); X["mk"]=name
    for lab,(sl,tp,ho) in {"a":(2,4,24),"b":(2,8,48),"c":(4,4,48)}.items():
        X["R_"+lab],X["K_"+lab]=outcome(X.i.values,X.side.values.astype(float),o,h,l,c,A,late,t,float(sl),float(tp),ho,cost)
    print(name,n,"candidates",len(X),"per day",round(len(X)/len(np.unique(d)),1),"mean R",X[["R_a","R_b","R_c"]].mean().round(3).to_dict(),flush=True)
    return X


PAR = dict(objective="huber", alpha=3.0, learning_rate=0.03, num_leaves=7, min_data_in_leaf=500, feature_fraction=0.3, bagging_fraction=0.6, bagging_freq=1,
           lambda_l2=100, verbose=-1, num_threads=2)


def walk(q, feat, start="2021-10-01", end="2027-01-01"):
    import lightgbm as lgb
    cuts, P = pd.date_range(start, end, freq="QS"), np.full(len(q), np.nan)
    for a, b in zip(cuts[:-1], cuts[1:]):
        tr, te = (q.t < a.timestamp() - 86400) & q.R_b.notna(), (q.t >= a.timestamp()) & (q.t < b.timestamp())
        P[te] = np.mean([lgb.train({**PAR, "seed": s}, lgb.Dataset(q.loc[tr, feat], q.R_b[tr].clip(-1.5, 4)), 200).predict(q.loc[te, feat]) for s in range(3)], 0)
    return P


def take(q, share):
    """Сделките на модела, по една наведнъж: горните share от прогнозите за предишната година."""
    q = q[q.P.notna() & q.R_b.notna()].sort_values(["t", "P"], ascending=[True, False])
    t, P, K, i, th, nxt, busy, keep = q.t.values, q.P.values, q.K_b.values, q.i.values, np.inf, q.t.min() + 90 * 86400, -1, []
    for n in range(len(q)):
        if t[n] >= nxt:
            th, nxt = np.quantile(P[(t < t[n]) & (t > t[n] - 365 * 86400)], 1 - share), t[n] + 30 * 86400
        if P[n] >= th and i[n] >= busy:
            busy = K[n]
            keep.append(n)
    q = q.iloc[keep]
    return q[q.t >= pd.Timestamp("2022-01-01").timestamp()]


def main(d):
    X = pd.concat([build(d, k) for k in MK], ignore_index=True)
    sg = [c for c in X if c.startswith("sig_")]
    st = lambda z: dict(n=len(z), R=round(float(z.R_b.mean()), 4))
    nq = X.mk == "NASDAQ"
    out = dict(markets=len(MK), tech={k[4:]: dict(all=st(X[X[k] == 1]), nasdaq=st(X[(X[k] == 1) & nq])) for k in sg})
    q = X[nq & (X.ny >= 9.5)].reset_index(drop=True)
    feat = [c for c in q if c not in ("i", "side", "t", "mk") and not c.startswith(("K_", "R_"))]
    q["P"] = walk(q, feat)
    m = take(q, 0.1)
    g = m.groupby(m.t // 86400).R_b.sum()
    rule = (q.ema24 > 3) & (q.ny < 15)
    out["model"] = dict(st(m), t=round(float(g.mean() / g.std() * len(g) ** 0.5), 2))
    out["extra"] = {str(s): st(take(q[~rule], s)) for s in (0.05, 0.1, 0.2)}
    r = q[rule & (q.t >= pd.Timestamp("2022-01-01").timestamp())]
    out["rule"] = st(r)
    with open(os.path.join(DATA, "pro_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1]), ensure_ascii=False))
