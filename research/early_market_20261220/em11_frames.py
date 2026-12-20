"""Prepare the no-current-odds inputs, preserving the original date split."""
import em10,em09,em08,em05,em06_depth,em10_allocation
from pathlib import Path
import subprocess,numpy as np,pandas as pd,json
def allocations():
    out={}
    for a in em05.e.read('em03_manifest.json'):
        if a['day']=='20261212':continue
        path=Path(a['file'])
        raw=path.read_bytes() if path.exists() else subprocess.check_output(['git','show',a['rev']+':'+a['path']])
        assert em05.e.blob(raw)==a['blob']
        slot=a['bucket']
        s=json.loads(raw)['snapshots']['previous_evening' if slot=='prior' else 'morning']
        pool={}
        for r in s['races']:
            assert em05.stamp(s['capturedAtJST'])<=em05.stamp(a['date'])<em05.post(r)
            o=em05.odds(r)
            v=1/np.array([o[k] for k in sorted(o)])
            pool[r['raceID']]=v/v.sum()
        for rid,k in em10_allocation.allocate(pool).items():
            assert (slot,rid) not in out
            out[slot,rid]=k
    return out
def prepare():
    d,meta=em09.features()
    old=json.loads(Path('em09_result.json').read_bytes())['horse_model']
    assert meta['columns']==old['columns'] and meta['active']==old['active']
    for k in ['weights','mean','sd']:np.testing.assert_allclose(meta[k],old[k],atol=1e-8,rtol=0)
    frames=em10.prepare(d)
    am=pd.concat([frames['matched_am'],frames['other_am']],ignore_index=True)
    n=allocations()
    raw={};em06_depth.history(raw)
    ans=[]
    for slot,x in [('prior',frames['evening']),('am',am)]:
        t=x[['dt','rid','num','nm','share','hr','jr','rank_market','category','lastgap','meanfin','n','pos','won','pod','odds']].copy()
        t['slot']=slot
        t['size_adapt']=[n[slot,r] for r in t.rid]
        for col in ['venue','raceNumber','startTime']:
            t[col]=[raw[r][slot][1][col] for r in t.rid]
        ans.append(t)
    result=pd.concat(ans,ignore_index=True).sort_values(['slot','dt','startTime','rid','num'])
    assert not result.duplicated(['slot','rid','num']).any()
    assert result.groupby('slot').rid.nunique().to_dict()=={'am':299,'prior':79}
    return result
if __name__=='__main__':
    prepare().to_csv('em11_local.csv',index=False)
