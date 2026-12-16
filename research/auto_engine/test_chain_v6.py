import unittest
from queue_v3 import JOBS
from chain_v6 import decision
class Test(unittest.TestCase):
    def state(self,*values):return dict(zip(JOBS,values))
    def test_first(self):
        self.assertEqual(decision(self.state("pending","pending","pending"),0,3),("advance","audit"))
    def test_second(self):
        self.assertEqual(decision(self.state("completed","pending","pending"),1,3),("advance","model_comparison"))
    def test_budget(self):
        self.assertEqual(decision(self.state("completed","pending","pending"),1,1),("budget_exhausted",None))
    def test_done(self):
        self.assertEqual(decision(self.state("completed","completed","completed"),3,3),("complete",None))
    def test_bad_states(self):
        for states,used,limit in [(self.state("pending","completed","pending"),1,3),(self.state("failed","pending","pending"),0,3),(self.state("running","pending","pending"),0,3),(self.state("completed","pending","pending"),0,3),(self.state("pending","pending","pending"),0,4)]:
            with self.subTest(states=states,used=used,limit=limit):
                with self.assertRaises(ValueError):decision(states,used,limit)
if __name__=="__main__":unittest.main()
