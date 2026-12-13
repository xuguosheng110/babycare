"""Independent synthetic freshness acceptance, not infant or 24h validation."""
import math
import unittest
from dataclasses import replace
from experiments.presence_gate import PresenceEvidence as E
from experiments.presence_freshness import FreshPresenceGate as F, WRAPPER_VERSION

def ev(t,label="present",**kw):
    return E(t,label,**(dict(frame_healthy=True,camera_stable=True,roi_valid=True,subject_verified=True,absence_verified=True)|kw))
def fill(g,label="present",fps=5,start=1000,arrival=100):
    duration=2 if label=="present" else 10
    for i in range(duration*fps+1):r=g.update(ev(start+i/fps,label),arrival+i/fps)
    return r,start+duration,arrival+duration

class FreshnessTests(unittest.TestCase):
    def safe(self,r):
        self.assertFalse(r.production_enabled);self.assertEqual(r.recording_action,"keep")
    def test_initial_and_explicit_reset(self):
        g=F();r=g.poll(10);self.assertEqual((r.state,r.reason),("unknown","awaiting_input"))
        fill(g);g.reset();r=g.poll(0);self.assertEqual(r.reason,"awaiting_input")
        self.assertEqual(g.update(ev(0),0).reason,"pending_present")
        self.assertEqual(WRAPPER_VERSION,"presence-freshness-experimental-v0.1")
    def test_source_and_arrival_clock_domains_separate(self):
        for fps in (3,5):
            for label in ("present","absent"):
                g=F();r,src,now=fill(g,label,fps,start=1234567,arrival=3)
                self.assertEqual(r.state,label);self.safe(r)
                self.assertEqual(g.poll(now),r)
    def test_stale_boundary_and_no_arrival_polling(self):
        g=F();r,src,now=fill(g,"absent")
        for delta in (.1,.2,.3,.4,.5):self.assertEqual(g.poll(now+delta).state,"absent")
        r=g.poll(now+.50001);self.assertEqual((r.state,r.reason,r.evidence_since_s,r.confirmed_at_s),("unknown","input_stale",None,None));self.safe(r)
        self.assertEqual(g.poll(now+5).reason,"input_stale")
    def test_first_representable_time_past_boundary_is_stale(self):
        g=F();r,src,now=fill(g)
        self.assertEqual(g.poll(math.nextafter(now+.5,math.inf)).reason,"input_stale")
    def test_poll_cannot_confirm_pending_evidence(self):
        g=F(stale_seconds=20);g.update(ev(1000,"absent"),0)
        r=g.poll(15);self.assertEqual(r.state,"unknown");self.assertIsNone(r.confirmed_at_s)
        self.assertEqual(r.evidence_since_s,1000)
    def test_silent_gap_restarts_even_without_poll(self):
        g=F();r,src,now=fill(g)
        r=g.update(ev(src+.2),now+2);self.assertEqual(r.reason,"pending_present");self.assertEqual(r.evidence_since_s,src+.2)
    def test_poll_stale_restarts_full_duration(self):
        g=F();r,src,now=fill(g,"absent");g.poll(now+1)
        self.assertEqual(g.update(ev(src+.2,"absent"),now+1).reason,"pending_absent")
        for i in range(1,50):r=g.update(ev(src+.2+i/5,"absent"),now+1+i/5)
        self.assertEqual(r.state,"unknown")
        r=g.update(ev(src+10.2,"absent"),now+11);self.assertEqual(r.state,"absent");self.safe(r)
    def test_source_replay_rejected_after_staleness(self):
        g=F();r,src,now=fill(g);g.poll(now+1)
        for old in (src-1,src):
            with self.assertRaises(ValueError):g.update(ev(old),now+2)
        self.assertEqual(g.poll(now+2).state,"unknown")
        self.assertEqual(g.update(ev(src+.2),now+2).reason,"pending_present")
    def test_source_jump_resets_even_with_fresh_arrival(self):
        g=F();r,src,now=fill(g)
        self.assertEqual(g.update(ev(src+1),now+.1).reason,"pending_present")
    def test_local_time_may_equal_but_not_reverse(self):
        g=F();g.update(ev(1),20);g.poll(20)
        self.assertEqual(g.update(ev(1.2),20).state,"unknown")
        with self.assertRaises(ValueError):g.poll(19)
        with self.assertRaises(ValueError):g.update(ev(1.4),19)
        self.assertEqual(g.update(ev(1.4),20).reason,"pending_present")
    def test_invalid_clocks_clear_confirmation(self):
        for bad in (True,False,None,"1",math.nan,math.inf,-1,10**400):
            for method in ("poll","update"):
                with self.subTest(bad=repr(bad),method=method):
                    g=F();r,src,now=fill(g)
                    with self.assertRaises(ValueError):
                        if method=="poll":g.poll(bad)
                        else:g.update(ev(src+.2),bad)
                    self.assertEqual(g.poll(now).state,"unknown")
                    self.assertEqual(g.update(ev(src+.2),now+.2).reason,"pending_present")
    def test_invalid_evidence_clears_and_preserves_watermarks(self):
        for bad in (None,{},E(math.nan),E(True),E(10**400),E(1002.2,"invalid")):
            g=F();r,src,now=fill(g)
            with self.assertRaises(ValueError):g.update(bad,now+.2)
            self.assertEqual(g.poll(now).state,"unknown")
            with self.assertRaises(ValueError):g.update(ev(src),now)
            self.assertEqual(g.update(ev(src+.2),now+.2).reason,"pending_present")
    def test_unknown_camera_or_identity_keeps_recording(self):
        for changes in ({"camera_stable":False},{"roi_valid":None},{"subject_verified":1}):
            g=F();r,src,now=fill(g)
            r=g.update(ev(src+.2,**changes),now+.2);self.assertEqual(r.state,"unknown");self.safe(r)
            self.assertEqual(g.poll(now+.3),r)
    def test_bad_stale_configuration_rejected(self):
        for bad in (0,-1,True,None,".5",math.inf,math.nan,10**400):
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(ValueError):F(stale_seconds=bad)
    def test_repeated_poll_does_not_extend_source_evidence(self):
        g=F(stale_seconds=3);g.update(ev(5),10)
        for i in range(1,20):self.assertEqual(g.poll(10+i/10).state,"unknown")
        r=g.update(ev(5.2),12);self.assertEqual(r.state,"unknown");self.assertEqual(r.evidence_since_s,5)
if __name__=="__main__":unittest.main()
