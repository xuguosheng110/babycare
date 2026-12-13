"""Multi-scene AudioSet/YAMNet taxonomy & multi-scheme cry verification.

Extracts structured baby/human/home acoustic scenes and compares multiple cry
detection schemes from the exact same 521-class YAMNet forward pass (zero extra
inference cost). Pure Python stdlib + optional numpy array input.
"""
from collections import deque

# Exact YAMNet/AudioSet label -> concise Chinese display name
LABEL_ZH = {
    # Core human vocalizations requested by user (0,1,4,11,13,14,19,20,21,22,23)
    'Speech': '人声',
    'Child speech, kid speaking': '儿童说话',
    'Conversation': '交谈',
    'Narration, monologue': '独白/朗读',
    'Babbling': '咿呀学语',
    'Shout': '大喊',
    'Yell': '叫喊',
    'Children shouting': '儿童叫喊',
    'Screaming': '尖叫',
    'Whispering': '轻声细语',
    'Laughter': '笑声',
    'Baby laughter': '婴儿笑声',
    'Giggle': '咯咯笑',
    'Snicker': '窃笑',
    'Belly laugh': '大笑',
    'Chuckle, chortle': '轻笑',
    'Crying, sobbing': '哭泣/抽泣',
    'Baby cry, infant cry': '婴儿哭声',
    'Whimper': '呜咽',
    'Wail, moan': '哀哭/呻吟',
    'Sigh': '叹气',
    'Singing': '唱歌',
    'Child singing': '儿童唱歌',
    'Humming': '哼唱安抚',
    'Groan': '哼唧/低吟',
    'Grunt': '用劲哼声',
    'Whistling': '口哨声',
    # Breathing & physiological cues (non-medical daily observation)
    'Breathing': '呼吸声',
    'Wheeze': '喘鸣声',
    'Snoring': '打鼾声',
    'Gasp': '抽气声',
    'Pant': '喘气声',
    'Snort': '鼻哼声',
    'Cough': '咳嗽',
    'Throat clearing': '清嗓子',
    'Sneeze': '打喷嚏',
    'Sniff': '吸鼻子',
    'Walk, footsteps': '脚步声',
    'Burping, eructation': '打嗝/拍嗝',
    'Hiccup': '小打嗝(呃逆)',
    'Cheering': '欢呼',
    'Applause': '拍手/鼓掌',
    'Clapping': '拍手',
    'Chatter': '多人聊天',
    'Children playing': '儿童玩耍',
    # Music / soothing / nursery appliances / domestic environment
    'Music': '音乐',
    'Music for children': '儿歌',
    'Lullaby': '摇篮曲',
    'Background music': '背景音乐',
    'Door': '开关门',
    'Doorbell': '门铃',
    'Sliding door': '推拉门',
    'Knock': '敲门声',
    'Water tap, faucet': '水龙头水流',
    'Water': '水流声',
    'Hair dryer': '吹风机(白噪音)',
    'Vacuum cleaner': '吸尘器',
    'Mechanical fan': '风扇声',
    'Television': '电视声',
    'Radio': '收音机/广播',
    # Home safety alerts
    'Alarm': '警报声',
    'Telephone bell ringing': '电话铃声',
    'Alarm clock': '闹钟响铃',
    'Siren': '警笛声',
    'Smoke detector, smoke alarm': '烟雾报警器',
    'Fire alarm': '火警警报',
    'Dog': '狗叫',
    'Bark': '犬吠',
    'Cat': '猫叫',
    'Meow': '猫咪叫声',
    'Silence': '环境安静',
}

# 4 parallel cry/distress verification schemes (shadow-evaluated simultaneously!)
# Each label weight multiplies the raw YAMNet probability; scheme score = max(w * p).
CRY_SCHEMES = {
    'strict_baby': {
        'zh': '方案A · 严格婴儿哭',
        'desc': '仅匹配 Baby cry, infant cry (20)，误报最低，适合作为基线对照',
        'weights': {
            'Baby cry, infant cry': 1.0,
        },
    },
    'max_baby_crying': {
        'zh': '方案B · 婴儿哭+抽泣+呜咽',
        'desc': '匹配 Baby cry(20) / Crying, sobbing(19) / Whimper(21)，兼顾新生儿轻哭与稳健性',
        'weights': {
            'Baby cry, infant cry': 1.0,
            'Crying, sobbing': 1.0,
            'Whimper': 1.0,
        },
    },
    'weighted_distress': {
        'zh': '方案C · 加权抗噪不适融合',
        'desc': '对婴儿哭(1.0)/抽泣(0.95)/呜咽(0.90)/哀哭呻吟(0.85)/尖叫(0.70)/低吟(0.65)分层加权，防漏检且抗电视误报',
        'weights': {
            'Baby cry, infant cry': 1.0,
            'Crying, sobbing': 0.95,
            'Whimper': 0.90,
            'Wail, moan': 0.85,
            'Screaming': 0.70,
            'Groan': 0.65,
        },
    },
    'full_distress': {
        'zh': '方案D · 全不适高召回',
        'desc': '等权取 Baby cry(20) / Crying(19) / Whimper(21) / Wail, moan(22) / Screaming(11) / Groan(33) 最大值，漏检率最低',
        'weights': {
            'Baby cry, infant cry': 1.0,
            'Crying, sobbing': 1.0,
            'Whimper': 1.0,
            'Wail, moan': 1.0,
            'Screaming': 1.0,
            'Groan': 1.0,
        },
    },
}

