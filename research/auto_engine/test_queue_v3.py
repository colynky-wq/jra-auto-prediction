from pathlib import Path
import tempfile, unittest
from queue_v3 import checkpoint,verified,save,sha,JOBS,OUTPUTS
from feature_inventory_v3 import present
class Test(unittest.TestCase):
    def test_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);data=checkpoint(out,"a")
            self.assertEqual(set(data["jobs"]),set(JOBS))
            save(out/"queue.json",data)
            self.assertEqual(checkpoint(out,"a"),data)
            with self.assertRaises(ValueError):checkpoint(out,"b")
    def test_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d);p=out/OUTPUTS["feature_inventory"][0];p.write_text("x")
            state={"status":"completed","sha256":{p.name:sha(p)}}
            self.assertTrue(verified(out,"feature_inventory",state))
            p.write_text("changed")
            self.assertFalse(verified(out,"feature_inventory",state))
    def test_pending(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(verified(Path(d),"audit",{"status":"pending"}))
    def test_presence(self):
        self.assertTrue(present(0));self.assertFalse(present(None));self.assertFalse(present(float("nan")))
if __name__=="__main__":unittest.main()
