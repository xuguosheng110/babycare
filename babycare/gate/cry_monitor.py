"""Online cry monitor: PCM socket -> YAMNet windows -> CryRule -> events.

Config from ``/etc/babycare/cry.json`` (see ``load_cry_config``). When
``enabled`` is false the monitor is a no-op. Fires only on k-of-n (never
single-window). Emits ``cry_start`` / ``cry_end`` actions for the gate runner.
"""
import json
import logging
import os
import threading
import time

from babycare.audio.cry import YamnetCry, MODEL_SAMPLES
from babycare.audio.cry_rule import CryRule, DEFAULT_THRESHOLD, DEFAULT_K, DEFAULT_N, DEFAULT_REFRACTORY_S
from babycare.audio.pcm_client import PcmSocketClient
from babycare.audio.scenes import CRY_SCHEMES, SoundSceneTracker, resolve_scheme
from babycare.audio.vad_gate import AudioEnergyGate, DEFAULT_ENERGY_GATE

log = logging.getLogger('babycare.cry_monitor')

# High-confidence non-cry sounds that often bleed into Groan/Whimper/Wail YAMNet classes
NON_CRY_DOMINANT_LABELS = frozenset({'Cat', 'Meow', 'Dog', 'Bark', 'Sneeze', 'Breathing', 'Snoring'})

DEFAULT_MODEL = '/opt/babycare/models/yamnet/yamnet_classification.tflite'
DEFAULT_SOCKET = '/run/babycare/audio.sock'
DEFAULT_AUDIO_STATUS = '/run/babycare/audio-status.json'
DEFAULT_CONFIG_PATHS = (
    os.environ.get('BABYCARE_CRY_CONFIG'),
    '/etc/babycare/cry.json',
)


def _detect_live_audio_rate(status_path=None):
    p = status_path or os.environ.get('BABYCARE_AUDIO_STATUS', DEFAULT_AUDIO_STATUS)
    try:
        data = json.loads(open(p).read())
        r = int(data.get('rate') or 0)
        if r > 0 and r % 16000 == 0:
            return r
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return None


def load_cry_config(path=None):
    paths = [path] if path else [p for p in DEFAULT_CONFIG_PATHS if p]
    cfg = {
        'enabled': False,
        'variant': 'baby',
        'threshold': DEFAULT_THRESHOLD,
        'k': DEFAULT_K,
        'n': DEFAULT_N,
        'refractory_s': DEFAULT_REFRACTORY_S,
        'hop_s': 0.5,
        'end_quiet_n': 6,          # 6 * 0.5 s = 3 s quiet -> cry_end
        'record_on_cry': True,
        'model_path': DEFAULT_MODEL,
        'socket': DEFAULT_SOCKET,
        'threads': 1,              # keep CPU light next to YOLO gate
        'rate': 16000,             # IPC/YAMNet native 16 kHz default (override 48000 for ALSA PIXY)
        'energy_gate': dict(DEFAULT_ENERGY_GATE),
        'scenes': {},              # optional per-scene threshold/enable overrides
    }
    for p in paths:
        try:
            data = json.loads(open(p).read())
        except (OSError, json.JSONDecodeError, TypeError):
            continue
        cfg.update({k: data[k] for k in cfg if k in data})
        # If cry.json omitted explicit rate, align with running audio-status.json when present
        if 'rate' not in data:
            live_rate = _detect_live_audio_rate()
            if live_rate:
                cfg['rate'] = live_rate
        # install.sh historically wrote without "enabled"; treat presence as on
        if 'enabled' not in data:
            cfg['enabled'] = True
        return cfg
    return cfg


