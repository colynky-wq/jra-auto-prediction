"""Reconstruct 2025 out-of-training V2 pair inputs and reuse verified 2026 pairs."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from research_longshot_wide_joint import pair_frame, FEATURES
from train_no_current_odds_challenger import prepare_history, ensure
from train_longshot_top3 import prepare_longshot, split_longshot
from research_longshot_top3_v2 import place_history, add_extras, train, predict
from evaluate_no_current_odds_2026_history import prepare_2026


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,required=True)
    p.add_argument('--artifact',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    path=a.root/'production/production_history.parquet'
    artifact_meta=json.loads((a.artifact/'longshot_wide_joint/research.json').read_text())
    ensure(hashlib.sha256(path.read_bytes()).hexdigest()==artifact_meta['sourceHistorySha256'],'history differs from pair artifact')
    h=pd.read_parquet(path);prior=place_history(h)
    h['馬体重']=pd.to_numeric(h['馬体重'],errors='coerce').fillna(480.)
    print('PREPARE_OLDER',flush=True)
    older=prepare_history(h)
    training,valid,hold=split_longshot(add_extras(prepare_longshot(older),prior))
    meta=json.loads((a.root/'research/model_candidates/longshot_top3_v2/research.json').read_text())
    choice=meta['selection2024']['selected']
    model,rounds=train(training,FEATURES,valid)
    ensure(rounds==choice['rounds'],'V2 training replay differs')
    prob=predict(hold,model,FEATURES,choice['weight'])
    full25=older[pd.to_datetime(older['日付']).dt.year.eq(2025)].copy()
    # V7 rank channels are not among the six coherentV2 inputs used in this study.
    pairs25,_=pair_frame(full25,hold,prob,np.zeros(len(hold)))
    full25.to_parquet(a.output/'full25.parquet',index=False)
    pairs25.to_parquet(a.output/'pairs25.parquet',index=False)
    print('PREPARE_2026',len(pairs25),flush=True)
    full26=prepare_2026(h)
    pairpath=a.artifact/'longshot_wide_joint/pair_probabilities_2026.csv'
    pairs26=pd.read_csv(pairpath,dtype={'raceID':str},parse_dates=['date'])
    full26.to_parquet(a.output/'full26.parquet',index=False)
    pairs26.to_parquet(a.output/'pairs26.parquet',index=False)
    print('READY',full25['レースID'].nunique(),full26['レースID'].nunique(),flush=True)


if __name__=='__main__':
    main()
