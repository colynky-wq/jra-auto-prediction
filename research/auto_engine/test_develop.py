"""Offline checks of the weekly development protocol on synthetic race cards."""
import unittest
from datetime import timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd

import develop as dev


def history():
    rows = []
    for idx, day in enumerate(["2022-01-01", "2023-01-02", "2024-01-01", "2025-01-01"]):
        for race in range(2):
            for i in range(1, 5):
                rank = (idx + i - 1) % 4 + 1
                rows.append(dict(日付=pd.Timestamp(day), レースID=f"{idx}-{race}", 馬番=i,
                                 馬キー=f"{race}-{i}", 年齢=idx+2, 斤量=55, 騎手=str(i),
                                 調教師="stable", 着順=float(rank), 人気=float(i),
                                 出典="test", 芝ダ="芝", 距離=1600, クラス="1勝", 障害=False,
                                 馬体重=450.0 if i != 1 else np.nan, 増減=0, タイム秒=95.0+rank,
                                 上がり3F=32.0+rank, 初角=float(i), 頭数=4))
    return pd.DataFrame(rows)


def features(data):
    return dev.build_frame(data, dev.WINDOWS[0])[0]


class DevelopmentTests(unittest.TestCase):
    def test_weekly_and_repeatable(self):
        start = dev.FIRST_MONDAY
        self.assertEqual(dev.experiment(start), dev.experiment(start + timedelta(days=6)))
        self.assertNotEqual(dev.experiment(start)[1], dev.experiment(start + timedelta(days=7))[1])
        self.assertEqual(len(dev.WINDOWS), len(set(dev.WINDOWS)))
        self.assertEqual(dev.experiment(start + timedelta(weeks=len(dev.WINDOWS)))[1],
                         dev.WINDOWS[0])

    def test_results_and_current_prices_cannot_change_that_days_features(self):
        data = history()
        original = features(data)
        current = data["日付"].dt.year.eq(2024)
        # Also reverse the earlier race that day, with the same jockeys and trainer.
        for key in ("着順", "人気", "初角", "タイム秒", "上がり3F"):
            data.loc[current, key] = data.loc[current, key].to_numpy()[::-1]
        data["単勝オッズ"] = 123.45
        changed = features(data)
        names = dev.recipes(original)["combined"]
        self.assertNotIn("市場ロジット", names)
        self.assertNotIn("人気", names)
        pd.testing.assert_frame_equal(original.loc[current, names], changed.loc[current, names],
                                      check_exact=True)
        self.assertFalse(original["recent_finish"].equals(changed["recent_finish"]))

    def test_future_rows_and_weights_do_not_change_prefix(self):
        data = history()
        prefix = features(data[data["日付"].dt.year <= 2024])
        data.loc[data["日付"].dt.year == 2025, "馬体重"] = 800.0
        pd.testing.assert_frame_equal(prefix, features(data).iloc[:len(prefix)], check_exact=True)
        self.assertTrue((prefix.loc[prefix["馬番"] == 1, "馬体重f"] == 470).all())

    def test_windows_and_first_start(self):
        f = features(history())
        horse = f[(f["馬番"] == 1) & f["レースID"].str.endswith("-0")]
        self.assertTrue(np.isnan(horse["recent_finish"].iloc[0]))
        self.assertAlmostEqual(horse["recent_finish"].iloc[-1], 0.5)
        self.assertAlmostEqual(horse["trend_finish"].iloc[-1], 1/6, places=6)

    def test_invalid_labels_exclude_whole_race(self):
        for value in (np.nan, 1.0):
            data = history()
            data.loc[1, "着順"] = value
            f, count = dev.build_frame(data, dev.WINDOWS[0])
            self.assertEqual(count, 1)
            self.assertNotIn("0-0", set(f["レースID"]))

    def test_same_day_duplicate_and_future_year_rejected(self):
        data = history()
        data.loc[4, "馬キー"] = data.loc[0, "馬キー"]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            features(data)
        data = history()
        data.loc[0, "日付"] = pd.Timestamp("2026-01-01")
        with self.assertRaisesRegex(ValueError, "history date"):
            features(data)

    def test_selection_and_training_cutoffs(self):
        frame = features(history())
        with self.assertRaisesRegex(ValueError, "holdout"):
            dev.develop(frame)
        with self.assertRaisesRegex(ValueError, "training cutoff"):
            dev.train(frame[frame["日付"].dt.year <= 2024], list(dev.FEATURES))
        with self.assertRaisesRegex(ValueError, "unregistered"):
            dev.train(frame[frame["日付"].dt.year <= 2023], list(dev.FEATURES) + ["勝ち"])

    def test_model_roundtrip_and_control_not_selected(self):
        f = features(history())
        with patch.dict(dev.TRAIN_PARAMS, min_data_in_leaf=1):
            pick, scores, models = dev.develop(f[f["日付"].dt.year <= 2024], rounds=3)
        self.assertEqual(set(scores), {"control", "form", "field", "combined"})
        self.assertNotEqual(pick, "control")
        model = dev.lgb.Booster(model_str=models[pick].decode())
        p = dev.predict(model, f)
        np.testing.assert_allclose(p.reshape(-1, 4).sum(axis=1), 1)
        self.assertEqual(dev.metrics(f, p)["races"], 8)
        with self.assertRaisesRegex(ValueError, "unexpected holdout"):
            dev.evaluate(f, models, pick)

    def test_no_checkout_writes(self):
        with self.assertRaisesRegex(ValueError, "external directory"):
            dev.run(dev.ROOT / "production" / "new-model", dev.FIRST_MONDAY)


if __name__ == "__main__":
    unittest.main()
