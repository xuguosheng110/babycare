import unittest
from babycare.retention_tiers import plan_segment

class TierTests(unittest.TestCase):
    def plan(self,a,b,events=(),**kw):
        return plan_segment(a,b,events,validation=False,unknown=False,substream_complete=True,**kw)
    def test_ordinary_sub(self):
        self.assertEqual(self.plan(0,5)['tier'],'sub')
    def test_before_after_and_overlap(self):
        for a,b in [(0,10),(20,25),(25,30),(10,20)]:
            self.assertEqual(self.plan(a,b,[(20,20)])['tier'],'main_and_sub')
        self.assertEqual(self.plan(31,32,[(20,20)])['tier'],'sub')
    def test_defaults_protect(self):
        r=plan_segment(0,5,[]);self.assertEqual(r['tier'],'main_and_sub');self.assertFalse(r['delete_allowed'])
    def test_missing_sub_and_protected(self):
        self.assertEqual(plan_segment(0,1,[],validation=False,unknown=False)['tier'],'main_and_sub')
        self.assertEqual(self.plan(0,1,protected=True)['tier'],'main_and_sub')
    def test_invalid(self):
        for args in [(0,0,[]),(True,1,[]),(0,float('inf'),[]),(0,1,[(2,1)]),(0,1,[(0,10**400)])]:
            with self.assertRaises(ValueError):plan_segment(*args)
    def test_never_delete(self):
        self.assertFalse(self.plan(0,5)['delete_allowed'])
