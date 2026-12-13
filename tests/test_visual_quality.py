import math
import unittest
from experiments.visual_quality import face_observation
from experiments.cry_fusion import AudioEvidence,CryFusion


def fixture():
    points=[[.2+(i%20)/40,.2+(i//20)/50,0.] for i in range(478)]
    coefs={f'c{i}':.9 for i in range(49)}
    coefs.update(jawOpen=.9,eyeBlinkLeft=.9,eyeBlinkRight=.9)
    return [points],[coefs]


class VisualQualityTests(unittest.TestCase):
    def observe(self,faces,coefs):return face_observation('fixture',1.,faces,coefs,'a'*64)

    def test_finite_mouth_eye_features_never_confirm_baby_or_cry(self):
        r,e=self.observe(*fixture());self.assertTrue(r['geometry_usable'])
        self.assertFalse(e.pattern_supported);self.assertFalse(e.subject_verified)
        f=CryFusion()
        for i,t in enumerate((.975,1.455)):
            _,v=face_observation(str(i),t,*fixture(),'a'*64)
            result=f.observe(AudioEvidence(str(i),t,.25),v)
        self.assertEqual(result['decision'],'no_candidate')

    def test_missing_degenerate_and_nonfinite_geometry_stay_unknown(self):
        for kind in ('missing','zero','nan','out_of_frame'):
            faces,coefs=fixture()
            if kind=='missing':faces=[];coefs=[]
            if kind=='zero':faces=[[[0.,0.,0.]]*478]
            if kind=='nan':faces[0][0][0]=math.nan
            if kind=='out_of_frame':faces[0][0][0]=1.5
            with self.subTest(kind=kind):
                r,e=self.observe(faces,coefs);self.assertFalse(r['geometry_usable'])
                self.assertEqual(r['features'],{});self.assertFalse(e.valid)

    def test_invalid_coefficients_and_multiple_faces_are_rejected(self):
        faces,coefs=fixture();coefs[0]['jawOpen']=math.inf
        self.assertFalse(self.observe(faces,coefs)[0]['geometry_usable'])
        faces,coefs=fixture()
        self.assertFalse(self.observe(faces*2,coefs*2)[0]['geometry_usable'])

    def test_strong_audio_independent_of_missing_visual_geometry(self):
        f=CryFusion()
        for i,t in enumerate((.975,1.455)):
            r,v=face_observation(str(i),t,[],[],'a'*64)
            result=f.observe(AudioEvidence(str(i),t,.7),v)
        self.assertEqual(result['decision'],'audio_cry_candidate')
        self.assertFalse(result['visual_usable'])


if __name__=='__main__':unittest.main()
