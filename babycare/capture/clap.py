"""Clap calibration of the video pipeline latency (A/V offset).

Record a clip while someone claps a few times (>= 2 s apart) in view of the
camera, then run ``python3 -m babycare.capture.clap clip.mp4``. Audio onsets
come from the PCM envelope; each is paired with the *hand-contact* moment in
video (motion in a chest-height ROI rises then stops), not the loudest frame.
Onsets without a matching stop are dropped, so office speech and typing do
not pollute the estimate. Reported offset > 0 means the picture lags the
sound: write it to ``/etc/babycare/capture.json`` as ``video_latency_s``.
"""
import json
import subprocess

import numpy as np

RATE = 16000
# Chest-height ROI on the downscaled 160x90 frame (hands of a standing subject
# facing a low-mounted camera). Fractions of (h, w).
ROI = (0.40, 1.00, 0.20, 0.80)   # y0,y1,x0,x1


def audio_onsets(path, min_gap_s=1.5, k=8.0, min_peak=3277):
    pcm = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:a:0', '-ac', '1', '-ar', str(RATE),
                          '-f', 's16le', 'pipe:1'], stdout=subprocess.PIPE, check=True).stdout
    x = np.abs(np.frombuffer(pcm, np.int16).astype(np.float32))
    hop = RATE // 200                              # 5 ms envelope
    env = x[:len(x) // hop * hop].reshape(-1, hop).max(axis=1)
    floor = np.median(env) + 1.0
    out, last = [], -1e9
    for i, v in enumerate(env):
        t = i * hop / RATE
        if v > max(k * floor, min_peak) and t - last >= min_gap_s:
            out.append(t)
            last = t
    return out


def video_motion(path, w=160, h=90, roi=ROI):
    """Return (times, hand_roi_energy, global_energy)."""
    probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                       'frame=best_effort_timestamp_time', '-of', 'json', path],
                                      stdout=subprocess.PIPE, check=True).stdout)
    times = [float(f['best_effort_timestamp_time']) for f in probe['frames']]
    raw = subprocess.run(['ffmpeg', '-v', 'fatal', '-i', path, '-map', '0:v:0', '-vsync', 'passthrough',
                          '-vf', 'scale=%d:%d' % (w, h), '-pix_fmt', 'gray', '-f', 'rawvideo', 'pipe:1'],
                         stdout=subprocess.PIPE, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.int16)
    n = min(len(frames), len(times))
    y0, y1 = int(roi[0] * h), int(roi[1] * h)
    x0, x1 = int(roi[2] * w), int(roi[3] * w)
    hand = frames[:n, y0:y1, x0:x1]
    energy = np.zeros(n)
    energy[1:] = np.abs(np.diff(hand, axis=0)).mean(axis=(1, 2))
    global_e = np.zeros(n)
    global_e[1:] = np.abs(np.diff(frames[:n], axis=0)).mean(axis=(1, 2))
    return np.array(times[:n]), energy, global_e


