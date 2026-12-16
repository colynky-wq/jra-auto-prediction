"""Conservative snapshot deduplication gate; no autonomous model adoption."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from queue_v3 import VERSION, JOBS, checkpoint, verified

# Include the complete reports tree and production tree conservatively.
# A report refresh or code change may trigger a run even without a new race.
INPUTS=("AlignedPortfolioReview.json","research/AlignedDailyResearch.json","reports","production",
        "research/auto_engine/auto_research_engine.py",
        "research/auto_engine/model_comparison_v2.py",
        "research/auto_engine/feature_inventory_v3.py",
        "research/auto_engine/queue_v3.py")
GATE_VERSION="snapshot-gate-v5-prototype"

def git(root,*args):
    return subprocess.check_output(["git","-C",str(root),*args],text=True).strip()

def snapshot(root):
    git(root,"diff","--quiet","HEAD","--")
    commit=git(root,"rev-parse","HEAD")
    entries={}
    for name in INPUTS:
        line=git(root,"ls-tree",commit,"--",name)
        if not line: raise ValueError("missing snapshot input: "+name)
        header,path=line.split("\t",1)
        mode,kind,oid=header.split()
        if path!=name or kind not in ("tree","blob"):
            raise ValueError("unexpected git input: "+name)
        entries[name]={"mode":mode,"type":kind,"object":oid}
    key=hashlib.sha256(json.dumps({"engine":VERSION,"gate":GATE_VERSION,"entries":entries},
                                  sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"commit":commit,"key":key,"entries":entries}

def choose(current_key,previous_key,complete):
    if previous_key is None:return "run","no_previous_snapshot"
    if current_key!=previous_key:return "run","snapshot_changed"
    if not complete:return "run","checkpoint_missing_incomplete_or_invalid"
    return "skip","same_snapshot_verified_complete"

def evaluate(root,previous_root=None,previous_output=None):
    current=snapshot(root)
    previous=snapshot(previous_root) if previous_root is not None else None
    complete=False
    if previous and previous_output and (previous_output/"queue.json").is_file():
        try:
            state=checkpoint(previous_output,previous["commit"])
            complete=(state.get("status")=="registered_jobs_complete" and
                      state.get("researchOnly") is True and state.get("autoBetEnabled") is False and
                      state.get("promotionApproved") is False and
                      all(verified(previous_output,j,state["jobs"][j]) for j in JOBS))
        except (ValueError,KeyError,TypeError,OSError,AttributeError):
            complete=False
    action,reason=choose(current["key"],previous["key"] if previous else None,complete)
    return {"version":GATE_VERSION,"action":action,"reason":reason,"current":current,
            "previous":previous,"priorCompleteVerified":complete,"researchOnly":True,
            "promotionApproved":False,"autoBetEnabled":False,
            "limitations":["Conservative key includes entire reports and production trees.",
                           "A changed key is not proof of newly collected races.",
                           "Artifact trust is limited to the known successful source workflow.",
                           "No default-branch activation or automatic artifact discovery."]}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--previous-root",type=Path)
    p.add_argument("--previous-output",type=Path)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    root=a.root.resolve();out=a.output.resolve()
    if out.is_relative_to(root) or out.exists():raise ValueError("external new output required")
    data=evaluate(root,a.previous_root.resolve() if a.previous_root else None,a.previous_output.resolve() if a.previous_output else None)
    out.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("GATE_STATUS",json.dumps({k:data[k] for k in ("action","reason","priorCompleteVerified")}))
if __name__=="__main__":main()
