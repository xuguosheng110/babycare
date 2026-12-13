import copy, math, unittest
from experiments.pts_audit import audit_pts
class PtsAuditTests(unittest.TestCase):
    def samples(self,pts,arrival):
        return [dict(source_pts_s=p,observed_monotonic_s=a) for p,a in zip(pts,arrival)]
    def test_empty_single_unknown(self):
        for s in ([],self.samples([-100],[5])):
            r=audit_pts(s);self.assertFalse(r['ordered']);self.assertIsNone(r['source_span_s']);self.assertIsNone(r['relative_delivery_lag_max_s'])
    def test_independent_epochs(self):
        r=audit_pts(self.samples([1000,1000.25,1000.5],[2,2.25,2.5]))
        self.assertEqual(r['source_span_s'],.5);self.assertEqual(r['observation_span_s'],.5);self.assertEqual(r['relative_delivery_lag_min_s'],0);self.assertEqual(r['source_gap_count'],0)
        self.assertFalse(r['clock_mapping_valid']);self.assertIsNone(r['absolute_capture_age_s']);self.assertFalse(r['production_enabled'])
    def test_pipe_burst_is_negative_relative_lag(self):
        r=audit_pts(self.samples([1,2,3],[10,10,10]));self.assertEqual(r['relative_delivery_lag_min_s'],-2);self.assertEqual(r['observation_gap_max_s'],0);self.assertFalse(r['clock_mapping_valid'])
    def test_arrival_stall_is_positive_relative_lag(self):
        r=audit_pts(self.samples([1,1.25,1.5],[10,10.25,12]));self.assertEqual(r['relative_delivery_lag_max_s'],1.5);self.assertEqual(r['observation_gap_max_s'],1.75)
    def test_gap_boundary(self):
        r=audit_pts(self.samples([0,.5,1.5],[0,.5,1.5]));self.assertEqual(r['source_gap_count'],1);self.assertEqual(r['source_gap_min_s'],.5)
    def test_bad_chronology(self):
        for s in (self.samples([1,1],[1,2]),self.samples([2,1],[1,2]),self.samples([1,2],[2,1])):
            with self.assertRaises(ValueError):audit_pts(s)
    def test_large_integer_not_rounded(self):
        n=2**53;r=audit_pts(self.samples([n,n+1,n+2],[1,2,3]));self.assertEqual(r['source_span_s'],2)
        with self.assertRaises(ValueError):audit_pts(self.samples([n+1,n+1],[1,2]))
    def test_invalid_fields(self):
        for key in ('source_pts_s','observed_monotonic_s'):
            for value in (True,False,None,'1',math.nan,math.inf,10**400):
                s=self.samples([1],[1]);s[0][key]=value
                with self.assertRaises(ValueError):audit_pts(s)
        with self.assertRaises(ValueError):audit_pts(self.samples([1],[-1]))
    def test_invalid_shapes(self):
        for s in (None,{},(),[None],[{}],[dict(source_pts_s=1)]):
            with self.assertRaises(ValueError):audit_pts(s)
    def test_invalid_budget(self):
        for b in (0,-1,True,None,'1',math.inf,math.nan,10**400):
            with self.assertRaises(ValueError):audit_pts([],b)
    def test_derived_overflow(self):
        with self.assertRaises(ValueError):audit_pts(self.samples([-1e308,1e308],[0,1]))
        with self.assertRaises(ValueError):audit_pts(self.samples([-int(1e308),int(1e308)],[0,1]))
    def test_bounded_input_and_no_mutation(self):
        s=self.samples(range(10000),range(10000));before=copy.deepcopy(s);r=audit_pts(s);self.assertEqual(s,before);self.assertEqual(r['sample_count'],10000)
        with self.assertRaises(ValueError):audit_pts(s+[dict(source_pts_s=10000,observed_monotonic_s=10000)])
if __name__=='__main__':unittest.main()