def contact_index(energy, i0, period_s, before=6, after=6,
                  peak_k=4.0, still_k=1.5, min_peak=4.0):
    """Index of the hand-contact frame near frame ``i0``.

    A clap looks like: rising motion (hands closing) -> peak -> abrupt stop.
    Contact is the last frame above ``still`` after the *first* peak in a
    short window around the audio onset (~+-0.4 s at 15 fps). A large
    ``window_s`` on ``measure`` must not widen this search, or a later
    hands-apart peak gets picked instead of contact (seen on session 2).
    Returns None when no such stop exists (speech, typing, phone handling).
    """
    n = len(energy)
    lo, hi = max(0, i0 - before), min(n, i0 + after + 1)
    if hi - lo < 4:
        return None
    seg = energy[lo:hi]
    # Local floor from the quieter half of the window (ignore the clap itself).
    floor = float(np.median(np.sort(seg)[: max(2, len(seg) // 2)])) + 0.5
    peak_need = max(peak_k * floor, min_peak)
    still = max(still_k * floor, 1.0)
    # First peak at or after (i0 - 2): closing hands near the sound. Using
    # argmax over a long window would jump to a later "hands open" peak.
    search = energy[max(lo, i0 - 2):hi]
    if not len(search) or search.max() < peak_need:
        return None
    peak = max(lo, i0 - 2) + int(np.argmax(search))
    # Walk forward from the peak until motion drops below still; contact is
    # the last frame still above still. Cap the walk so a second motion
    # burst (hands opening) cannot extend contact.
    contact = peak
    j = peak
    stop_hi = min(hi, peak + 5)
    while j + 1 < stop_hi and energy[j] >= still:
        contact = j
        j += 1
    if j < n and energy[j] < still:
        return contact
    if peak + 1 < n and energy[peak + 1] < energy[peak] * 0.6:
        return peak
    return None


def measure(path, window_s=1.0):
    onsets = audio_onsets(path)
    times, energy, _ = video_motion(path)
    period = float(np.median(np.diff(times))) if len(times) > 1 else 1 / 15
    # Contact search stays short (~0.4 s); window_s only gates accepted offset.
    before = max(4, int(round(0.4 / period)))
    after = max(4, int(round(0.45 / period)))
    pairs, dropped = [], []
    for t in onsets:
        i0 = int(np.argmin(np.abs(times - t)))
        if abs(times[i0] - t) > window_s:
            dropped.append({'audio_s': round(t, 3), 'reason': 'no_frame_in_window'})
            continue
        i = contact_index(energy, i0, period, before=before, after=after)
        if i is None:
            dropped.append({'audio_s': round(t, 3), 'reason': 'no_hand_stop'})
            continue
        off = float(times[i] - t)
        if abs(off) > window_s:
            dropped.append({'audio_s': round(t, 3), 'reason': 'contact_outside_window',
                            'video_s': round(float(times[i]), 3)})
            continue
        pairs.append({'audio_s': round(t, 3), 'video_s': round(float(times[i]), 3),
                      'offset_s': round(off, 3)})
    offs = [p['offset_s'] for p in pairs]
    out = {'claps': len(pairs), 'pairs': pairs, 'dropped': dropped,
           'offset_median_s': float(np.median(offs)) if offs else None,
           'offset_spread_s': float(np.max(offs) - np.min(offs)) if offs else None,
           'frame_period_s': period}
    out.update(credibility(offs, period))
    return out


def credibility(offs, frame_period_s, min_claps=3, min_inlier_frac=0.6):
    """Is the offset estimate trustworthy?  Every clap must land on the same
    lag within about one video frame; continuous clapping, speech or typing
    produce many audio onsets that pair with unrelated motion and scatter the
    offsets over the whole search window (seen on 2026-10-22: 54 "claps",
    spread 2 s).  Inliers are offsets within 1.5 frames of the median."""
    if not offs:
        return {'offset_mad_s': None, 'inlier_frac': 0.0, 'credible': False}
    o = np.asarray(offs, float)
    med = np.median(o)
    mad = float(np.median(np.abs(o - med)))
    inl = float(np.mean(np.abs(o - med) <= 1.5 * frame_period_s))
    ok = len(o) >= min_claps and inl >= min_inlier_frac and mad <= frame_period_s
    return {'offset_mad_s': round(mad, 4), 'inlier_frac': round(inl, 3), 'credible': bool(ok)}


def residual(path, latency_s, window_s=1.0):
    """Re-measure after shifting video times by -latency_s (as the spooler does)."""
    r = measure(path, window_s=window_s)
    for p in r['pairs']:
        p['video_s'] = round(p['video_s'] - latency_s, 3)
        p['offset_s'] = round(p['offset_s'] - latency_s, 3)
    offs = [p['offset_s'] for p in r['pairs']]
    r['offset_median_s'] = float(np.median(offs)) if offs else None
    r['offset_spread_s'] = float(np.max(offs) - np.min(offs)) if offs else None
    r.update(credibility(offs, r['frame_period_s'] or 1 / 15))
    r['applied_latency_s'] = latency_s
    return r


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('clip')
    ap.add_argument('--window', type=float, default=1.0,
                    help='search +-s around each audio onset')
    ap.add_argument('--residual', type=float, default=None,
                    help='re-measure after subtracting this video_latency_s')
    args = ap.parse_args()
    if args.residual is None:
        print(json.dumps(measure(args.clip, window_s=args.window), indent=1))
    else:
        print(json.dumps(residual(args.clip, args.residual, window_s=args.window), indent=1))
