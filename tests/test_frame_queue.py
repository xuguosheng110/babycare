"""Synthetic queue/clock acceptance. No model or baby-quality validation."""
import math
import threading
import time
import unittest
from dataclasses import replace
from babycare.frame_queue import LatestFrameQueue as Q, QueuedFrame as F
class Clock:
    def __init__(self,t=10):self.t=t
    def __call__(self):return self.t
class FrameQueueTests(unittest.TestCase):
    def test_latest_replaces_fifo_and_opaque_payload_preserved(self):
        c=Clock();q=Q(clock=c);payload=object()
        self.assertTrue(q.offer(F("a",1000,10),clock_mapping_valid=True))
        c.t=10.2;f=F("b",1000.2,10.2,payload);self.assertTrue(q.offer(f,clock_mapping_valid=True))
        self.assertIs(q.take(),f);self.assertIsNone(q.take());self.assertEqual(q.stats(),dict(accepted=2,replaced=1,expired=0,rejected=0,delivered=1,pending=0))
    def test_exact_age_and_next_float_expiry(self):
        c=Clock();q=Q(clock=c);q.offer(F("a",100,10),clock_mapping_valid=True)
        c.t=10.5;self.assertEqual(q.take().frame_id,"a")
        q.offer(F("b",101,10.5),clock_mapping_valid=True);c.t=math.nextafter(11,math.inf)
        self.assertIsNone(q.take());self.assertEqual(q.stats()['expired'],1)
    def test_rejected_old_incoming_preserves_good_pending(self):
        c=Clock(10.6);q=Q(clock=c);q.offer(F("good",100,10.5),clock_mapping_valid=True)
        self.assertFalse(q.offer(F("old",101,10),clock_mapping_valid=True))
        self.assertEqual(q.take().frame_id,"good")
    def test_already_expired_input_is_not_queued(self):
        q=Q(clock=Clock(10.6));self.assertFalse(q.offer(F("expired",1000,10),clock_mapping_valid=True))
        self.assertEqual(q.stats()["expired"],1);self.assertEqual(q.stats()["accepted"],0);self.assertIsNone(q.take())
    def test_untrusted_clock_never_admitted(self):
        for v in (False,None,1,"true"):
            q=Q(clock=Clock());self.assertFalse(q.offer(F("a",1,10),clock_mapping_valid=v));self.assertIsNone(q.take());self.assertEqual(q.stats()['rejected'],1)
    def test_replay_rejected_after_consumption(self):
        c=Clock();q=Q(clock=c);q.offer(F("a",1000,10),clock_mapping_valid=True);q.take();c.t=10.1
        self.assertFalse(q.offer(F("repeat",1000,10.1),clock_mapping_valid=True));self.assertFalse(q.offer(F("old",999,10.1),clock_mapping_valid=True))
        self.assertTrue(q.offer(F("next",1001,10.1),clock_mapping_valid=True))
    def test_large_integer_source_watermark_preserves_exact_order(self):
        q=Q(clock=Clock());n=2**53+1
        self.assertTrue(q.offer(F("first",n,10),clock_mapping_valid=True));q.take()
        self.assertFalse(q.offer(F("replay",n,10),clock_mapping_valid=True))
        self.assertTrue(q.offer(F("next",n+1,10),clock_mapping_valid=True))
    def test_future_capture_and_rewound_capture_rejected(self):
        c=Clock();q=Q(clock=c);self.assertFalse(q.offer(F("future",0,11),clock_mapping_valid=True))
        q.offer(F("a",100,10),clock_mapping_valid=True);c.t=10.2
        self.assertFalse(q.offer(F("rewind",101,9.9),clock_mapping_valid=True));self.assertEqual(q.take().frame_id,"a")
    def test_invalid_frame_fields(self):
        valid=F("a",100,10)
        bad=[None,{},replace(valid,frame_id=""),replace(valid,frame_id=3)]
        for value in (True,False,None,"1",math.nan,math.inf,-1,10**400):
            bad.extend([replace(valid,source_pts_s=value),replace(valid,captured_monotonic_s=value)])
        for f in bad:
            with self.subTest(kind=type(f).__name__):
                q=Q(clock=Clock());self.assertFalse(q.offer(f,clock_mapping_valid=True));self.assertIsNone(q.take())
    def test_invalid_clock_is_transactional(self):
        for bad in (True,None,"10",math.inf,math.nan,-1,10**400,9):
            for action in ("offer","take"):
                c=Clock();q=Q(clock=c);f=F("a",1000,10);q.offer(f,clock_mapping_valid=True);before=q.stats();c.t=bad
                with self.assertRaises(ValueError):
                    if action=="offer":q.offer(F("b",1001,10),clock_mapping_valid=True)
                    else:q.take()
                self.assertEqual(q.stats(),before);c.t=10;self.assertIs(q.take(),f)
    def test_rejected_offer_commits_valid_local_clock(self):
        c=Clock();q=Q(clock=c);q.offer(None);c.t=9
        with self.assertRaises(ValueError):q.take()
    def test_bad_config(self):
        for bad in (0,-1,True,None,"1",math.inf,math.nan,10**400):
            with self.assertRaises(ValueError):Q(max_age_s=bad)
        with self.assertRaises(ValueError):Q(clock=3)
    def test_stats_is_snapshot_and_does_not_read_clock(self):
        def forbidden():raise RuntimeError("must not be called")
        q=Q(clock=forbidden);a=q.stats();a['accepted']=999;self.assertEqual(q.stats()['accepted'],0)
    def test_clock_domains_not_subtracted(self):
        q=Q(clock=Clock());self.assertTrue(q.offer(F("a",1791513600,10),clock_mapping_valid=True));self.assertEqual(q.take().source_pts_s,1791513600)
    def test_replaced_frames_do_not_bridge_presence_evidence_gap(self):
        from experiments.presence_gate import PresenceEvidence
        from experiments.presence_freshness import FreshPresenceGate
        for label,duration in (("present",2),("absent",10)):
            c=Clock(100);q=Q(clock=c);g=FreshPresenceGate()
            for i in range(duration*5+1):
                c.t=100+i/5;source=1000+i/5
                self.assertTrue(q.offer(F(str(i),source,c.t),clock_mapping_valid=True))
                f=q.take();result=g.update(PresenceEvidence(f.source_pts_s,label,True,True,True,True,True),c.t)
            self.assertEqual(result.state,label)
            for j in range(1,7):
                c.t=100+duration+j/5
                q.offer(F("burst"+str(j),1000+duration+j/5,c.t),clock_mapping_valid=True)
            f=q.take();result=g.update(PresenceEvidence(f.source_pts_s,label,True,True,True,True,True),c.t)
            self.assertEqual(result.state,"unknown");self.assertEqual(result.reason,"pending_"+label)
            self.assertEqual(result.recording_action,"keep");self.assertFalse(result.production_enabled)
            self.assertEqual(q.stats()["replaced"],5)
    def test_threaded_producer_consumer_accounting(self):
        q=Q(max_age_s=10);done=threading.Event();errors=[];seen=[]
        def produce():
            try:
                for i in range(500):
                    if not q.offer(F(str(i),i,time.monotonic(),object()),clock_mapping_valid=True):raise AssertionError("unexpected rejection")
            except BaseException as e:errors.append(e)
            finally:done.set()
        def consume():
            try:
                while not done.is_set() or q.stats()['pending']:
                    f=q.take()
                    if f:seen.append(f.source_pts_s)
                    time.sleep(.0001)
            except BaseException as e:errors.append(e)
        a=threading.Thread(target=produce);b=threading.Thread(target=consume);b.start();a.start();a.join(5);b.join(5)
        self.assertFalse(a.is_alive());self.assertFalse(b.is_alive());self.assertEqual(errors,[])
        s=q.stats();self.assertEqual(s['accepted'],500);self.assertEqual(s['accepted'],s['replaced']+s['delivered']);self.assertEqual(s['pending'],0)
        self.assertTrue(all(b>a for a,b in zip(seen,seen[1:])))
if __name__=="__main__":unittest.main()
