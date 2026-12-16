"""Research-only scheduler: pure event replay, deterministic priority and bounded recovery."""
import json, re, sys, unittest
from collections import Counter
from pathlib import Path
SHA=re.compile(r"^[a-f0-9]{40}$")
RUN=re.compile(r"^https://github\.com/colynky-wq/jra-auto-prediction/actions/runs/[0-9]+$")
COMMIT=re.compile(r"^https://github\.com/colynky-wq/jra-auto-prediction/commit/[a-f0-9]{40}$")
TRANSIENT={"network","runner","timeout","interrupted"}
BLOCKED={"data","access","provenance","invalid_input","code","repeat_failure"}
def need(x,msg):
    if not x:raise ValueError(msg)
def initialize(reg):
    need(reg["researchOnly"] is True and reg["maxCycles"]==3,"unsafe registry")
    jobs={}
    for j in reg["jobs"]:
        key=j["id"];need(key not in jobs and isinstance(j["priority"],int),"duplicate or invalid job")
        need(j["status"] in {"pending","blocked","verified"} and SHA.fullmatch(j["inputCommit"]),"invalid initial state")
        if j["status"]=="verified":need(COMMIT.fullmatch(j["evidence"]),"missing verified evidence")
        if j["status"]=="blocked":need(j.get("reason") in BLOCKED,"missing block reason")
        jobs[key]={**j,"attempts":0,"failures":{}}
    for key,j in jobs.items():
        need(all(d in jobs and d!=key for d in j["dependsOn"]),"invalid dependency")
    def visit(k,stack):
        need(k not in stack,"dependency cycle")
        for d in jobs[k]["dependsOn"]:visit(d,stack|{k})
    for k in jobs:visit(k,set())
    return jobs
def eligible(j,jobs):
    return j["status"] in {"pending","retry_ready"} and all(jobs[d]["status"]=="verified" for d in j["dependsOn"])
def replay(reg,events):
    jobs=initialize(reg)
    for i,e in enumerate(events,1):
        need(e["seq"]==i,"missing, duplicate or out-of-order event")
        j=jobs[e["id"]];kind=e["event"]
        need(e["inputCommit"]==j["inputCommit"],"input changed; register separate revision")
        if kind=="start":
            need(eligible(j,jobs) and j["attempts"]<2,"not eligible or retry exhausted")
            need(not any(v["status"]=="running" for v in jobs.values()),"single writer / active job")
            need(COMMIT.fullmatch(e["checkpoint"]),"missing start checkpoint")
            j.update(status="running",attempts=j["attempts"]+1,checkpoint=e["checkpoint"])
        elif kind=="attach_run":
            need(j["status"]=="running" and not j.get("run") and RUN.fullmatch(e["run"]),"invalid run attachment")
            j["run"]=e["run"]
        elif kind=="verify":
            need(j["status"]=="running" and j.get("run")==e.get("run") and RUN.fullmatch(e.get("run","")),"unmatched verification")
            need(e["conclusion"]=="success" and e["outputChecked"] is True and COMMIT.fullmatch(e["checkpoint"]),"missing completion evidence")
            need(re.fullmatch("[a-f0-9]{64}",e["outputSHA256"]) is not None,"missing output hash")
            j.update(status="verified",evidence=e["checkpoint"],outputSHA256=e["outputSHA256"])
        elif kind=="fail":
            need(j["status"]=="running","not running")
            reason=e["reason"];need(reason in TRANSIENT|BLOCKED,"unknown failure category")
            need(COMMIT.fullmatch(e["checkpoint"]),"missing failure checkpoint")
            if j.get("run"):need(e.get("run")==j["run"] and e.get("terminal") is True,"run still active or unknown")
            else:need(e.get("noRunConfirmed") is True,"unconfirmed launch")
            failures=j["failures"];failures[reason]=failures.get(reason,0)+1
            retry=reason in TRANSIENT and j["attempts"]<2 and failures[reason]<2
            j.update(status="retry_ready" if retry else "blocked",reason=reason if retry or reason in BLOCKED else "repeat_failure",checkpoint=e["checkpoint"])
            j.pop("run",None)
        elif kind=="block":
            need(j["status"] in {"pending","retry_ready"} and e["reason"] in BLOCKED and COMMIT.fullmatch(e["checkpoint"]),"invalid block")
            j.update(status="blocked",reason=e["reason"],checkpoint=e["checkpoint"])
        elif kind=="unblock":
            need(j["status"]=="blocked" and j["attempts"]<2 and j.get("reason")!="repeat_failure" and COMMIT.fullmatch(e["newEvidence"]),"not safely unblocked")
            need(e.get("gateVerified") is True,"unverified gate")
            j.update(status="pending",gateEvidence=e["newEvidence"])
        else:raise ValueError("unknown event")
    return jobs
