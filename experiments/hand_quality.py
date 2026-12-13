"""Shape/number guards only; no hand-to-baby association or sucking inference."""
import math


def inspect_hands(hands, world_hands, handedness):
    reasons = []
    if not hands:
        reasons.append('no_hand' if not world_hands and not handedness else 'mismatched_outputs')
    elif not len(hands) == len(world_hands) == len(handedness):
        reasons.append('mismatched_outputs')
    else:
        for points, world, categories in zip(hands, world_hands, handedness):
            if len(points) != 21 or len(world) != 21 or any(len(p) != 3 for p in points+world):
                reasons.append('invalid_dimensions')
            elif not all(math.isfinite(x) for p in points+world for x in p):
                reasons.append('nonfinite_geometry')
            elif not all(0 <= p[0] <= 1 and 0 <= p[1] <= 1 for p in points):
                reasons.append('out_of_frame')
            elif ((max(p[0] for p in points)-min(p[0] for p in points)) *
                  (max(p[1] for p in points)-min(p[1] for p in points)) <= 1e-6):
                reasons.append('degenerate_geometry')
            elif (len(categories) != 1 or categories[0][0] not in ('Left', 'Right')
                  or not math.isfinite(categories[0][1]) or not 0 <= categories[0][1] <= 1):
                reasons.append('invalid_handedness')
            else:
                reasons.append('geometry_available_unverified')
    return {'hand_count': len(hands), 'geometry_reasons': reasons,
            'geometry_usable_count': reasons.count('geometry_available_unverified'),
            'subject_verified': False, 'hand_mouth_contact': 'unknown',
            'finger_sucking': 'unknown'}
