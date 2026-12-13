"""Regression checks for the frozen December 13 agreement study."""
import hashlib
import json
import unittest

import pandas as pd
from research_signal_stability import stress
from research_wide_agreement import OUT, check_payment, check_record, metrics, read


class Study(unittest.TestCase):
    def test_receipt_identity_and_pairs(self):
        roster = {"1":"a", "2":"b", "3":"c"}
        raw = dict(prediction=dict(raceID="123", horses=[
            dict(number=int(k), name=v) for k, v in roster.items()]))
        receipt = dict(id="123", url="/123", podium=[2, 1, 3], scratch=[],
                       roster=hashlib.sha256(json.dumps(roster, sort_keys=True).encode()).hexdigest(),
                       win=220, wide=[[1, 2, 310], [1, 3, 740], [2, 3, 430]])
        self.assertEqual(check_payment(raw, receipt)[1, 3], 740)
        for change in [dict(id="124", url="/124"), dict(roster="wrong"), dict(scratch=[1]),
                       dict(wide=[[1, 2, 310]]*3), dict(win=0)]:
            with self.assertRaises(ValueError):
                check_payment(raw, {**receipt, **change})

    def test_pilot(self):
        entry = read(OUT/"pilot/202609050412.json")
        wide = read(OUT/"extraWide.json")
        check_record(entry)
        self.assertEqual(entry["source"], wide["source"])
        self.assertFalse(wide["full"] or wide["small"] or entry["decisions"]["both"]["selected"])
        with self.assertRaises(ValueError):
            check_record(dict(entry, created=entry["deadline"]))

    def test_metrics(self):
        cohort = pd.read_csv(OUT/"day13_settled.csv")
        self.assertEqual(cohort.status.value_counts().to_dict(),
                         {"settled":32, "excludedRunner":1, "waiting":1})
        common = next(r for r in metrics("day13",cohort) if r["rule"]=="common")
        self.assertEqual((common["n"],common["entered"],common["hits"],common["net"]),
                         (32,7,1,-1320))
        cohort.loc[cohort.full, "paid"] = float("nan")
        with self.assertRaises(ValueError):
            metrics("day13",cohort)

    def test_filter_replay(self):
        self.assertEqual(len(read(OUT/"model.json")["coefficients"]), 3)
        t = pd.read_csv(OUT/"paid.csv")
        for mask, expected in [(t.full,(71,24,1830)), (t.full&t.small,(67,22,690))]:
            self.assertEqual((mask.sum(),t.hit[mask].sum(),(t.paid[mask]-600).sum()),expected)
        x = pd.read_csv(OUT/"stress.csv")
        self.assertEqual((len(x),x.available.sum(),x.entered.sum(),x.retained.sum()),(101,78,6,1))
        self.assertTrue((x.retained==x.kept.gt(.5)).all())
        self.assertFalse((x.retained&~x.entered).any())

    def test_stress_requires_previous_day(self):
        t = pd.DataFrame(dict(number=[2,1,3], popularity=[2,1,3], odds=[3.,2.,4.], day=[2]*3))
        past = t.iloc[:2].assign(id="p",day=1,final=[2.,5.])
        quotes = stress(t,past)
        self.assertAlmostEqual((1/quotes).sum(),(1/t.odds).sum())
        self.assertTrue(quotes.ge(1).all())
        for bad in [past.assign(day=2),past.assign(final=[2.,None]),past.assign(id=["a","b"])]:
            with self.assertRaises(ValueError):
                stress(t,bad)

    def test_auxiliary_coverage(self):
        w = pd.read_csv(OUT/"clock.csv")
        c = pd.read_csv(OUT/"incidents.csv")
        self.assertEqual((len(w),w.id.nunique(),w.groupby("id").n.first().sum()),(157,10,158))
        self.assertFalse(c.duplicated(["id","horse"]).any())
        self.assertEqual((len(c),c.valid.sum()),(88,75))
