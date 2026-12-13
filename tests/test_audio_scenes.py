"""Unit tests for YAMNet multi-scene audio taxonomy & 4-scheme cry verification."""
from http.server import ThreadingHTTPServer
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request

from babycare.analytics import StructuredEventLogger
from babycare.audio.scenes import (
    AudioSceneAnalyzer,
    CRY_SCHEMES,
    SOUND_SCENES,
    SoundSceneTracker,
    label_to_zh,
    public_taxonomy,
    resolve_scheme,
)
from babycare.gate import intervals
from babycare.portal_v2 import PortalApp, make_handler, today_str


SAMPLE_LABELS = [
    'Speech',                      # 0
    'Child speech, kid speaking',  # 1
    'Conversation',                # 2
    'Narration, monologue',        # 3
    'Babbling',                    # 4
    'Screaming',                   # 5
    'Laughter',                    # 6
    'Baby laughter',               # 7
    'Crying, sobbing',             # 8
    'Baby cry, infant cry',        # 9
    'Whimper',                     # 10
    'Wail, moan',                  # 11
    'Sigh',                        # 12
    'Cough',                       # 13
    'Burping, eructation',         # 14
    'Door',                        # 15
    'Water tap, faucet',           # 16
    'Smoke detector, smoke alarm', # 17
]


