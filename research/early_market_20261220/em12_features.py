"""Reconstruct the fixed EM09 horse component and verify identity with EM11."""
import em09,em10,em11
from pathlib import Path
import numpy as np,pandas as pd,json
def prepare():
    d,meta=em09.features()
    old=json.loads(Path('em09_result.json').read_text())['horse_model']
    assert meta['columns']==old['columns'] and meta['active']==old['active']
    for key in ['weights','mean','sd']:np.testing.assert_allclose(meta[key],old[key],atol=1e-8,rtol=0)
    f=em10.prepare(d)
    x=em11.load()
    frames=[]
    for slot,y in [('am',pd.concat([f['matched_am'],f['other_am']])),('prior',f['evening'])]:
        t=x[x.slot==slot].merge(y[['rid','num','nm','share','hr','horse_score']],on=['rid','num','nm'],validate='one_to_one',suffixes=('','_again'))
        assert len(t)==len(y)==sum(x.slot==slot)
        for k in ['share','hr']:np.testing.assert_allclose(t[k],t[k+'_again'],atol=1e-10,rtol=0,equal_nan=True)
        frames.append(t[['rid','num','slot','horse_score']])
    return pd.concat(frames)
if __name__=='__main__':prepare().to_csv('em12_local.csv',index=False)