# Backward-compatible alias: legacy variant='baby' maps to 'strict_baby'
SCHEME_ALIASES = {
    'baby': 'strict_baby',
    'strict_baby': 'strict_baby',
    'max_baby_crying': 'max_baby_crying',
    'weighted_distress': 'weighted_distress',
    'full_distress': 'full_distress',
}

# 7 rich baby, human, and domestic acoustic scenes tracked simultaneously
SOUND_SCENES = {
    'baby_distress': {
        'zh': '哭闹与不适',
        'icon': '😭',
        'color': '#e11d48',
        'track_events': False,  # handled by primary CryRule + shadow schemes
        'threshold': 0.06,
        'k': 2,
        'n': 4,
        'cooldown_s': 30.0,
        'labels': (
            'Baby cry, infant cry', 'Crying, sobbing', 'Whimper',
            'Wail, moan', 'Screaming', 'Groan',
        ),
    },
    'baby_happy': {
        'zh': '笑声与咿呀学语',
        'icon': '😄',
        'color': '#059669',
        'track_events': True,
        'threshold': 0.14,
        'k': 2,
        'n': 3,
        'cooldown_s': 45.0,
        'labels': (
            'Baby laughter', 'Laughter', 'Giggle', 'Chuckle, chortle',
            'Belly laugh', 'Babbling', 'Child speech, kid speaking',
        ),
    },
    'adult_speech': {
        'zh': '人声陪护与轻哄',
        'icon': '🗣️',
        'color': '#0284c7',
        'track_events': True,
        'threshold': 0.25,
        'k': 2,
        'n': 3,
        'cooldown_s': 60.0,
        'labels': (
            'Speech', 'Conversation', 'Whispering', 'Sigh',
            'Singing', 'Humming', 'Lullaby',
        ),
    },
    'health_respiratory': {
        'zh': '咳嗽/喷嚏/拍嗝/喘息',
        'icon': '🩺',
        'color': '#7c3aed',
        'track_events': True,
        'threshold': 0.16,
        'k': 2,
        'n': 3,
        'cooldown_s': 45.0,
        'labels': (
            'Cough', 'Sneeze', 'Burping, eructation', 'Hiccup',
            'Snoring', 'Wheeze', 'Gasp', 'Pant', 'Sniff',
        ),
    },
    'home_activity': {
        'zh': '开关门/敲门/脚步声',
        'icon': '🚪',
        'color': '#d97706',
        'track_events': True,
        'threshold': 0.20,
        'k': 2,
        'n': 3,
        'cooldown_s': 45.0,
        'labels': (
            'Door', 'Doorbell', 'Sliding door', 'Knock', 'Walk, footsteps',
        ),
    },
    'nursery_care_sound': {
        'zh': '冲奶水流/白噪音/音乐',
        'icon': '🎵',
        'color': '#0d9488',
        'track_events': True,
        'threshold': 0.24,
        'k': 2,
        'n': 3,
        'cooldown_s': 90.0,
        'labels': (
            'Water tap, faucet', 'Hair dryer', 'Vacuum cleaner',
            'Mechanical fan', 'Music', 'Music for children',
            'Television', 'Radio',
        ),
    },
    'home_safety_alarm': {
        'zh': '烟感/火警/居家警报',
        'icon': '🚨',
        'color': '#dc2626',
        'track_events': True,
        'threshold': 0.20,
        'k': 2,
        'n': 3,
        'cooldown_s': 60.0,
        'labels': (
            'Smoke detector, smoke alarm', 'Fire alarm',
            'Alarm', 'Alarm clock', 'Telephone bell ringing',
        ),
    },
}


def resolve_scheme(variant):
    return SCHEME_ALIASES.get(str(variant or '').strip(), 'max_baby_crying')


def label_to_zh(label):
    return LABEL_ZH.get(label, label)