class CryMonitor:
    def __init__(self, cfg=None, on_action=None):
        self.cfg = cfg or load_cry_config()
        self.on_action = on_action or (lambda a: None)
        self._stop = threading.Event()
        self._thread = None
        self.cry = None
        self.rule = None
        self.client = None
        self.energy_gate = AudioEnergyGate(self.cfg.get('energy_gate'), rate=int(self.cfg.get('rate', 48000)))
        self.active_scheme = resolve_scheme(self.cfg.get('variant'))
        self.scheme_rules = {}
        self.scene_tracker = SoundSceneTracker(self.cfg.get('scenes'))
        self.stats = {
            'windows': 0, 'skipped_quiet': 0, 'fires': 0, 'refused': 0, 'open': False,
            'open_since': None, 'audio_stale': False, 'rate': int(self.cfg.get('rate', 16000)),
            'last_score': None, 'invoke_ms_p50': None, 'noise_floor_db': None, 'error': None,
            'active_scheme': self.active_scheme,
            'scheme_scores': {k: 0.0 for k in CRY_SCHEMES},
            'scheme_fires': {k: 0 for k in CRY_SCHEMES},
            'top_labels': [],
            'scenes': {},
            'scene_counts': dict(self.scene_tracker.counts),
            'recent_scenes': [],
        }
        self._lat = []
        self._open_id = None
        self._open_t = None
        self._quiet = 0
        self._consec_refused = 0
        self._seq = 0

    @property
    def enabled(self):
        return bool(self.cfg.get('enabled'))

    def start(self):
        if not self.enabled or self._thread is not None:
            return
        path = self.cfg['model_path']
        if not os.path.exists(path):
            self.stats['error'] = 'model_missing:%s' % path
            return
        live_rate = _detect_live_audio_rate()
        cfg_rate = int(self.cfg['rate'])
        if live_rate and live_rate != cfg_rate:
            log.warning('cry.json rate=%d mismatches audio-status.json rate=%d; aligning to %d Hz',
                        cfg_rate, live_rate, live_rate)
            cfg_rate = live_rate
            self.cfg['rate'] = cfg_rate
            self.energy_gate.rate = cfg_rate
            self.stats['rate'] = cfg_rate
        self.cry = YamnetCry(path, threads=int(self.cfg['threads']),
                             input_rate=cfg_rate,
                             variant=str(self.cfg.get('variant') or 'baby'))
        self.rule = CryRule(threshold=float(self.cfg['threshold']),
                            k=int(self.cfg['k']), n=int(self.cfg['n']),
                            refractory_s=float(self.cfg['refractory_s']),
                            hop_s=float(self.cfg['hop_s']))
        self.scheme_rules = {
            sk: CryRule(threshold=float(self.cfg['threshold']),
                        k=int(self.cfg['k']), n=int(self.cfg['n']),
                        refractory_s=float(self.cfg['refractory_s']),
                        hop_s=float(self.cfg['hop_s']))
            for sk in CRY_SCHEMES
        }
        self.client = PcmSocketClient(self.cfg['socket'], rate=cfg_rate)
        self.client.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name='cry-monitor', daemon=True)
        self._thread.start()
        self._write_status()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None
        if self.client:
            self.client.stop()
        if self._open_id is not None:
            self._emit_end(time.time())

    def _loop(self):
        hop = float(self.cfg['hop_s'])
        rate = int(self.cfg['rate'])
        end_quiet = int(self.cfg['end_quiet_n'])
        need = self.cry.input_samples
        min_new = max(1, int(round(hop * rate * 0.45)))
        max_age = max(2.5, hop * 4.0)
        next_t = time.monotonic()
        while not self._stop.is_set():
            next_t += hop
            time.sleep(max(0.0, next_t - time.monotonic()))
            pcm = self.client.fresh_window_bytes(need, min_new_samples=min_new, max_age_s=max_age)
            if pcm is None:
                self.stats['refused'] += 1
                self._consec_refused += 1
                # Audio stall/gap: never combine votes across gaps or re-score frozen buffers!
                if self._consec_refused >= 2:
                    self.stats['audio_stale'] = True
                    self.rule.reset()
                    for sr in self.scheme_rules.values():
                        sr.reset()
                    self.scene_tracker.reset_quiet()
                    if self._open_id is not None and self._consec_refused >= end_quiet:
                        self._emit_end(time.time())
                    elif self._consec_refused % 4 == 0:
                        self._write_status()
                continue
            self._consec_refused = 0
            self.stats['audio_stale'] = False
            now_mono = time.monotonic()
            if not self.energy_gate.should_classify(pcm, now_mono, force_awake=(self._open_id is not None)):
                self.stats['skipped_quiet'] += 1
                self.stats['noise_floor_db'] = self.energy_gate.stats.get('noise_floor_db')
                self.rule.update(0.0)
                for sr in self.scheme_rules.values():
                    sr.update(0.0)
                self.scene_tracker.reset_quiet()
                if (self.stats['windows'] + self.stats['skipped_quiet']) % 4 == 0:
                    self._write_status()
                continue
            try:
                r = self.cry.score(pcm)
            except Exception as e:  # keep gate alive
                self.stats['error'] = repr(e)
                continue
            score = float(r['cry_score'])
            s_scores = r.get('scheme_scores') or {}
            # Suppress clear non-cry acoustic dominance (cat meow / sneeze / heavy breathing)
            # when strict baby-cry probability is low, avoiding cooldown theft.
            top_lbl = str(r.get('top_label') or '')
            top_sc = float(r.get('top_score') or 0.0)
            strict_sc = float(s_scores.get('strict_baby', score))
            if top_lbl in NON_CRY_DOMINANT_LABELS and top_sc >= 0.35 and strict_sc < 0.25:
                score = round(score * 0.2, 4)
            now = time.time()
            self.stats['windows'] += 1
            self.stats['last_score'] = round(score, 4)
            self.stats['noise_floor_db'] = self.energy_gate.stats.get('noise_floor_db')
            if s_scores:
                self.stats['scheme_scores'] = dict(s_scores)
                for sk, sr in self.scheme_rules.items():
                    if sr.update(float(s_scores.get(sk, 0.0))):
                        self.stats['scheme_fires'][sk] = self.stats['scheme_fires'].get(sk, 0) + 1
            if r.get('top_labels') is not None:
                self.stats['top_labels'] = list(r['top_labels'])
            if r.get('scenes') is not None:
                self.stats['scenes'] = dict(r['scenes'])
                scene_evs = self.scene_tracker.update(
                    r['scenes'], now, scheme_scores=s_scores, top_labels=r.get('top_labels')
                )
                if scene_evs:
                    self.stats['scene_counts'] = dict(self.scene_tracker.counts)
                    self.stats['recent_scenes'] = list(self.scene_tracker.recent)
                    for sev in scene_evs:
                        self.on_action(('sound_scene', sev))
                    self._write_status()
            self._lat.append(r['total_ms'])
            if len(self._lat) > 200:
                self._lat = self._lat[-200:]
            self.stats['invoke_ms_p50'] = sorted(self._lat)[len(self._lat) // 2]
            if self.stats['windows'] % 4 == 0:
                self._write_status()
            fired = self.rule.update(score)
            if fired:
                self.stats['fires'] += 1
                if self._open_id is None:
                    self._seq += 1
                    eid = 'cry-%d-%03d' % (int(now), self._seq)
                    self._open_id, self._open_t = eid, now
                    self._quiet = 0
                    self.stats['open'] = True
                    self.stats['open_since'] = now
                    self._write_status()
                    self.on_action(('cry_start', eid, now, score))
            if self._open_id is not None:
                if score >= self.cfg['threshold']:
                    self._quiet = 0
                else:
                    self._quiet += 1
                    if self._quiet >= end_quiet:
                        self._emit_end(now)

    def _write_status(self):
        path = os.environ.get('BABYCARE_CRY_STATUS', '/run/babycare/cry-status.json')
        try:
            tmp = path + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(dict(self.stats, ts=time.time()), f)
            os.replace(tmp, path)
        except OSError:
            pass

    def _emit_end(self, t):
        if self._open_id is None:
            return
        eid, t0 = self._open_id, self._open_t
        self._open_id = self._open_t = None
        self._quiet = 0
        self.stats['open'] = False
        self.stats['open_since'] = None
        self._write_status()
        self.on_action(('cry_end', eid, t0, t))
