"""Export the exact no-current-odds scorer from EM-02 and check predictions."""
import em02 as original
from pathlib import Path
import numpy as np, json,pandas as pd
def score(data,model):
    cols=model['columns'];raw=data[cols].to_numpy(dtype=float,na_value=np.nan)
    z=np.clip(np.nan_to_num((raw-model['mean'])/model['sd']),-5,5)
    names=cols+[c+'_NA' for c in cols]
    s=np.column_stack([z,np.isnan(raw).astype(float)]) @ np.array([model['coefficients'].get(k,0.) for k in names])
    s=pd.Series(s,index=data.index)
    p=np.exp(s-s.groupby(data.rid).transform('max'))
    return p/p.groupby(data.rid).transform('sum')
if __name__=='__main__':
    here=Path(__file__).resolve().parent
    d=original.features();cols=sum(original.groups.values(),[])
    a=d.loc[d.dt.dt.year<=2024,cols].to_numpy(dtype=float,na_value=np.nan)
    model=dict(columns=cols,mean=np.nanmean(a,0).tolist(),sd=np.nanstd(a,0).tolist(),
      coefficients=json.loads((here/'em02_result.json').read_text())['coefficients']['win'])
    assert min(model['sd'])>0
    t=d.loc[d.dt.dt.year==2026].reset_index(drop=True)
    pred=score(t,model)
    old=pd.read_csv('em02_link.csv',dtype={'rid':str})
    assert (old.rid==t.rid).all() and (old.num==t.num).all()
    diff=float(abs(pred-old.win).max());assert diff<1e-9
    print(len(t),diff)
    Path('em04_frozen.json').write_text(json.dumps(dict(horse_model=model, morning_podium=json.load(open('em04_result.json'))['pod']['rolling']['frozen'], max_replay_error=diff),indent=2,allow_nan=False)+'\n')