class AudioSceneAnalyzer:
    """Fast index-precomputed evaluator for all 4 cry schemes + 7 acoustic scenes."""

    def __init__(self, labels):
        self.labels = list(labels)
        self._idx = {lbl: i for i, lbl in enumerate(self.labels)}
        self._schemes = {}
        for skey, sdef in CRY_SCHEMES.items():
            pairs = [(self._idx[lbl], float(w)) for lbl, w in sdef['weights'].items() if lbl in self._idx]
            self._schemes[skey] = pairs
        self._scenes = {}
        for ckey, cdef in SOUND_SCENES.items():
            idxs = [self._idx[lbl] for lbl in cdef['labels'] if lbl in self._idx]
            self._scenes[ckey] = idxs

    def evaluate(self, scores, top_k=5):
        """Return scheme_scores, per-scene summary, and top-k Chinese-labeled classes."""
        n = len(scores)
        scheme_scores = {}
        for skey, pairs in self._schemes.items():
            val = 0.0
            for idx, w in pairs:
                if idx < n:
                    s = float(scores[idx]) * w
                    if s > val:
                        val = s
            scheme_scores[skey] = round(val, 4)

        scenes = {}
        for ckey, idxs in self._scenes.items():
            best_s = 0.0
            best_lbl = ''
            for idx in idxs:
                if idx < n:
                    s = float(scores[idx])
                    if s > best_s:
                        best_s = s
                        best_lbl = self.labels[idx]
            cdef = SOUND_SCENES[ckey]
            scenes[ckey] = {
                'zh': cdef['zh'],
                'icon': cdef['icon'],
                'score': round(best_s, 4),
                'top_label': best_lbl,
                'top_zh': label_to_zh(best_lbl) if best_lbl else '',
            }

        # Top-K overall labels (works on both Python lists and numpy arrays)
        ranked = sorted(range(min(n, len(self.labels))), key=lambda i: float(scores[i]), reverse=True)[:top_k]
        top_labels = []
        for idx in ranked:
            sc = float(scores[idx])
            if sc < 0.01 and top_labels:
                break
            lbl = self.labels[idx]
            top_labels.append({
                'index': int(idx),
                'label': lbl,
                'zh': label_to_zh(lbl),
                'score': round(sc, 4),
            })

        return {
            'scheme_scores': scheme_scores,
            'scenes': scenes,
            'top_labels': top_labels,
        }


class SoundSceneTracker:
    """Per-scene k-of-n debouncer + cooldown tracker for non-cry home/baby sounds."""

    def __init__(self, overrides=None):
        ov = overrides or {}
        self._cfg = {}
        self._hits = {}
        self._last_fire = {}
        self._last_ts = None
        self.counts = {}
        self.recent = deque(maxlen=25)
        for ckey, cdef in SOUND_SCENES.items():
            if not cdef.get('track_events', False):
                continue
            custom = ov.get(ckey) if isinstance(ov.get(ckey), dict) else {}
            enabled = bool(custom.get('enabled', True))
            if not enabled:
                continue
            thres = float(custom.get('threshold', cdef['threshold']))
            k = max(1, int(custom.get('k', cdef['k'])))
            n = max(k, int(custom.get('n', cdef['n'])))
            cd = max(5.0, float(custom.get('cooldown_s', cdef['cooldown_s'])))
            self._cfg[ckey] = {'threshold': thres, 'k': k, 'n': n, 'cooldown_s': cd}
            self._hits[ckey] = deque(maxlen=n)
            self._last_fire[ckey] = -1e9
            self.counts[ckey] = 0

    def reset_quiet(self):
        for q in self._hits.values():
            q.append(False)

    def update(self, scenes_dict, ts, scheme_scores=None, top_labels=None):
        """Feed one evaluated window's scenes dict; returns list of newly fired scene events."""
        if self._last_ts is not None and (ts - self._last_ts) > 5.0:
            for q in self._hits.values():
                q.clear()
        self._last_ts = ts
        fired = []
        for ckey, cfg in self._cfg.items():
            if (ts - self._last_fire[ckey]) < cfg['cooldown_s']:
                continue
            sinfo = (scenes_dict or {}).get(ckey) or {}
            sc = float(sinfo.get('score') or 0.0)
            q = self._hits[ckey]
            q.append(sc >= cfg['threshold'])
            if sum(q) >= cfg['k']:
                self._last_fire[ckey] = ts
                q.clear()
                self.counts[ckey] = self.counts.get(ckey, 0) + 1
                cdef = SOUND_SCENES[ckey]
                ev = {
                    'ts': round(float(ts), 3),
                    'scene': ckey,
                    'zh': cdef['zh'],
                    'icon': cdef['icon'],
                    'score': round(sc, 4),
                    'top_label': sinfo.get('top_label') or '',
                    'top_zh': sinfo.get('top_zh') or cdef['zh'],
                    'scheme_scores': dict(scheme_scores or {}),
                    'top_labels': list(top_labels or [])[:3],
                }
                self.recent.appendleft(ev)
                fired.append(ev)
        return fired


def public_taxonomy():
    """JSON-serializable schema metadata for 8088/8090 frontends."""
    return {
        'schemes': {
            k: {
                'zh': v['zh'],
                'desc': v['desc'],
                'labels': [
                    {'label': lbl, 'zh': label_to_zh(lbl), 'weight': w}
                    for lbl, w in v['weights'].items()
                ],
            }
            for k, v in CRY_SCHEMES.items()
        },
        'scenes': {
            k: {
                'zh': v['zh'],
                'icon': v['icon'],
                'color': v['color'],
                'track_events': bool(v['track_events']),
                'threshold': v['threshold'],
                'labels': [{'label': lbl, 'zh': label_to_zh(lbl)} for lbl in v['labels']],
            }
            for k, v in SOUND_SCENES.items()
        },
    }
