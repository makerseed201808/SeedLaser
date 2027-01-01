"""校准打分权重：沿着标准答案一步步装，每个空位的候选（加上「都不对」）做一次多选一，正确答案来自出题机；
最大似然拟合（带 L2 的凸优化，不是神经网络）。

用法：.venv/bin/python scripts/assembly_lab/train.py 10000 10600 210000 210260    # 可以给几段题号；打印新权重，满意再抄进 assembler.WEIGHTS
需要 scipy（只有这个脚本用，软件运行时不需要）。
"""
import math
import os
import sys
import time
from multiprocessing import Pool

import numpy as np

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'), os.path.dirname(os.path.abspath(__file__))]
import assembler as S  # noqa: E402
import judge  # noqa: E402
import synth  # noqa: E402
from assembler import Plate  # noqa: E402

def truth_setup(q, m, pls):
    t=q['t']; W=q['truth']; n=len(pls)
    bare=[Plate(p['outer'],p['holes'],t,i) for i,p in enumerate(q['bare'])]
    b2=S.Model(bare)
    return dict(W=W,bare=bare,b2=b2,cw=[(W[j]@bare[j].cen)[:3] for j in range(n)],by=[[j for j in range(n) if b2.cls[j]==b2.cls[r]] for r in m.reps],t=t)
def start_G(T,m,root):
    b2=T['b2']; c0=m.cls[root]; G=[]
    for j in T['by'][c0]:
        for Sy in b2.sym[b2.cls[root]]:
            for mir in (0,1):
                Z=np.eye(4)
                if mir: Z[2,2]=-1; Z[2,3]=T['t']
                G.append((T['W'][j]@b2.to_member[j]@Sy@Z@np.linalg.inv(b2.to_member[m.reps[c0]]),frozenset([j])))
    return G
def rights(T,m,G,q,M):
    rep=T['bare'][m.reps[q]]; out=[]
    for gi,(g,use) in enumerate(G):
        X=g@M; c=(X@rep.cen)[:3]
        for j in T['by'][q]:
            if j in use or np.abs(c-T['cw'][j]).max()>0.9: continue
            if judge.same_solid(rep,X,T['bare'][j],T['W'][j],0.8): out.append((gi,j)); break
    return out

def collect(a):
    sd,w=a
    q=synth.make(sd)
    if q is None: return []
    pls=[Plate(p['outer'],p['holes'],q['t'],i) for i,p in enumerate(q['parts'])]
    m=S.Model(pls); sr=S.Search(m,w); T=truth_setup(q,m,pls); n=len(pls); rows=[]
    rng=np.random.default_rng(sd); roots=sorted(range(n),key=lambda i:-m.nr[m.cls[i]])
    for root in {roots[0],roots[int(rng.integers(0,n))]}:
        s=sr.start(root,list(range(n))); G=start_G(T,m,root); step=0
        while G and any(s.left.values()):
            g=sr.slots(s,full=True)
            if not g: break
            g=g[:14]; best=None; memo={}
            for p1,slot,ok,tot in g:
                lab=[]
                for o in ok:
                    k=(o[1],o[2])
                    if k not in memo: memo[k]=rights(T,m,G,o[1],o[3][2])
                    lab.append(memo[k])
                rows.append((sd,root,step,len(g),np.array([o[4] for o in ok]),np.array([bool(l) for l in lab])))
                if best is None:
                    rk=[(o,l) for o,l in zip(ok,lab) if l]
                    if rk: best=rk[0]
            if best is None: break
            (sc,qc,ck,e,f,ag),lb=best
            i=s.left[qc].pop(0); s.cand[qc].pop(ck,None); sr._place(s,i,qc,e[2],ag[-1])
            G=[(G[gi][0],G[gi][1]|{j}) for gi,j in lb]; step+=1
    return rows

def fit(rows,l2=3e-3):
    from scipy.optimize import minimize
    X=np.concatenate([r[4] for r in rows]); ptr=np.cumsum([0]+[len(r[4]) for r in rows]); R=np.concatenate([r[5] for r in rows])
    gid=np.repeat(np.arange(len(rows)),[len(r[4]) for r in rows])
    st={}
    for r in rows: st[(r[0],r[1],r[2])]=st.get((r[0],r[1],r[2]),0)+1
    wt=np.array([1/st[(r[0],r[1],r[2])]**0.5 for r in rows])
    sd=X.std(0); sd[sd<1e-9]=1; sd[0]=1; Z=X/sd; n=len(rows); has=np.array([r[5].any() for r in rows])
    def f(w):
        z=np.clip(Z@w,-40,40); e=np.exp(z)
        tot=1+np.bincount(gid,e,n); rg=np.bincount(gid,e*R,n)
        num=np.where(has,rg,1.0); loss=-(wt*(np.log(np.maximum(num,1e-300))-np.log(tot))).sum()
        ge=wt[gid]*(e/tot[gid]-np.where(R,e/np.maximum(rg[gid],1e-300),0))
        W=wt.sum()
        return loss/W+l2*(w[1:]**2).sum(), Z.T@ge/W+2*l2*np.r_[0,w[1:]]
    r=minimize(f,np.zeros(Z.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':500}); w=r.x/sd
    return w,r.fun
def quality(rows,w):
    """算法会选的那个空位：首选对不对；以及把握准不准。"""
    st={}
    for r in rows: st.setdefault((r[0],r[1],r[2]),[]).append(r)
    ok=n=0; P=[]
    for rs in st.values():
        b=None
        for r in rs:
            e=np.exp(np.clip(r[4]@w,-40,30)); tot=1+e.sum(); k=int(e.argmax())
            if b is None or e[k]/tot>b[0]: b=(e[k]/tot,bool(r[5][k]))
        n+=1; ok+=b[1]; P.append(b)
    P=np.array(P,float); cal=[]
    for lo,hi in ((0,.3),(.3,.5),(.5,.7),(.7,.9),(.9,.97),(.97,1.01)):
        s=(P[:,0]>=lo)&(P[:,0]<hi)
        if s.any(): cal.append(f'{lo:.2f}-{hi:.2f}: 说 {P[s,0].mean():.2f} 实际 {P[s,1].mean():.2f} ({s.sum()})')
    return ok/n,n,cal
if __name__ == '__main__':
    q = [int(v) for v in sys.argv[1:]]
    w = S._W
    t0 = time.time()
    with Pool(2) as p:
        rows = [r for rr in p.map(collect, [(sd, w) for lo, hi in zip(q[::2], q[1::2]) for sd in range(lo, hi)], chunksize=4) for r in rr]
    last = {sd for lo, hi in zip(q[::2], q[1::2]) for sd in range(lo + int((hi - lo) * 0.8), hi)}            # 每段最后两成不参与拟合，只用来检查
    tr, va = [r for r in rows if r[0] not in last], [r for r in rows if r[0] in last]
    w2, loss = fit(tr)
    a, b = quality(va, w), quality(va, w2)
    print(f'空位 {len(rows)}（有正确答案的 {sum(r[5].any() for r in rows)}），用时 {time.time() - t0:.0f} 秒')
    print(f'没参与拟合的题上，每一步首选正确率：现在 {a[0]:.1%} → 新权重 {b[0]:.1%}（{b[1]} 步）')
    print('把握准不准：', ' | '.join(b[2]))
    print('WEIGHTS = {')
    for k, v in zip(S.FEATS, w2):
        print(f'    {k!r}: {v:.4f},')
    print('}')
