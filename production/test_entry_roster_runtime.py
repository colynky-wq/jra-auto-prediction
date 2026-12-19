"""Offline cancellation regression; no live network or model invocation."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
import pandas as pd
from capture_integrity_runtime import (record_entry_roster, record_entry_odds_reconciliation,
                                       validate_journal_record)
from entry_roster_runtime import (EntryRosterError, EntryOddsMismatch, build_active_frame,
    current_entry_rows, roster_evidence, snapshot_runners, compare_odds, reconcile_frames,
    withdrawal_status)

# The live checkout uses BS4. The standalone harness can exercise the same
# parser functions against XML-compatible fixtures on hosts lacking BS4.
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None


class Tag:
    def __init__(self, node, parent=None):
        self.node, self.parent = node, parent
        self.children = [Tag(c, self) for c in node]
    def get(self, key, default=None):
        return self.node.get(key, default)
    def get_text(self, sep=" ", strip=False):
        values = list(self.node.itertext())
        return sep.join(v.strip() for v in values if v.strip()) if strip else sep.join(values)
    def find_all(self, name, recursive=True):
        result = []
        for child in self.children:
            if child.node.tag == name:result.append(child)
            if recursive:result.extend(child.find_all(name))
        return result
    def find_parent(self, name):
        p=self.parent
        while p is not None:
            if p.node.tag==name:return p
            p=p.parent
        return None
    def select_one(self, selector):
        if selector.startswith("."):
            name=None; cls=selector[1:]
        else:
            name,cls=selector.split(".")
        def walk(node):
            for child in node.children:
                if (name is None or child.node.tag==name) and cls in child.get("class","").split():
                    return child
                found=walk(child)
                if found:return found
            return None
        return walk(self)
    def find(self, string=None):
        return None
    def extract(self):
        self.parent.node.remove(self.node)
        self.parent.children.remove(self)


def table(html):
    if BeautifulSoup is not None:
        return BeautifulSoup(html,"html.parser").find("table")
    return Tag(ET.fromstring(html))


RID="202609050401"
DAY="20261219"
T=datetime(2026,12,19,9,48,tzinfo=timezone(timedelta(hours=9)))
def active(number, frame="<td>1</td>", past=""):
    return (f"<tr>{frame}<td>{number}</td><td><a>馬{number}</a> 470kg(+2)"
            "<p class='trainer'>調教師<span class='division'>(栗東)</span></p></td>"
            "<td>牡4 58.0kg <a>騎手</a></td>" + past + "</tr>")
def cancelled(number, label="出走取消", frame="<td>2</td>"):
    return f"<tr>{frame}<td>{number}</td><td><a>馬{number}</a> {label}</td><td></td></tr>"
def wrapped(*rows):
    return "<table>"+"".join(rows)+"</table>"


class EntryRosterTests(unittest.TestCase):
    def setUp(self):
        self.html=wrapped(active(1),cancelled(2),active(3))
        self.frame=build_active_frame(table(self.html),RID)
        self.roster=self.frame.attrs["jraEntryRoster"]

    def test_explicit_cancellation_with_missing_model_fields(self):
        self.assertEqual(self.frame["馬番"].tolist(),[1,3])
        self.assertEqual(self.roster,{"declaredNumbers":[1,2,3],"activeNumbers":[1,3],
                                     "withdrawn":[{"number":2,"status":"取消"}]})
        self.assertEqual(self.frame["馬体重"].tolist(),[470,470])
        self.assertEqual(self.frame["調教師_JRA"].tolist(),["調教師","調教師"])

    def test_merged_cancellation_cell_is_retained_but_incomplete_active_fails(self):
        merged="<tr><td>2</td><td>2</td><td colspan='2'>出走取消</td></tr>"
        d=build_active_frame(table(wrapped(active(1),merged,active(3))),RID)
        self.assertEqual(d.attrs["jraEntryRoster"],self.roster)
        r=snapshot_runners(table(wrapped(active(1),merged,active(3))),d,DAY,lambda name,age,date:name)
        self.assertEqual(r[1]["withdrawalStatus"],"取消")
        self.assertIsNone(r[1]["age"])
        with self.assertRaises(EntryRosterError):
            build_active_frame(table(wrapped(active(1),merged.replace("出走取消","馬2"),active(3))),RID)

    def test_no_withdrawal_preserves_active_features(self):
        rows=[]
        for n,weight in ((1,"472kg(初出走)"),(2,"４８０ｋｇ（−４）"),(3,"488kg(+2)"),(4,"馬体重未発表")):
            rows.append(active(n).replace("470kg(+2)",weight))
        d=build_active_frame(table(wrapped(*rows)),RID).set_index("馬番")
        self.assertEqual(d.index.tolist(),[1,2,3,4])
        self.assertEqual(d.loc[[1,2,3],"馬体重"].tolist(),[472,480,488])
        self.assertEqual(d.loc[[2,3],"増減"].tolist(),[-4,2])
        self.assertTrue(pd.isna(d.at[1,"増減"]))
        self.assertTrue(pd.isna(d.at[4,"馬体重"]))
        self.assertEqual(d.attrs["jraEntryRoster"]["withdrawn"],[])

    def test_exclusion_distinct_and_history_ignored(self):
        p=active(1,past="<td>前走 競走除外<table><tr><td>1</td><td>1</td><td>出走取消</td><td>牡4</td></tr></table></td>")
        d=build_active_frame(table(wrapped(p,cancelled(2,"競走除外"),active(3))),RID)
        self.assertEqual(d["馬番"].tolist(),[1,3])
        self.assertEqual(d.attrs["jraEntryRoster"]["withdrawn"],[{"number":2,"status":"除外"}])
        for text in ("出走取消予定","取消馬について","テスト取消馬"):
            self.assertIsNone(withdrawal_status(text))
        self.assertEqual(withdrawal_status("（出走取り消し）"),"取消")
        self.assertEqual(withdrawal_status("競走除外"),"除外")

    def test_shared_frame_and_active_data(self):
        html=wrapped(active(1,frame="<td rowspan='2'>1</td>"),
                     cancelled(2,frame=""),active(3))
        d=build_active_frame(table(html),RID)
        self.assertEqual(d.attrs["jraEntryRoster"],self.roster)
        self.assertEqual(d["年齢"].tolist(),[4,4])
        self.assertEqual(d["斤量"].tolist(),[58,58])

    def test_duplicate_and_missing_active_name_fail_closed(self):
        with self.assertRaises(EntryRosterError):
            build_active_frame(table(wrapped(active(1),active(1))),RID)
        invalid=active(3).replace("<a>馬3</a>","")
        with self.assertRaises(EntryRosterError):
            build_active_frame(table(wrapped(active(1),invalid)),RID)

    def test_active_missing_odds_held_not_cancelled(self):
        r=compare_odds(self.roster,[1,3],[1,2])
        self.assertEqual(r["status"],"active_odds_missing")
        self.assertEqual(r["missingActiveOdds"],[3])
        self.assertEqual(r["confirmedWithdrawalsInOdds"],[2])
        with self.assertRaisesRegex(EntryOddsMismatch,"active_odds_missing"):
            reconcile_frames(self.frame,pd.DataFrame({"馬番":[1,2],"単勝オッズ":[2.,3.]}))

    def test_confirmed_withdrawal_only_can_be_ignored(self):
        events=[]
        e,o=reconcile_frames(self.frame,pd.DataFrame({"馬番":[3,2,1],"単勝オッズ":[2.,100.,3.]}),
                             audit=lambda r,e:events.append(e))
        self.assertEqual(e["馬番"].tolist(),[1,3]);self.assertEqual(o["馬番"].tolist(),[1,3])
        self.assertEqual(events[0]["status"],"matched_with_withdrawals")
        self.assertEqual(events[0]["confirmedWithdrawalsInOdds"],[2])
        with self.assertRaisesRegex(EntryOddsMismatch,"unconfirmed_extra_odds"):
            reconcile_frames(self.frame,pd.DataFrame({"馬番":[1,3,4],"単勝オッズ":[2.,3.,4.]}))
        with self.assertRaisesRegex(EntryOddsMismatch,"duplicate_odds_entries"):
            reconcile_frames(self.frame,pd.DataFrame({"馬番":[1,3,3],"単勝オッズ":[2.,3.,3.]}))

    def test_removed_prediction_rows_and_invalid_numbers_fail(self):
        self.assertEqual(compare_odds(self.roster,[1],[1,3])["status"],"active_parser_mismatch")
        with self.assertRaises(EntryRosterError):
            reconcile_frames(self.frame,pd.DataFrame({"馬番":[1.,3.],"単勝オッズ":[2.,3.]}))

    def test_snapshot_keeps_cancelled_number_without_guessing_name_or_age(self):
        r=snapshot_runners(table(self.html),self.frame,DAY,lambda name,age,date:f"{name}-{age}")
        self.assertEqual([v["number"] for v in r],[1,2,3])
        self.assertEqual(r[1],{"number":2,"name":None,"age":None,"horseKey":None,
                               "withdrawn":True,"withdrawalStatus":"取消"})
        self.assertEqual(r[0]["horseKey"],"馬1-4")
        with self.assertRaises(ValueError):
            snapshot_runners(table(self.html),self.frame.iloc[:1],DAY,lambda *a:"never")

    def test_declared_documents_before_after_and_diagnostics_are_immutable(self):
        before=build_active_frame(table(wrapped(active(1),active(2),active(3))),RID)
        self.assertEqual(before.attrs["jraEntryRoster"]["activeNumbers"],[1,2,3])
        with tempfile.TemporaryDirectory() as root:
            a=record_entry_roster(root,DAY,RID,T,before.attrs["jraEntryRoster"],"a"*64,True)
            initial=a.read_bytes()
            b=record_entry_roster(root,DAY,RID,T+timedelta(seconds=20),self.roster,"b"*64,True)
            self.assertNotEqual(a,b);self.assertEqual(a.read_bytes(),initial)
            self.assertEqual(record_entry_roster(root,DAY,RID,T,before.attrs["jraEntryRoster"],"a"*64,True),a)
            result=compare_odds(self.roster,[1,3],[1,2])
            c=record_entry_odds_reconciliation(root,DAY,RID,T+timedelta(seconds=25),self.roster,result)
            report=validate_journal_record(c.read_bytes(),DAY,"entry_odds_reconciliation",c.name)
            self.assertEqual(report["reconciliation"]["status"],"active_odds_missing")
            self.assertFalse(report["eligibleForFormalValidation"])
            self.assertEqual(len(list(Path(root).rglob("*.json"))),3)
            bad=dict(result);bad["status"]="matched"
            with self.assertRaises(ValueError):
                record_entry_odds_reconciliation(root,DAY,RID,T,self.roster,bad)
            doc=json.loads(c.read_bytes());doc["reconciliation"]["status"]="matched"
            with self.assertRaises(ValueError):
                validate_journal_record(json.dumps(doc),DAY,"entry_odds_reconciliation",c.name)

    def test_roster_and_reconciliation_survive_failed_push(self):
        from live_bundle_publisher import Outbox
        from test_live_bundle_publisher import command, ControlledGit
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);repo=root/"repo";remote=root/"remote.git";outbox=root/"outbox"
            repo.mkdir()
            command(repo,"init","-b","main")
            command(repo,"config","user.name","test")
            command(repo,"config","user.email","test@example.invalid")
            command(repo,"commit","--allow-empty","-m","fixture")
            command(repo,"clone","--bare",str(repo),str(remote))
            command(repo,"remote","add","origin",str(remote))
            before=build_active_frame(table(wrapped(active(1),active(2),active(3))),RID)
            a=record_entry_roster(repo,DAY,RID,T,before.attrs["jraEntryRoster"],"a"*64,True)
            b=record_entry_roster(repo,DAY,RID,T+timedelta(seconds=1),self.roster,"b"*64,True)
            report=compare_odds(self.roster,[1,3],[1,2,3])
            c=record_entry_odds_reconciliation(repo,DAY,RID,T+timedelta(seconds=2),self.roster,report)
            originals={p.relative_to(repo).as_posix():p.read_bytes() for p in (a,b,c)}
            box=Outbox(repo,outbox,DAY,git=ControlledGit(repo,{"push":1}),today=lambda:"2026-12-19")
            box.capture()
            self.assertFalse(box.publish())
            self.assertTrue(set(originals)<=set(box.state["pending"]))
            resumed=Outbox(repo,outbox,DAY,today=lambda:"2026-12-19")
            self.assertTrue(resumed.publish())
            fresh=root/"restart"
            command(root,"clone",str(remote),str(fresh))
            for rel,raw in originals.items():self.assertEqual((fresh/rel).read_bytes(),raw)
            self.assertFalse(resumed.state["pending"])

    def test_all_withdrawn_no_false_active_field(self):
        d=build_active_frame(table(wrapped(cancelled(1),cancelled(2))),RID)
        self.assertEqual(len(d),0)
        self.assertEqual(compare_odds(d.attrs["jraEntryRoster"],[],[])["status"],"no_active_field")


if __name__=="__main__":
    unittest.main()
