import unittest
from experiments.parallel_candidates import route_candidates as route
class ParallelCandidatesTests(unittest.TestCase):
 def test_silent_motion(self):
  self.assertEqual(route(visual_motion=True)['candidates'],['visual_motion'])
 def test_missing_audio_does_not_block_visual(self):
  r=route(audio_valid=False,visual_motion=True,visual_presence_transition='returned');self.assertEqual(r['candidates'],['visual_motion','visual_returned']);self.assertIn('audio_unavailable',r['unknown'])
 def test_missing_visual_does_not_block_audio(self):
  self.assertEqual(route(audio_cry=True,visual_valid=False,camera_stable=False)['candidates'],['audio_cry'])
 def test_simultaneous(self):
  self.assertEqual(route(audio_cry=True,visual_motion=True)['candidates'],['audio_cry','visual_motion'])
 def test_camera_motion_not_absence(self):
  r=route(visual_presence_transition='absent',camera_stable=False);self.assertEqual(r['candidates'],[]);self.assertIn('camera_unstable',r['unknown'])
 def test_quiet_not_absent(self):self.assertEqual(route()['candidates'],[])
 def test_all_verification_outputs_preserve_recording(self):
  import itertools
  for flags in itertools.product([True,False],repeat=5):
   for tr in [None,'present','absent','returned']:
    r=route(**dict(zip(['audio_cry','visual_motion','audio_valid','visual_valid','camera_stable'],flags)),visual_presence_transition=tr)
    self.assertIs(r['record_full'],True);self.assertIs(r['delete_allowed'],False)
 def test_flags_strict(self):
  for name in ['audio_cry','visual_motion','audio_valid','visual_valid','camera_stable']:
   for bad in [0,1,None,'false',[],{}]:
    with self.assertRaises(TypeError):route(**{name:bad})
 def test_bad_transition(self):
  for bad in ['',False,0,[],{},'normal','cry']:
   with self.assertRaises((TypeError,ValueError)):route(visual_presence_transition=bad)
if __name__=='__main__':unittest.main()
