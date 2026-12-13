"""Experimental geometry gate, not a baby identity or visual cry classifier."""
import math
import re
from .cry_fusion import VisualEvidence


def face_observation(observation_id, end_s, faces, coefficients, model_sha256):
    if not observation_id or not math.isfinite(end_s) or end_s < 0:
        raise ValueError('Finite timestamp and observation ID required')
    if not re.fullmatch('[0-9a-f]{64}',model_sha256):
        raise ValueError('Pinned model SHA256 required')
    reason='geometry_available_unverified'
    if not faces:reason='no_face'
    elif len(faces)!=1 or len(coefficients)!=1:reason='ambiguous_or_mismatched_faces'
    else:
        points=faces[0];scores=coefficients[0]
        if (len(points)!=478 or any(len(p)!=3 for p in points) or len(scores)!=52):
            reason='invalid_dimensions'
        elif (not all(math.isfinite(x) for p in points for x in p)
              or not all(math.isfinite(x) and 0<=x<=1 for x in scores.values())):
            reason='nonfinite_or_invalid_values'
        elif not all(0<=p[0]<=1 and 0<=p[1]<=1 for p in points):
            reason='out_of_frame'
        elif ((max(p[0] for p in points)-min(p[0] for p in points)) *
              (max(p[1] for p in points)-min(p[1] for p in points)) <= 1e-6):
            reason='degenerate_geometry'
        elif not all(k in scores for k in ('jawOpen','eyeBlinkLeft','eyeBlinkRight')):
            reason='missing_required_coefficients'
    usable=reason=='geometry_available_unverified'
    features={k:coefficients[0][k] for k in ('jawOpen','eyeBlinkLeft','eyeBlinkRight')} if usable else {}
    # Never equate usable expression features with valid crying evidence.
    evidence=VisualEvidence(observation_id,end_s,pattern_supported=False,valid=usable,
                            subject_verified=False,support_duration_s=0,
                            profile_version='face-geometry-gate-v0.1')
    return {'status':reason,'geometry_usable':usable,'features':features,
            'model_sha256':model_sha256,'visual_cry_validated':False},evidence
