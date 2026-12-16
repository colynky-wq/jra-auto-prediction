"""Bounded research chain controller; static registered research only."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from queue_v3 import JOBS, checkpoint, verified, save, require

VERSION="research-chain-v6-prototype"
HERE=Path(__file__).resolve().parent

def decision(states,used,limit):
    require(type(used) is int and type(limit) is int and 0<=used<=limit<=len(JOBS) and limit>=1,"invalid stage budget")
    require(list(states)==list(JOBS),"unexpected job order")
    completed=0
    for status in states.values():
        require(status in ("completed","pending"),"blocked: failed, running or invalid checkpoint")
        if status=="completed":
            completed+=1
    # A complete prefix followed by pending jobs is mandatory.
    require(list(states.values())==["completed"]*completed+["pending"]*(len(JOBS)-completed),"non-prefix completion")
    require(used==completed,"budget/checkpoint mismatch")
    if completed==len(JOBS):return "complete",None
    if used>=limit:return "budget_exhausted",None
    return "advance",JOBS[completed]

def run(root,output,limit,timeout):
    require(not output.is_relative_to(root),"output must be external")
    require(type(limit) is int and 1<=limit<=len(JOBS),"invalid stage limit")
    require(type(timeout) is int and 1<=timeout<=300,"invalid stage timeout")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    output.mkdir(parents=True,exist_ok=True)
    path=output/"controller.json"
    if path.exists():
        control=json.loads(path.read_text(encoding="utf-8"))
        require(control.get("version")==VERSION and control.get("sourceCommit")==head,"controller identity mismatch")
        require(control.get("limit")==limit and control.get("timeoutSeconds")==timeout,"budget change prohibited")
        require(control.get("status") in ("ready","complete","budget_exhausted"),"interrupted or failed controller; preserve evidence")
    else:
        require(not (output/"queue.json").exists(),"unowned checkpoint")
        control={"version":VERSION,"sourceCommit":head,"limit":limit,"timeoutSeconds":timeout,"used":0,
                 "status":"ready","researchOnly":True,"promotionApproved":False,"autoBetEnabled":False}
        save(path,control)
    q=checkpoint(output,head)
    states={j:q["jobs"][j]["status"] for j in JOBS}
    for j in JOBS:
        if states[j]=="completed":require(verified(output,j,q["jobs"][j]),"checkpoint digest mismatch: "+j)
    action,job=decision(states,control["used"],limit)
    if action=="advance":
        control.update(status="running",currentJob=job)
        save(path,control)
        try:
            subprocess.run([sys.executable,str(HERE/"queue_v3.py"),"--root",str(root),"--output",str(output),"--max-jobs","1"],check=True,timeout=timeout,cwd=root)
            q=checkpoint(output,head)
            expected=dict(states);expected[job]="completed"
            require({j:q["jobs"][j]["status"] for j in JOBS}==expected,"unexpected queue advancement")
            require(all(verified(output,j,q["jobs"][j]) for j in JOBS if expected[j]=="completed"),"invalid output")
            control["used"]+=1
            control["currentJob"]=None
            action,_=decision(expected,control["used"],limit)
            control["status"]="ready" if action=="advance" else action
            save(path,control)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:
            control.update(status="failed",error=str(e))
            save(path,control)
            raise
    else:
        control["status"]=action
        save(path,control)
    print("CHAIN_STATUS",json.dumps({"status":control["status"],"used":control["used"],"limit":limit}))
    return control

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=Path("."));p.add_argument("--output",type=Path,required=True);p.add_argument("--limit",type=int,default=3);p.add_argument("--timeout",type=int,default=270);a=p.parse_args()
    run(a.root.resolve(),a.output.resolve(),a.limit,a.timeout)
if __name__=="__main__":main()
