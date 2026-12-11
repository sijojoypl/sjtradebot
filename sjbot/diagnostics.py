"""Do the v1 entry signals predict the next move in the stock (before costs and option effects)?

    python -m sjbot.diagnostics   (needs sjbot/reports/trades_v1.csv from run_orb)
"""
import numpy as np, pandas as pd
from pathlib import Path

from .strategies import orb_momentum as orb
stocks, panel, nifty, sectors, vix = orb.load_all()
t = pd.read_csv(Path(__file__).resolve().parent / "reports" / "trades_v1.csv", parse_dates=["date"])
rows=[]
for _, r in t.iterrows():
    st = stocks[r.sym]; d = r.date.date(); s,e = st.days[d]
    hh,mm = map(int, r.entry_time.split(":")); m0 = hh*60+mm
    k0 = s + int(np.flatnonzero(st.mod[s:e]==m0)[0])
    sgn = 1 if r.side=="CE" else -1
    S0 = st.o[k0]
    def fwd(mins):
        target = m0 + mins
        ks = np.flatnonzero((st.mod[s:e] <= target-5))
        k = s + ks[-1]
        return sgn*(st.c[k]/S0-1)*100
    k_eod = s + int(np.flatnonzero(st.mod[s:e]==1510)[0]) if (st.mod[s:e]==1510).any() else e-1
    rows.append(dict(f15=fwd(15), f30=fwd(30), f60=fwd(60), f120=fwd(120), eod=sgn*(st.c[k_eod]/S0-1)*100))
f = pd.DataFrame(rows)
print("v1 entries (n=%d): directional spot return %% from entry, before costs" % len(f))
for c in f: 
    x=f[c]; print(f"  {c:5s} mean {x.mean():+.3f}%  median {x.median():+.3f}%  hit {100*(x>0).mean():.0f}%  t {x.mean()/(x.std()/np.sqrt(len(x))):+.2f}")
# plain ORB on whole universe: first 5m close beyond OR (09:30-11:25) on right side of VWAP, hold to 15:10
res=[]
for sym, st in stocks.items():
    for d,(s,e) in st.days.items():
        m = st.mod[s:e]
        if len(m)<70 or m[0]!=555: continue
        orh, orl = st.h[s:s+3].max(), st.l[s:s+3].min()
        for k in range(s+3, e-1):
            if st.mod[k] > 685: break
            sgn = 1 if (st.c[k]>orh and st.c[k]>st.vwap[k]) else (-1 if (st.c[k]<orl and st.c[k]<st.vwap[k]) else 0)
            if sgn:
                ke = s + int(np.flatnonzero(m<=1510)[-1])
                res.append(sgn*(st.c[ke]/st.o[k+1]-1)*100); break
x=np.array(res)
print(f"plain ORB, all 68 stocks, first breakout, hold to 15:15 (n={len(x)}): mean {x.mean():+.3f}%  hit {100*(x>0).mean():.0f}%  t {x.mean()/(x.std()/np.sqrt(len(x))):+.2f}")
