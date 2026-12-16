import tempfile,subprocess,unittest
from pathlib import Path
from snapshot_gate_v5 import choose,snapshot,INPUTS
class Test(unittest.TestCase):
    def test_decisions(self):
        self.assertEqual(choose("a",None,False),("run","no_previous_snapshot"))
        self.assertEqual(choose("a","b",True),("run","snapshot_changed"))
        self.assertEqual(choose("a","a",False),("run","checkpoint_missing_incomplete_or_invalid"))
        self.assertEqual(choose("a","a",True),("skip","same_snapshot_verified_complete"))
    def test_real_git_objects(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def git(*args):subprocess.run(["git","-C",d,*args],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            def commit():
                git("add",".");git("commit","-m","fixture")
            git("init");git("config","user.email","test@example.invalid");git("config","user.name","test")
            for name in INPUTS:
                p=root/name
                if name in ("reports","production"):p=p/"fixture.json"
                p.parent.mkdir(parents=True,exist_ok=True);p.write_text("first")
            commit();a=snapshot(root)
            (root/"README.md").write_text("unrelated");commit();b=snapshot(root)
            self.assertNotEqual(a["commit"],b["commit"]);self.assertEqual(a["key"],b["key"])
            (root/"reports/fixture.json").write_text("second");commit();c=snapshot(root)
            self.assertNotEqual(b["key"],c["key"])
            self.assertEqual(choose(c["key"],b["key"],True)[0],"run")
            (root/"production/fixture.json").write_text("new");commit()
            self.assertNotEqual(c["key"],snapshot(root)["key"])
    def test_missing_input(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            subprocess.run(["git","init",d],check=True,capture_output=True)
            subprocess.run(["git","-C",d,"-c","user.name=test","-c","user.email=t@example.invalid","commit","--allow-empty","-m","empty"],check=True,capture_output=True)
            with self.assertRaises(ValueError):snapshot(root)
if __name__=="__main__":unittest.main()
