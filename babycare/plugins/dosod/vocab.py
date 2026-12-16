"""Open-vocabulary class lists & Babycare nursery prop taxonomy for DOSOD.

Supports:
  * Official D-Robotics RDK X5 LVIS-1203 re-parameterized `.bin` models
    (`dosod_mlp3x_{s,m,l}_rep-int{8,16}.bin`) via `configs/dosod_vocab_lvis1203.json`
  * Official `hobot_dosod` COCO-80 `.bin` models (built-in `COCO80_NAMES`)
  * Any custom nursery re-parameterized vocabulary JSON (`[["baby bottle"], ...]`
    or `["baby bottle", ...]`)
"""
import json
import os
from pathlib import Path

COCO80_NAMES = (
    'person', 'bicycle', 'car', 'motorcycle', 'airplane', 'bus', 'train', 'truck',
    'boat', 'traffic light', 'fire hydrant', 'stop sign', 'parking meter', 'bench',
    'bird', 'cat', 'dog', 'horse', 'sheep', 'cow', 'elephant', 'bear', 'zebra',
    'giraffe', 'backpack', 'umbrella', 'handbag', 'tie', 'suitcase', 'frisbee',
    'skis', 'snowboard', 'sports ball', 'kite', 'baseball bat', 'baseball glove',
    'skateboard', 'surfboard', 'tennis racket', 'bottle', 'wine glass', 'cup',
    'fork', 'knife', 'spoon', 'bowl', 'banana', 'apple', 'sandwich', 'orange',
    'broccoli', 'carrot', 'hot dog', 'pizza', 'donut', 'cake', 'chair', 'couch',
    'potted plant', 'bed', 'dining table', 'toilet', 'tv', 'laptop', 'mouse',
    'remote', 'keyboard', 'cell phone', 'microwave', 'oven', 'toaster', 'sink',
    'refrigerator', 'book', 'clock', 'vase', 'scissors', 'teddy bear', 'hair drier',
    'toothbrush',
)

# Maps raw open-vocabulary class labels (lowercased) into Babycare semantic
# care-prop groups used as local HOI evidence for action recognition.
PROP_GROUPS = {
    'feeding_prop': {
        'zh': '喂奶道具',
        'icon': '🍼',
        'suggested_action': 'feed_bottle',
        'color': '#38bdf8',
        'labels': {
            'baby bottle': '奶瓶',
            'feeding bottle': '奶瓶',
            'bottle': '奶瓶/瓶',
            'water bottle': '水瓶/奶瓶',
            'thermos bottle': '保温壶',
            'milk': '奶',
            'milk can': '奶粉罐',
            'formula can': '奶粉罐',
            'formula': '奶粉',
            'bottle warmer': '温奶器',
            'breast pump': '吸奶器',
            'milk pump': '吸奶器',
            'high chair': '婴儿餐椅',
            'bib': '围嘴',
            'sippy cup': '学饮杯',
            'cup': '水杯',
            'nipple': '奶嘴',
        },
    },
    'diaper_prop': {
        'zh': '换片道具',
        'icon': '💧',
        'suggested_action': 'diaper_wet',
        'color': '#2dd4bf',
        'labels': {
            'diaper': '纸尿裤',
            'nappy': '纸尿裤',
            'wet wipes': '湿巾',
            'baby wipes': '婴儿湿巾',
            'tissue paper': '柔纸巾',
            'toilet tissue': '纸巾',
            'paper towel': '纸巾',
            'hand towel': '口水巾/毛巾',
            'towel': '毛巾',
            'bath towel': '浴巾',
            'changing pad': '隔尿垫',
            'changing mat': '隔尿垫',
            'diaper pad': '隔尿垫',
            'diaper cream': '护臀膏',
            'thermometer': '耳温枪',
            'ear thermometer': '耳温枪',
        },
    },
    'soothe_prop': {
        'zh': '安抚道具',
        'icon': '🤗',
        'suggested_action': 'holding_soothe',
        'color': '#c084fc',
        'labels': {
            'pacifier': '安抚奶嘴',
            'teddy bear': '安抚玩偶',
            'plush toy': '毛绒玩偶',
            'stuffed animal': '安抚玩偶',
            'doll': '玩偶',
            'rattle': '摇铃',
            'toy': '玩具',
        },
    },
    'sleep_safety_prop': {
        'zh': '床品/遮挡',
        'icon': '🛌',
        'suggested_action': None,
        'color': '#fbbf24',
        'labels': {
            'blanket': '被子/毯子',
            'quilt': '被子',
            'baby sleeping bag': '婴儿睡袋',
            'sleeping bag': '睡袋',
            'bed rail': '床围护栏',
            'pillow': '枕头',
            'cushion': '靠垫',
        },
    },
    'crib_anchor': {
        'zh': '婴儿床定位',
        'icon': '🛏️',
        'suggested_action': None,
        'color': '#818cf8',
        'labels': {
            'crib': '婴儿床',
            'cradle': '摇篮',
            'bassinet': '婴儿睡篮',
            'baby buggy': '婴儿推车',
            'stroller': '婴儿推车',
        },
    },
}

# Build fast reverse lookup: normalized label -> (group_key, zh_label, icon, suggested_action, color)
LABEL_LOOKUP = {}
for _gk, _gmeta in PROP_GROUPS.items():
    for _raw_lbl, _zh in _gmeta['labels'].items():
        LABEL_LOOKUP[_raw_lbl.lower()] = {
            'group': _gk,
            'group_zh': _gmeta['zh'],
            'label_zh': _zh,
            'icon': _gmeta['icon'],
            'suggested_action': _gmeta['suggested_action'],
            'color': _gmeta['color'],
        }


def classify_prop(label):
    """Map an open-vocabulary DOSOD label to its Babycare care-prop metadata, or None."""
    key = str(label or '').strip().lower().replace('_', ' ')
    return LABEL_LOOKUP.get(key)


def _default_lvis_vocab_path():
    here = Path(__file__).resolve()
    candidates = (
        here.parents[3] / 'configs' / 'dosod_vocab_lvis1203.json',
        Path('/opt/babycare/app/configs/dosod_vocab_lvis1203.json'),
        Path('/etc/babycare/dosod_vocab_lvis1203.json'),
    )
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def load_vocabulary(vocab_path=None, expected_classes=None):
    """Load vocabulary list supporting both `[["a"], ["b"]]` and `["a", "b"]`.

    When ``vocab_path`` is omitted, auto-selects COCO-80 or bundled LVIS-1203
    based on ``expected_classes`` from the BPU model's output tensor shape.
    """
    paths = []
    if vocab_path and os.path.isfile(vocab_path):
        paths.append(vocab_path)
    elif expected_classes == 80:
        return list(COCO80_NAMES)
    else:
        lp = _default_lvis_vocab_path()
        if lp:
            paths.append(lp)

    for p in paths:
        try:
            raw = json.loads(Path(p).read_text(encoding='utf-8'))
            if isinstance(raw, list) and raw:
                names = [str(item[0] if isinstance(item, list) and item else item).strip() for item in raw]
                if expected_classes is None or len(names) == int(expected_classes):
                    return names
        except (OSError, json.JSONDecodeError, TypeError):
            continue

    if expected_classes == 80:
        return list(COCO80_NAMES)
    if expected_classes is not None:
        return [f'class_{i}' for i in range(int(expected_classes))]
    return list(COCO80_NAMES)
