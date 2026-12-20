"""Emit a compact comparison with stakes included for the two different budget rules."""
import csv,json
from pathlib import Path

def run():
    labels={'am':'朝','prior':'前夜','move':'前夜・朝共通'}
    names={'swap':'5位入替','adaptive':'3〜7頭可変','morning':'朝','evening':'前夜','momentum':'変動加点','average':'単純平均'}
    modes={'wide':'ワイドBOX','trio':'3連複BOX','mix':'両BOX合計','budget400':'400円方式'}
    with open('em11_summary.csv','w',encoding='utf-8',newline='') as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow(['集計','時点','方式','候補','R数','投資円','払戻円','収支円','回収率%','的中R','的中率%','黒字R','黒字率%','トリガミR','同額R','最大払戻R除外後%','最大下落円'])
        def add(scope,slot,mode,label,r):
            w.writerow([scope,slot,mode,names.get(label,label.replace('fixed','固定')),r['n'],r['stake'],r['gross'],r['net'],round(r['roi'],3),r['hit'],round(100*r['hit']/r['n'],3),r['black'],round(100*r['black']/r['n'],3),r['trigami'],r['even'],round(r['ex_max_roi'],3),r['drawdown']])
        for file,scope in [('em11_result','保存分'),('em11_supplement','補完込み')]:
            x=json.loads(Path(file+'.json').read_text())
            for k,slot in labels.items():
                for m,mode in modes.items():
                    for label,r in x[k][m].items():
                        if label!='vs_ref':add(scope,slot,mode,label,r)
        for s,j in [('同じ79Rの朝',x['paired']['am']),('追加57Rの朝',x['check']['added']),('12月20日朝',x['check']['morning']['comparison']),('12月20日深夜',x['check']['night']['comparison'])]:
            for label,r in j.items():add('補完込み',s,modes['budget400'],label,r)
if __name__=='__main__':run()