def plan(reg,events,budget=3):
    need(type(budget) is int and 1<=budget<=reg["maxCycles"],"budget")
    jobs=replay(reg,events)
    active=[k for k,j in jobs.items() if j["status"]=="running"]
    ready=sorted((k for k,j in jobs.items() if eligible(j,jobs)),key=lambda k:(jobs[k]["priority"],k))
    return {"counts":dict(Counter(j["status"] for j in jobs.values())),"active":active,
            "next":None if active else (ready[0] if ready else None),
            "ready":ready[:budget],"reconcile":active,
            "blocked":[{"id":k,"reason":j.get("reason")} for k,j in jobs.items() if j["status"]=="blocked"],
            "note":"Plan only: never dispatch commands or infer CI success. Replan after every verified event."}
class Tests(unittest.TestCase):
    def setUp(self):
        self.sha="a"*40;self.c="https://github.com/colynky-wq/jra-auto-prediction/commit/"+self.sha
        self.run="https://github.com/colynky-wq/jra-auto-prediction/actions/runs/1"
        self.reg={"researchOnly":True,"maxCycles":3,"jobs":[{"id":k,"priority":p,"inputCommit":self.sha,"status":"pending","dependsOn":d} for k,p,d in [("first",1,[]),("next",2,["first"]),("other",3,[])]]}
    def e(self,n,kind,**kw):return {"seq":n,"id":"first","event":kind,"inputCommit":self.sha,**kw}
    def start(self,n):return self.e(n,"start",checkpoint=self.c)
    def test_priority(self):self.assertEqual(plan(self.reg,[])["next"],"first")
    def test_active_blocks_duplicate(self):
        self.assertIsNone(plan(self.reg,[self.start(1)])["next"])
        with self.assertRaises(ValueError):replay(self.reg,[self.start(1),self.start(2)])
    def test_verify_and_dependency(self):
        e=[self.start(1),self.e(2,"attach_run",run=self.run),self.e(3,"verify",run=self.run,conclusion="success",outputChecked=True,checkpoint=self.c,outputSHA256="b"*64)]
        self.assertEqual(plan(self.reg,e)["next"],"next")
        e[-1]["outputChecked"]=False
        with self.assertRaises(ValueError):replay(self.reg,e)
    def test_retry_exhaustion(self):
        e=[self.start(1),self.e(2,"fail",reason="timeout",checkpoint=self.c,noRunConfirmed=True),self.start(3),self.e(4,"fail",reason="timeout",checkpoint=self.c,noRunConfirmed=True)]
        self.assertEqual(plan(self.reg,e)["next"],"other")
        self.assertEqual(replay(self.reg,e)["first"]["reason"],"repeat_failure")
    def test_permanent_block(self):
        e=[self.start(1),self.e(2,"fail",reason="provenance",checkpoint=self.c,noRunConfirmed=True)]
        self.assertEqual(plan(self.reg,e)["next"],"other")
    def test_unknown_run(self):
        with self.assertRaises(ValueError):replay(self.reg,[self.start(1),self.e(2,"attach_run",run=self.run),self.e(3,"fail",reason="timeout",checkpoint=self.c,run=self.run,terminal=False)])
    def test_changed_input(self):
        e=self.start(1);e["inputCommit"]="b"*40
        with self.assertRaises(ValueError):replay(self.reg,[e])
    def test_sequence(self):
        with self.assertRaises(ValueError):replay(self.reg,[self.start(2)])
    def test_cycle(self):
        self.reg["jobs"][0]["dependsOn"]=["next"]
        with self.assertRaises(ValueError):initialize(self.reg)
    def test_unblock_evidence(self):
        e=[self.e(1,"block",reason="data",checkpoint=self.c),self.e(2,"unblock",newEvidence=self.c,gateVerified=True)]
        self.assertEqual(plan(self.reg,e)["next"],"first")
        e[1]["gateVerified"]=False
        with self.assertRaises(ValueError):replay(self.reg,e)
if __name__=="__main__":
    if sys.argv[1:]==["--test"]:unittest.main(argv=[sys.argv[0]],verbosity=2)
    else:
        reg=json.loads(Path(sys.argv[1]).read_text());events=json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv)>2 else []
        print("SUPERVISOR_PLAN",json.dumps(plan(reg,events),ensure_ascii=False))
