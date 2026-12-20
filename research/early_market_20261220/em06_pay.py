"""Exploratory payout verification, limited to available settled files."""
import em06 as m
import em05
from pathlib import Path
import json,subprocess
def settle():
    out={}
    z=m.batches()
    records=m.merge([z[k] for k in [17316179131,17316924852,17317074517]])
    q=m.result_map(m.fetch('reports/20261220/ResultData.json'))
    night,_=m.evaluate(records,q)
    live,ai,_=m.late(q)
    meta=em05.e.read('em06_payouts.json')
    payouts={}
    for path,sha in meta['files'].items():
        p=Path('em06_input')/path
        raw=p.read_bytes() if p.exists() else subprocess.check_output(['git','show',meta['rev']+':'+path])
        assert em05.e.blob(raw)==sha
        obj=json.loads(raw)
        rid=p.stem;kind=p.parent.name
        assert rid in obj['sourceURL']
        if rid not in q:continue
        n=q[rid]['fieldSize']
        cutoff=1 if kind=='win' else 3 if n>=8 else 2
        paid={int(k):v for k,v in obj['payouts'].items()}
        assert set(paid)=={h['number'] for h in q[rid]['horses'] if (h['finishPosition'] or 99)<=cutoff}
        assert all(isinstance(v,int) and v>=100 for v in paid.values())
        payouts.setdefault(rid,{})[kind]=paid
    def calc(a,ids):
        stats={'n':len(ids)}
        for kind in ['win','place']:
            x=[payouts[rid][kind].get(a[rid]['fav'],0) for rid in ids]
            stats[kind]=dict(hits=sum(i>0 for i in x),gross=sum(x),roi=sum(x)/len(x))
            if kind=='win':stats['differences_to_approx']=sum(k!=a[i]['payout'] for k,i in zip(x,ids))
        return stats
    pool=sorted(k for k in payouts if len(payouts[k])==2 and k in night and night[k]['fav'])
    common=[k for k in pool if k in live and k in ai and live[k]['fav'] and ai[k]['fav']]
    return dict(available=len(payouts),valid_night=calc(night,pool),paired={label:calc(a,common) for label,a in [('night',night),('live',live),('no_current',ai)]})
if __name__=='__main__':print(json.dumps(settle(),indent=2))
