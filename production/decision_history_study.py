"""Offline only. Compare V2, odds shape, and lagged style/pace on identical fields."""
from pathlib import Path
import duckdb
import numpy as np
from scipy.optimize import minimize


def dataset():
    sql = """
    with history as (
        select レースID rid, 日付 dt, 馬番 num, 馬キー horse, 単勝オッズ odds, 着順 pos,
               頭数 n, 距離 dist, 芝ダ surface,
               case when 初角 between 1 and 頭数 and 頭数 > 1 then (初角-1)/(頭数-1) end rel
        from read_parquet(?) where not 障害 and year(日付) between 2014 and 2026
        qualify count(*) over(partition by 馬キー,日付)=1
    ), lagged as (
        select *, avg(rel) over(partition by horse order by dt rows between 3 preceding and 1 preceding) style
        from history
    ), valid as (
        select rid from lagged group by rid
        having count(*) between 8 and 18 and min(n)=count(*) and max(n)=count(*)
        and count(distinct num)=count(*) and count(horse)=count(*) and count(odds)=count(*)
        and min(odds)>=1 and isfinite(max(odds)) and count(*) filter(pos<=3)=3
        and count(distinct pos) filter(pos in (1,2,3))=3
    )
    select * from lagged join valid using(rid) order by dt, rid, odds, num
    """
    x = duckdb.execute(sql, [str(Path(__file__).with_name("production_history.parquet"))]).df()
    rows = x.rid.ne(x.rid.shift()).cumsum().to_numpy()-1
    col = x.groupby("rid").cumcount().to_numpy()
    days = x.dt[col==0].to_numpy().astype("datetime64[D]")
    def matrix(values):
        z = np.zeros((len(days), 18))
        z[rows, col] = values
        return z
    valid = matrix(1).astype(bool)
    odds = matrix(x.odds)
    popularity = (odds[:, :, None] > odds[:, None, :]) & valid[:, None, :]
    hole = valid & (popularity.sum(axis=2) >= 5)
    z = np.log(np.maximum(1,odds)) - 2
    front = matrix(x['style'].le(1/3))
    back = matrix(x['style'].ge(2/3))
    pressure = front.sum(1, keepdims=True) - front
    features = np.stack([z,z*z,front,back,matrix(x['style'].isna()),
                         front*pressure,back*pressure,front*matrix(x.surface.eq("芝")),
                         front*matrix(x.dist.le(1400))],axis=2)
    return days, valid, hole, matrix(x.pos), features, front, back


def fit(X, valid, pos, rank):
    available = valid & ~((pos >= 1) & (pos < rank))
    target = (pos == rank)
    def objective(beta):
        logit = np.where(available, X @ beta, -np.inf)
        norm = np.logaddexp.reduce(logit,axis=1,keepdims=True)
        logp = logit - norm
        return -logp[target].sum(), np.einsum("ij,ijk->k",np.exp(logp)-target,X)
    res = minimize(objective, np.zeros(X.shape[-1]), jac=True, method="L-BFGS-B")
    if not res.success:
        raise RuntimeError(res.message)
    return res.x


def probabilities(scores):
    p,q,r = scores
    p = p / p.sum(1,keepdims=True)
    unseen = ~np.eye(p.shape[1],dtype=bool)
    q2 = q[:,None,:]*unseen
    pq = p[:,:,None]*q2/q2.sum(2,keepdims=True)
    top = p + pq.sum(1)
    joint = np.zeros_like(p)
    for i in range(p.shape[1]):
        rem = r*unseen[i]
        z = rem.sum(1,keepdims=True)-rem
        third = pq[:,i,:,None] * (rem[:,None,:]*unseen) / z[:,:,None]
        top += third.sum(1)
        if i:
            third[:,0,:] = third[:,:,0] = 0
            joint[:,i] += third.sum((1,2))
            joint += third.sum(1)+third.sum(2)
    assert np.allclose(top.sum(1),3) and np.allclose(joint.sum(1),3*(1-top[:,0]))
    return top,joint


def compare(days, a, b):
    # paired race-average Brier difference, resampling complete dates
    _, ix = np.unique(days,return_inverse=True)
    counts = np.bincount(ix)
    samples = np.random.default_rng(240).integers(len(counts),size=(3000,len(counts)))
    delta = np.bincount(ix,weights=b-a)[samples].sum(1) / counts[samples].sum(1)
    return [a.mean(), b.mean(), (b-a).mean(), *np.quantile(delta,[.025,.975])]


def study():
    d,v,h,y,X,front,back = dataset()
    train = d < np.datetime64("2025-01-01")
    print("train",int(train.sum()),"end",str(d.max()))
    params = {"v2":np.array([[-1.],[-.85],[-.72]])}
    for tag,n in [("odds",2),("pace",X.shape[-1])]:
        params[tag] = np.array([fit(X[train,:,:n],v[train],y[train],rank) for rank in (1,2,3)])
        print(tag,params[tag].round(5).tolist(),flush=True)
    for year in [2025,2026]:
        mask = d.astype("datetime64[Y]") == np.datetime64(str(year))
        ok, holes = v[mask], h[mask]
        actual = (y[mask] >= 1) & (y[mask] <= 3)
        miss = ~actual[:,0]
        both = actual & miss[:,None]
        losses = {}
        print(year,len(actual),len(np.unique(d[mask])))
        for name,beta in params.items():
            top,joint = probabilities([np.exp(X[mask,:,:len(b)]@b)*ok for b in beta])
            axis = top.argmax(1)
            pick = np.where(holes,joint,-1).argmax(1)
            ii = np.arange(len(axis))
            use = holes.any(1)
            losses[name] = [(np.square(top-actual)*ok).sum(1)/ok.sum(1),
                            (top[:,0]-actual[:,0])**2,
                            (np.square(joint-both)*holes).sum(1)/holes.sum(1).clip(1)]
            print(name,"axis",int(actual[ii,axis].sum()),"joint hole",int(use.sum()),
                  int(both[ii,pick][use].sum()), round(joint[ii,pick][use].sum(),2))
        for a,b in [("v2","odds"),("odds","pace"),("v2","pace")]:
            for event,u,w in zip(["top","miss","joint"],losses[a],losses[b]):
                sel = use if event=="joint" else np.ones(len(u),bool)
                print(a,b,event,np.round(compare(d[mask][sel],u[sel],w[sel]),8).tolist())
        for group in (front,back):
            sel = group[mask].astype(bool) & holes & miss[:,None]
            print("given miss, runners/hits",int(sel.sum()),int((sel & actual).sum()))


if __name__ == "__main__":
    study()
