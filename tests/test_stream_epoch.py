import unittest
from experiments.stream_epoch import StreamEpoch

class EpochTests(unittest.TestCase):
    def sample(self,g,p=0,t=0,s='a'):
        return g.observe(session_id=s,source_pts_s=p,observed_monotonic_s=t)
    def test_start_and_ordered(self):
        g=StreamEpoch(); a=self.sample(g); b=self.sample(g,.1,.1)
        self.assertEqual(a['reasons'],['start']); self.assertTrue(a['unknown']); self.assertEqual(b['epoch'],1); self.assertTrue(b['accepted_for_temporal_evidence'])
    def test_backward_duplicate(self):
        for second in [0,.25]:
            g=StreamEpoch(); self.sample(g,.25); b=self.sample(g,second,.1)
            self.assertEqual(b['epoch'],2); self.assertIn('pts_non_increasing',b['reasons']); self.assertFalse(b['accepted_for_temporal_evidence']); self.assertTrue(b['reset_temporal_evidence']); self.assertEqual(self.sample(g,second+.1,.2)['epoch'],2)
    def test_reconnect(self):
        g=StreamEpoch(); self.sample(g); b=self.sample(g,.1,.1,'b'); self.assertEqual(b['epoch'],2); self.assertIn('session_changed',b['reasons'])
    def test_gaps(self):
        for p,t,reason in [(1,.1,'source_gap'),(.1,1,'arrival_gap'),(1,1,'source_gap')]:
            g=StreamEpoch(); self.sample(g); b=self.sample(g,p,t); self.assertEqual(b['epoch'],2); self.assertIn(reason,b['reasons'])
    def test_exact_boundary(self):
        g=StreamEpoch(); self.sample(g); self.assertEqual(self.sample(g,.5,.5)['epoch'],1)
    def test_invalid_does_not_mutate(self):
        for p,t,s in [(True,.1,'a'),(float('nan'),.1,'a'),(.1,-1,'a'),(.1,.1,''),(10**400,.1,'a'),(.1,float('inf'),'a')]:
            g=StreamEpoch(); self.sample(g)
            with self.assertRaises(ValueError): self.sample(g,p,t,s)
            self.assertEqual(self.sample(g,.1,.1)['epoch'],1)
    def test_arrival_backwards_session(self):
        g=StreamEpoch(); self.sample(g,0,1)
        with self.assertRaises(ValueError): self.sample(g,.1,.9,'b')
        self.assertEqual(self.sample(g,.1,1.1)['epoch'],1)
    def test_big_ints(self):
        g=StreamEpoch(max_gap_s=2); self.sample(g,2**53,0); self.assertEqual(self.sample(g,2**53+1,1)['epoch'],1)
        self.assertEqual(self.sample(g,2**53+1,2)['epoch'],2)
    def test_derived_overflow_atomic(self):
        g=StreamEpoch(); self.sample(g,-1e308)
        with self.assertRaises(ValueError): self.sample(g,1e308,.1)
        self.assertEqual(self.sample(g,-1e308,.2)['epoch'],2)
    def test_integer_delta_overflow(self):
        g=StreamEpoch(); self.sample(g,-10**308)
        with self.assertRaises(ValueError): self.sample(g,10**308,.1)
        self.assertEqual(self.sample(g,-10**308,.2)["epoch"],2)
    def test_config(self):
        for v in [True,False,0,-1,float('inf'),float('nan'),10**400,'1']:
            with self.assertRaises(ValueError): StreamEpoch(max_gap_s=v)
    def test_never_authorizes_clock_or_deletion(self):
        g=StreamEpoch()
        for i in range(100):
            r=self.sample(g,i/10,i/10)
            self.assertFalse(r['clock_mapping_valid']); self.assertTrue(r['record_full']); self.assertFalse(r['delete_allowed'])

if __name__=='__main__': unittest.main()
