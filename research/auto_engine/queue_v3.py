"""Bounded, resumable research queue. No model promotion, wagering or autonomous code generation."""
from pathlib import Path
from collections import Counter
import argparse
import hashlib
import json
import subprocess
import sys

HERE=Path(__file__).resolve().parent
VERSION="research-queue-v3-prototype-20261216"
JOBS=("audit","model_comparison","feature_inventory")
DEFERRED={"independent_validation":"requires newly collected audited data",
          "interaction_model":"requires verified pre-race feature provenance and explicit experiment specification",
          "agent_generated_hypotheses":"requires separately authorized coding-agent execution"}
OUTPUTS={"audit":("audit/report.json","audit/summary.md"),
         "model_comparison":("audit/model_comparison_v2.json","audit/model_comparison_v2.md"),
         "feature_inventory":("feature_inventory.json",)}

def require(ok,msg):
    if not ok: raise ValueError(msg)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def save(path,data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    tmp.replace(path)

def checkpoint(output,commit):
    p=output/"queue.json"
    if p.exists():
        data=json.loads(p.read_text(encoding="utf-8"))
        require(data["version"]==VERSION and data["sourceCommit"]==commit,"checkpoint version/source mismatch; use new output directory")
        require(set(data["jobs"])==set(JOBS),"unexpected job set")
        return data
    return {"version":VERSION,"sourceCommit":commit,"researchOnly":True,"autoBetEnabled":False,
            "promotionApproved":False,"jobs":{j:{"status":"pending"} for j in JOBS},"deferred":DEFERRED,
            "limitations":["Static allowlist, not a self-directed AI agent.",
                           "Checkpoint can resume only with the same source commit and retained output directory.",
                           "No automatic transfer across GitHub Actions runs in prototype."]}

def verified(output,job,state):
    if state.get("status")!="completed":return False
    expected=OUTPUTS[job]
    hashes=state.get("sha256",{})
    return set(hashes)==set(expected) and all((output/p).is_file() and sha(output/p)==hashes[p] for p in expected)

def commands(root,output):
    py=sys.executable
    return {
        "audit":[py,str(HERE/"auto_research_engine.py"),"--root",str(root),"--output",str(output/"audit")],
        "model_comparison":[py,str(HERE/"model_comparison_v2.py"),"--root",str(root),"--output",str(output/"audit")],
        "feature_inventory":[py,str(HERE/"feature_inventory_v3.py"),"--root",str(root),"--output",str(output/"feature_inventory.json")],
    }

def run(root,output,max_jobs):
    require(not output.is_relative_to(root),"output must be outside checkout")
    require(1<=max_jobs<=len(JOBS),"invalid max-jobs")
    subprocess.run(["git","-C",str(root),"diff","--quiet","HEAD","--"],check=True)
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    output.mkdir(parents=True,exist_ok=True)
    data=checkpoint(output,head)
    dispatched=0
    for job,cmd in commands(root,output).items():
        state=data["jobs"][job]
        if verified(output,job,state):
            print("SKIP VERIFIED",job); continue
        require(state["status"]=="pending","incomplete or corrupt prior job; preserve evidence and use new output directory: "+job)
        if dispatched>=max_jobs: break
        data["jobs"][job]={"status":"running"}
        save(output/"queue.json",data)
        try:
            subprocess.run(cmd,cwd=root,check=True,timeout=240)
            hashes={p:sha(output/p) for p in OUTPUTS[job]}
            data["jobs"][job]={"status":"completed","sha256":hashes}
            dispatched+=1
            save(output/"queue.json",data)
        except (OSError,subprocess.SubprocessError) as e:
            data["jobs"][job]={"status":"failed","error":str(e)}
            save(output/"queue.json",data)
            raise
    data["status"]="registered_jobs_complete" if all(verified(output,j,data["jobs"][j]) for j in JOBS) else "pending"
    save(output/"queue.json",data)
    print("QUEUE_STATUS",json.dumps({"status":data["status"],"dispatched":dispatched,"jobs":{k:v["status"] for k,v in data["jobs"].items()},"deferred":data["deferred"]}))
    return data

def main():
    p=argparse.ArgumentParser();p.add_argument("--root",type=Path,default=Path("."));p.add_argument("--output",type=Path,required=True);p.add_argument("--max-jobs",type=int,default=len(JOBS));a=p.parse_args()
    run(a.root.resolve(),a.output.resolve(),a.max_jobs)

if __name__=="__main__": main()
