"""Verify the high-pace gate has no access to measured pace on test day."""
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

from research_longshot_clock_gate import gate, KEY, PACE_INPUT, read, route

HERE = Path(__file__).resolve().parents[1]/"research"/"longshot_scenarios_20261212"


class GateTest(unittest.TestCase):
    def test_clock_and_payout_cannot_enter(self):
        model = read(HERE/"models.json")["clock"]
        x = pd.DataFrame([model["mean"]]*3,columns=PACE_INPUT)
        x["day"] = pd.Timestamp("2026-03-01")
        x["straight"] = [False,True,False]
        x["venue"],x["surface"],x["distance"],x["length"] = "05","芝",1600,600
        x["frontCount"] = 8
        keys = pd.MultiIndex.from_frame(x[KEY].iloc[:1])
        counts = pd.Series([4,4,2])
        before = gate(x,counts,keys,model)
        x["seconds"],x["paid3"] = 32.,99999
        after = gate(x,counts,keys,model)
        pd.testing.assert_frame_equal(before,after)
        self.assertEqual(after.use.tolist(),[True,False,False])

    def test_ledger(self):
        flags = pd.read_csv(HERE/"gate_ledger.csv",index_col="raceID")
        tickets = pd.read_csv(HERE/"tickets.csv")
        self.assertEqual(len(flags),415)
        self.assertTrue(flags.index.is_unique)
        self.assertFalse((flags.use & ~flags.eligible).any())
        for label,part in tickets.groupby("group"):
            out = route(part,flags)
            base = out[out.model.eq("baseline")].set_index("raceID")
            extra = out[out.model.eq("pace")].set_index("raceID")
            for k in (2,3):
                diff = extra[f"paid{k}"]-base[f"paid{k}"]
                self.assertTrue(diff.eq(flags.loc[diff.index,f"diff{k}"]).all())
                summary = pd.read_csv(HERE/"gate.csv")
                record = summary[(summary.group==label)&(summary["count"]==k)].iloc[0]
                self.assertEqual(diff.sum(),record.payoutDelta)
                self.assertEqual(len(diff),record.races)
                self.assertEqual(extra[f"hit{k}"].sum(),record.paceHits)
                self.assertTrue(np.isclose(extra[f"paid{k}"].mean()/k,record.paceROI))


if __name__=="__main__":
    unittest.main()