class AudioScenesTests(unittest.TestCase):
    def test_four_cry_schemes_differentiate_distress_signals(self):
        an = AudioSceneAnalyzer(SAMPLE_LABELS)

        # Case 1: Soft Wail/moan + Screaming without explicit Baby cry
        scores = [0.0] * len(SAMPLE_LABELS)
        scores[SAMPLE_LABELS.index('Wail, moan')] = 0.40
        scores[SAMPLE_LABELS.index('Screaming')] = 0.50
        ev = an.evaluate(scores)
        ss = ev['scheme_scores']
        self.assertEqual(ss['strict_baby'], 0.0)
        self.assertEqual(ss['max_baby_crying'], 0.0)
        # weighted_distress: max(0.85*0.40=0.34, 0.70*0.50=0.35) = 0.35
        self.assertAlmostEqual(ss['weighted_distress'], 0.35, places=3)
        # full_distress: max(0.40, 0.50) = 0.50
        self.assertAlmostEqual(ss['full_distress'], 0.50, places=3)

        # Case 2: Baby laughter + Babbling + Speech + Sigh -> mapped to baby_happy & adult_speech
        scores2 = [0.0] * len(SAMPLE_LABELS)
        scores2[SAMPLE_LABELS.index('Baby laughter')] = 0.62
        scores2[SAMPLE_LABELS.index('Babbling')] = 0.31
        scores2[SAMPLE_LABELS.index('Speech')] = 0.45
        scores2[SAMPLE_LABELS.index('Sigh')] = 0.22
        scores2[SAMPLE_LABELS.index('Door')] = 0.35
        scores2[SAMPLE_LABELS.index('Burping, eructation')] = 0.28
        ev2 = an.evaluate(scores2)
        self.assertEqual(ev2['scenes']['baby_happy']['top_zh'], '婴儿笑声')
        self.assertAlmostEqual(ev2['scenes']['baby_happy']['score'], 0.62, places=3)
        self.assertEqual(ev2['scenes']['adult_speech']['top_zh'], '人声')
        self.assertEqual(ev2['scenes']['home_activity']['top_zh'], '开关门')
        self.assertEqual(ev2['scenes']['health_respiratory']['top_zh'], '打嗝/拍嗝')
        self.assertEqual(ev2['top_labels'][0]['zh'], '婴儿笑声')

    def test_sound_scene_tracker_debounces_and_enforces_cooldown(self):
        an = AudioSceneAnalyzer(SAMPLE_LABELS)
        tracker = SoundSceneTracker()

        scores = [0.0] * len(SAMPLE_LABELS)
        scores[SAMPLE_LABELS.index('Baby laughter')] = 0.55
        ev = an.evaluate(scores)

        # Single hit (1/3) must NOT fire (needs k=2)
        self.assertEqual(tracker.update(ev['scenes'], 1000.0, ev['scheme_scores'], ev['top_labels']), [])
        # Second hit (2/3) fires!
        fired = tracker.update(ev['scenes'], 1000.5, ev['scheme_scores'], ev['top_labels'])
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]['scene'], 'baby_happy')
        self.assertEqual(fired[0]['top_zh'], '婴儿笑声')
        self.assertEqual(tracker.counts['baby_happy'], 1)

        # Immediate repeat inside 45s cooldown must NOT fire
        self.assertEqual(tracker.update(ev['scenes'], 1005.0), [])
        self.assertEqual(tracker.update(ev['scenes'], 1005.5), [])

        # After cooldown (>45s), two hits fire again
        self.assertEqual(tracker.update(ev['scenes'], 1060.0), [])
        fired2 = tracker.update(ev['scenes'], 1060.5)
        self.assertEqual(len(fired2), 1)
        self.assertEqual(tracker.counts['baby_happy'], 2)

    def test_scheme_alias_and_taxonomy_metadata(self):
        self.assertEqual(resolve_scheme('baby'), 'strict_baby')
        self.assertEqual(resolve_scheme('weighted_distress'), 'weighted_distress')
        self.assertEqual(label_to_zh('Babbling'), '咿呀学语')
        self.assertEqual(label_to_zh('Sigh'), '叹气')
        tax = public_taxonomy()
        self.assertEqual(set(tax['schemes'].keys()), set(CRY_SCHEMES.keys()))
        self.assertEqual(set(tax['scenes'].keys()), set(SOUND_SCENES.keys()))

    def test_portal_audio_scenes_api_and_timeline_sound_events(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir = os.path.join(d, 'run')
            os.makedirs(run_dir, exist_ok=True)
            with open(os.path.join(run_dir, 'cry-status.json'), 'w', encoding='utf-8') as f:
                json.dump({
                    'ts': time.time(),
                    'active_scheme': 'max_baby_crying',
                    'noise_floor_db': -60.5,
                    'invoke_ms_p50': 32.0,
                    'windows': 42,
                    'skipped_quiet': 100,
                    'scheme_scores': {'strict_baby': 0.01, 'max_baby_crying': 0.04, 'weighted_distress': 0.05, 'full_distress': 0.06},
                    'scheme_fires': {'strict_baby': 0, 'max_baby_crying': 1, 'weighted_distress': 1, 'full_distress': 2},
                    'top_labels': [{'index': 14, 'label': 'Baby laughter', 'zh': '婴儿笑声', 'score': 0.72}],
                    'scenes': {'baby_happy': {'zh': '笑声与咿呀学语', 'icon': '😄', 'score': 0.72, 'top_label': 'Baby laughter', 'top_zh': '婴儿笑声'}},
                }, f)

            app = PortalApp(os.path.join(d, 'data'), run_dir=run_dir, etc_dir=os.path.join(d, 'etc'), go2rtc_url='')
            db = intervals.connect(str(app.db_path))
            evlog = StructuredEventLogger(db, log_dir=str(app.logs_dir))
            now = time.time()
            evlog.emit('sound', 'baby_happy', now, source='auto_audio', subject='婴儿笑声',
                       payload={'scene': 'baby_happy', 'zh': '笑声与咿呀学语', 'icon': '😄',
                                'top_label': 'Baby laughter', 'top_zh': '婴儿笑声', 'score': 0.72})
            db.close()

            srv = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(app))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                day = today_str(now)
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/audio/scenes?day={day}', timeout=5) as r:
                    j = json.loads(r.read())
                self.assertEqual(j['live']['active_scheme'], 'max_baby_crying')
                self.assertEqual(j['live']['top_labels'][0]['zh'], '婴儿笑声')
                self.assertEqual(j['daily']['baby_happy']['count'], 1)
                self.assertEqual(j['daily']['baby_happy']['last_zh'], '婴儿笑声')

                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/timeline?day={day}', timeout=5) as r:
                    tl = json.loads(r.read())
                sound_items = [x for x in tl['items'] if x.get('type') == 'sound']
                self.assertEqual(len(sound_items), 1)
                self.assertEqual(sound_items[0]['top_zh'], '婴儿笑声')
            finally:
                app.live_hub.close()
                srv.shutdown()
                srv.server_close()


if __name__ == '__main__':
    unittest.main()
