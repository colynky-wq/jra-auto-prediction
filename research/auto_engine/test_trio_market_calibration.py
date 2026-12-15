import unittest
from trio_market_calibration import mix, classify, calibrate, bootstrap_day
class Test(unittest.TestCase):
    def test_normalized(self):
        m={(1,2,3):.4,(1,2,4):.6}
        p=mix(m,m)
        for k in m:self.assertAlmostEqual(p[k],m[k])
    def test_mix(self):
        p=mix({(1,2,3):.4,(1,2,4):.6},{(1,2,3):.8,(1,2,4):.2},1,.5)
        self.assertAlmostEqual(sum(p.values()),1)
    def test_day_bootstrap(self):
        self.assertEqual(bootstrap_day([("1",1.),("2",3.)]),[1.,2.])
    def test_fit(self):
        m={(1,2,3):.4,(1,2,4):.6}
        a={(1,2,3):.8,(1,2,4):.2}
        p=calibrate([{"market":m,"ai":a,"truth":(1,2,3)}],[(1,0),(1,1)])
        self.assertEqual(p["weightAI"],1)
if __name__=="__main__":unittest.main()
