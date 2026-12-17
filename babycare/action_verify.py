"""Three-layer hybrid Action Recognition & Verification for Babycare 2.1.

Pure local YOLO person-boxes cannot reliably separate feeding vs diaper change
vs burping/soothing on a crib camera. This module implements a truthful,
high-recall 3-layer workflow:
  Layer 1 (Local multi-signal proposal): fuses caregiver face visits, crib away
      durations, cry events, night motion clips, and time-since-last-feeding
      into structured ``action_candidates`` with evidence hints.
  Layer 2 (Optional Cloud VLM verification): on-demand DeepSeek / OpenAI vision
      check over blurred keyframes (fail-closed adult face blur + private window
      skip + daily CNY budget cap + circuit breaker).
  Layer 3 (Parent 1-tap confirmation): confirming on 8088 or the 3.5" SPI touch
      kiosk records ground-truth in ``action_verifications``, auto-syncs feeding
      or diaper entries into ``care_logs``, and pins matching clips (``pinned=1``)
      for future Phase-2 local model fine-tuning.
"""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import time

from . import feedback
from .analytics import StructuredEventLogger
from .cloud_ai.client import NON_MEDICAL_SYSTEM_PROMPT, blur_regions_jpeg
from .gate import intervals

LOCAL_TZ = timezone(timedelta(hours=8))

SCHEMA = """
CREATE TABLE IF NOT EXISTS action_verifications(
  cand_id TEXT PRIMARY KEY,
  day TEXT NOT NULL,
  source_kind TEXT NOT NULL,
  start_ts REAL NOT NULL,
  end_ts REAL,
  suggested_action TEXT,
  vlm_action TEXT,
  vlm_confidence REAL,
  vlm_evidence TEXT,
  verified_action TEXT,
  care_log_id INTEGER,
  clip_file TEXT,
  reviewer TEXT,
  verified_ts REAL,
  updated_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS action_verifications_day ON action_verifications(day, start_ts);
"""

ACTION_LABELS = {
    'feed_bottle': '🍼 瓶喂',
    'feed_breast': '🤱 亲喂',
    'diaper_wet': '💧 换尿湿片',
    'diaper_dirty': '💩 换大便片',
    'diaper_both': '💧💩 换尿+便',
    'holding_soothe': '🤗 抱哄 / 拍嗝',
    'rollover_awake': '🔄 翻身 / 踢被醒来',
    'sleeping': '😴 安静睡眠',
    'cry_soothe': '😭 哭闹安抚',
    'other': '📝 其他照护',
    'ignored': '✗ 误报 / 忽略',
}

CARE_SYNC_ACTIONS = {'feed_bottle', 'feed_breast', 'diaper_wet', 'diaper_dirty', 'diaper_both'}


def ensure_schema(db):
    db.executescript(SCHEMA)
    db.executescript(feedback.SCHEMA)


def _day_window(day_str=None):
    if not day_str:
        day_str = datetime.fromtimestamp(time.time(), LOCAL_TZ).strftime('%Y-%m-%d')
    dt0 = datetime.strptime(day_str, '%Y-%m-%d').replace(tzinfo=LOCAL_TZ)
    return day_str, dt0.timestamp(), (dt0 + timedelta(days=1)).timestamp()


def _find_overlapping_clip(clips_dir: Path, start_ts: float, end_ts: float, event_id: str = None):
    """Find the best matching MP4 clip for `[start_ts, end_ts]` without ever linking a disjoint clip.

    Priority:
      1. Exact `event_id` match in clip metadata `event_ids` (ranked by actual time overlap).
      2. Strict positive time overlap `[cs, ce] ∩ [s, e]` (ranked by largest overlap, then nearest midpoint).
      3. For zero-length point events (`start_ts == end_ts`), allow <= 1.0s containment tolerance.
    Returns `None` if no clip truly covers this event.
    """
    if not clips_dir or not clips_dir.is_dir():
        return None
    s_ev = float(start_ts)
    e_ev = float(end_ts) if end_ts is not None else s_ev
    if e_ev < s_ev:
        e_ev = s_ev
    mid_ev = 0.5 * (s_ev + e_ev)
    is_point = (e_ev - s_ev) < 0.05

    id_matches = []
    ov_matches = []
    for jp in sorted(clips_dir.glob('*.json')):
        try:
            meta = json.loads(jp.read_text(encoding='utf-8'))
            fname = meta.get('file')
            if not fname or not (clips_dir / fname).is_file():
                continue
            act = meta.get('actual') or meta.get('requested') or [meta.get('start'), meta.get('end')]
            if not act or act[0] is None:
                continue
            cs = float(act[0])
            ce = float(act[1]) if len(act) > 1 and act[1] is not None else cs
            if ce < cs:
                ce = cs
            ov = min(ce, e_ev) - max(cs, s_ev)
            mid_dist = abs(0.5 * (cs + ce) - mid_ev)
            ev_ids = meta.get('event_ids') or []
            clip_name = str(meta.get('clip') or '')
            if event_id and (event_id in ev_ids or clip_name.startswith(f'{event_id}-')):
                id_matches.append((ov, -mid_dist, fname))
                continue
            if ov > 0.0:
                ov_matches.append((ov, -mid_dist, fname))
            elif is_point and (cs - 1.0) <= s_ev <= (ce + 1.0):
                ov_matches.append((0.0, -mid_dist, fname))
        except Exception:
            continue

    if id_matches:
        id_matches.sort(reverse=True)
        return id_matches[0][2]
    if ov_matches:
        ov_matches.sort(reverse=True)
        return ov_matches[0][2]
    return None


def _last_feed_before(db, ts):
    row = db.execute(
        "SELECT ts FROM care_logs WHERE kind IN ('feed_bottle','feed_breast','feed') AND ts <= ? "
        "ORDER BY ts DESC LIMIT 1", (float(ts),)
    ).fetchone()
    return float(row[0]) if row else None


def _has_care_log_near(db, start_ts, end_ts, pad_s=600.0):
    s = float(start_ts) - pad_s
    e = float(end_ts or start_ts) + pad_s
    row = db.execute(
        "SELECT log_id, kind FROM care_logs WHERE kind IN "
        "('feed_bottle','feed_breast','feed','diaper_wet','diaper_dirty','diaper_both') "
        "AND ts >= ? AND ts <= ? LIMIT 1", (s, e)
    ).fetchone()
    return row is not None


def _load_dosod_props(db, day):
    """Load DOSOD open-vocabulary care-prop evidence events persisted in `event_log`."""
    props = []
    for lid, ts, grp, subj, pjson in db.execute(
        'SELECT log_id, ts, event_type, subject, payload_json '
        'FROM event_log WHERE day=? AND category="prop" ORDER BY ts DESC',
        (day,),
    ):
        try:
            pl = json.loads(pjson) if pjson else {}
        except json.JSONDecodeError:
            pl = {}
        props.append({
            'log_id': lid,
            'ts': float(ts),
            'group': str(grp or pl.get('group') or ''),
            'label': str(pl.get('label') or ''),
            'label_zh': str(pl.get('label_zh') or subj or grp),
            'icon': str(pl.get('icon') or '🎯'),
            'score': float(pl.get('score') or 0.0),
            'hits': int(pl.get('hits') or 1),
            'near_person': bool(pl.get('near_person')),
            'in_crib': bool(pl.get('in_crib')),
            'suggested_action': pl.get('suggested_action'),
            'evidence': str(pl.get('evidence') or f'DOSOD 检出 {subj or grp}'),
        })
    return props


def _fuse_dosod_evidence(prop_events, start_ts, end_ts, hints, default_suggested, matched_ids, pad_s=90.0):
    """Attach overlapping DOSOD prop detections to an action candidate window."""
    s0 = float(start_ts) - pad_s
    e0 = float(end_ts or start_ts) + pad_s
    hits = [p for p in prop_events if s0 <= p['ts'] <= e0]
    if not hits:
        return default_suggested, [], None
    for p in hits:
        matched_ids.add(p['log_id'])
    # Prioritize strong feeding / diaper prop evidence over generic heuristics
    priority = {'feeding_prop': 3, 'diaper_prop': 3, 'soothe_prop': 2, 'sleep_safety_prop': 1}
    best = max(hits, key=lambda p: (priority.get(p['group'], 0), p['score']))
    ev_texts = []
    seen_groups = set()
    for p in sorted(hits, key=lambda x: (-priority.get(x['group'], 0), -x['score'])):
        if p['group'] in seen_groups:
            continue
        seen_groups.add(p['group'])
        ev_texts.append(f"{p['icon']} {p['evidence']}")
    for txt in ev_texts[:2]:
        hints.append(txt)
    suggested = best.get('suggested_action') or default_suggested
    return suggested, hits[:4], '；'.join(ev_texts[:2])


def list_action_candidates(db, clips_dir=None, day_str=None):
    """Mine multi-signal evidence (FaceID + Away + Cry + optional DOSOD props)
    to propose verifiable newborn care actions."""
    ensure_schema(db)
    day, win_s, win_e = _day_window(day_str)
    cdir = Path(clips_dir) if clips_dir else None

    # Load existing verification / VLM annotations and DOSOD prop events for this day
    existing = {}
    for row in db.execute(
        'SELECT cand_id, vlm_action, vlm_confidence, vlm_evidence, verified_action, care_log_id, reviewer, verified_ts '
        'FROM action_verifications WHERE day=?', (day,)
    ):
        existing[row[0]] = {
            'vlm_action': row[1], 'vlm_confidence': row[2], 'vlm_evidence': row[3],
            'verified_action': row[4], 'care_log_id': row[5], 'reviewer': row[6], 'verified_ts': row[7],
        }
    prop_events = _load_dosod_props(db, day)
    matched_prop_ids = set()

    candidates = []

    # Signal 1: Caregiver bedside interactions >= 45s (exclude baby_seen rows!)
    for iid, name, role, kind, s, e, dur, lat in db.execute(
        "SELECT interaction_id, person_name, role, kind, start_ts, end_ts, duration_s, cry_response_latency_s "
        "FROM caregiver_interactions "
        "WHERE start_ts >= ? AND start_ts < ? AND role != 'baby' AND kind != 'baby_seen' "
        "ORDER BY start_ts DESC", (win_s, win_e)
    ):
        dur_s = float(dur or ((e - s) if e else 0.0))
        if dur_s < 45.0:
            continue
        cid = f'cg-{iid}'
        last_feed = _last_feed_before(db, s)
        since_feed_h = round((s - last_feed) / 3600.0, 1) if last_feed else None
        already_logged = _has_care_log_near(db, s, e)
        if already_logged and cid not in existing:
            continue
        hints = [f'{name or role}床边照护 {int(round(dur_s))} 秒']
        if lat is not None:
            hints.append(f'哭声后 {int(round(lat))} 秒到场安抚')
        if since_feed_h is not None and since_feed_h >= 2.0:
            hints.append(f'距上次喂奶 {since_feed_h}h（高概率喂奶/换片）')
            suggested = 'feed_bottle'
        elif dur_s >= 180.0:
            hints.append('持续 >=3 分钟，疑似喂奶或哄睡')
            suggested = 'feed_bottle'
        else:
            suggested = 'holding_soothe'
        suggested, d_props, d_ev = _fuse_dosod_evidence(prop_events, s, e, hints, suggested, matched_prop_ids)
        clip = _find_overlapping_clip(cdir, s, e) if cdir else None
        rec = existing.get(cid, {})
        candidates.append({
            'cand_id': cid, 'day': day, 'source_kind': 'caregiver_visit',
            'start_ts': s, 'end_ts': e, 'duration_s': round(dur_s, 1),
            'title': f'{name or role} 床边照护（{int(round(dur_s // 60)) or 1} 分钟）',
            'hints': hints,
            'suggested_action': rec.get('vlm_action') or suggested,
            'dosod_props': d_props,
            'dosod_evidence': d_ev,
            'clip_file': clip,
            'vlm_action': rec.get('vlm_action'),
            'vlm_confidence': rec.get('vlm_confidence'),
            'vlm_evidence': rec.get('vlm_evidence'),
            'verified_action': rec.get('verified_action'),
            'reviewer': rec.get('reviewer'),
        })

    # Signal 2a: True baby away / out-of-crib episodes >= 120s computed directly from
    # merged EMPTY gate intervals (fixes legacy bug where `leaving` logged pre-leave presence!).
    now_clip = min(win_e, time.time()) if win_s <= time.time() < win_e else win_e
    empty_raw = []
    for st, s_i, e_i in db.execute(
        "SELECT state, start_ts, end_ts FROM intervals "
        "WHERE state='EMPTY' AND start_ts < ? AND (end_ts IS NULL OR end_ts > ?) ORDER BY start_ts ASC",
        (win_e, win_s),
    ):
        e_eff = min(win_e, now_clip) if e_i is None else min(win_e, float(e_i))
        s_eff = max(win_s, float(s_i))
        if e_eff > s_eff:
            empty_raw.append((s_eff, e_eff, {}))
    # Merge brief <= 30s flickers inside an away episode
    away_eps = []
    for s_eff, e_eff, _ in empty_raw:
        if not away_eps or (s_eff - away_eps[-1][1]) > 30.0:
            away_eps.append([s_eff, e_eff])
        else:
            away_eps[-1][1] = max(away_eps[-1][1], e_eff)
    for s, e in reversed(away_eps):
        dur_s = float(e - s)
        # Skip whole-night uncalibrated empty rooms (> 4 hours) and short < 120s blips
        if dur_s < 120.0 or dur_s > 14400.0:
            continue
        # Only propose away if someone was actually in frame within 15 min before leaving
        had_before = db.execute(
            "SELECT 1 FROM intervals WHERE state IN ('STILL','ACTIVE') "
            "AND end_ts >= ? AND end_ts <= ? LIMIT 1",
            (s - 900.0, s + 30.0),
        ).fetchone()
        if not had_before:
            continue
        cid = f'away-{int(s)}'
        if _has_care_log_near(db, s, e) and cid not in existing:
            continue
        last_feed = _last_feed_before(db, s)
        since_feed_h = round((s - last_feed) / 3600.0, 1) if last_feed else None
        mins = max(1, int(round(dur_s / 60.0)))
        hints = [f'婴儿床无人/抱离 {mins} 分钟']
        if since_feed_h is not None and since_feed_h >= 2.0:
            hints.append(f'距上次喂奶 {since_feed_h}h，疑似抱出喂奶或换尿布')
        suggested = 'feed_bottle' if (since_feed_h is None or since_feed_h >= 2.0) else 'holding_soothe'
        title = f'抱离婴儿床 {mins} 分钟（待确认是否喂奶/换片）'
        suggested, d_props, d_ev = _fuse_dosod_evidence(prop_events, s, e, hints, suggested, matched_prop_ids)
        clip = _find_overlapping_clip(cdir, s, e) if cdir else None
        rec = existing.get(cid, {})
        candidates.append({
            'cand_id': cid, 'day': day, 'source_kind': 'away',
            'start_ts': s, 'end_ts': e, 'duration_s': round(dur_s, 1),
            'title': title, 'hints': hints,
            'suggested_action': rec.get('vlm_action') or suggested,
            'dosod_props': d_props,
            'dosod_evidence': d_ev,
            'clip_file': clip,
            'vlm_action': rec.get('vlm_action'),
            'vlm_confidence': rec.get('vlm_confidence'),
            'vlm_evidence': rec.get('vlm_evidence'),
            'verified_action': rec.get('verified_action'),
            'reviewer': rec.get('reviewer'),
        })

    # Signal 2b: Prolonged stillness alerts (`still_too_long`) from action_events
    for aid, kind, eid, s, e, dur in db.execute(
        "SELECT action_id, kind, event_id, start_ts, end_ts, duration_s "
        "FROM action_events WHERE kind='still_too_long' AND start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC",
        (win_s, win_e),
    ):
        dur_s = float(dur or ((e - s) if e else 0.0))
        cid = f'act-{aid}'
        if _has_care_log_near(db, s, e) and cid not in existing:
            continue
        hints = [f'静止保持超 {max(1, int(round(dur_s / 60.0)))} 分钟，建议确认宝宝睡姿安全']
        suggested = 'rollover_awake'
        title = '长时间静止待确认'
        suggested, d_props, d_ev = _fuse_dosod_evidence(prop_events, s, e, hints, suggested, matched_prop_ids)
        clip = _find_overlapping_clip(cdir, s, e, event_id=eid) if cdir else None
        rec = existing.get(cid, {})
        candidates.append({
            'cand_id': cid, 'day': day, 'source_kind': kind,
            'start_ts': s, 'end_ts': e, 'duration_s': round(dur_s, 1),
            'title': title, 'hints': hints,
            'suggested_action': rec.get('vlm_action') or suggested,
            'dosod_props': d_props,
            'dosod_evidence': d_ev,
            'clip_file': clip,
            'vlm_action': rec.get('vlm_action'),
            'vlm_confidence': rec.get('vlm_confidence'),
            'vlm_evidence': rec.get('vlm_evidence'),
            'verified_action': rec.get('verified_action'),
            'reviewer': rec.get('reviewer'),
        })

    # Signal 3: Confirmed cry events without verification
    for crid, eid, s, e, dur, sc in db.execute(
        'SELECT cry_id, event_id, start_ts, end_ts, duration_s, trigger_score '
        'FROM cry_events WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC', (win_s, win_e)
    ):
        cid = f'cry-{crid}'
        dur_s = float(dur or ((e - s) if e else 0.0))
        last_feed = _last_feed_before(db, s)
        since_feed_h = round((s - last_feed) / 3600.0, 1) if last_feed else None
        hints = [f'确认哭声 {int(round(dur_s))} 秒（得分 {round(float(sc or 0), 2)}）']
        if since_feed_h is not None and since_feed_h >= 2.2:
            hints.append(f'距上次喂奶 {since_feed_h}h，优先核实是否饿了')
            suggested = 'feed_bottle'
        else:
            suggested = 'cry_soothe'
        suggested, d_props, d_ev = _fuse_dosod_evidence(prop_events, s, e, hints, suggested, matched_prop_ids)
        clip = _find_overlapping_clip(cdir, s, e, event_id=eid) if cdir else None
        rec = existing.get(cid, {})
        candidates.append({
            'cand_id': cid, 'day': day, 'source_kind': 'cry',
            'start_ts': s, 'end_ts': e, 'duration_s': round(dur_s, 1),
            'title': f'哭声波次（{int(round(dur_s))} 秒）待标注原因/处理',
            'hints': hints,
            'suggested_action': rec.get('vlm_action') or suggested,
            'dosod_props': d_props,
            'dosod_evidence': d_ev,
            'clip_file': clip,
            'vlm_action': rec.get('vlm_action'),
            'vlm_confidence': rec.get('vlm_confidence'),
            'vlm_evidence': rec.get('vlm_evidence'),
            'verified_action': rec.get('verified_action'),
            'reviewer': rec.get('reviewer'),
        })

    # Signal 4: Standalone DOSOD care-prop detections (merged per group within 10 min
    # so a single bottle/diaper session never floods the list with duplicate cards;
    # exclude passive/non-action props like cup/thermometer/towel/high chair/bib from
    # spawning standalone cards, and require stronger confidence (>=0.62) for standalone
    # worn-diaper detections without a matched caregiver visit).
    _standalone_exclude = {
        'cup', 'thermometer', 'ear thermometer', 'high chair',
        'towel', 'bath towel', 'hand towel', 'bib',
    }
    standalone_props = [
        p for p in prop_events
        if p['log_id'] not in matched_prop_ids
        and p['group'] in ('feeding_prop', 'diaper_prop')
        and p['label'].lower() not in _standalone_exclude
        and (p['label'].lower() not in ('diaper', 'nappy') or float(p.get('score') or 0.0) >= 0.62)
        and (p['near_person'] or p['in_crib'])
    ]
    standalone_props.sort(key=lambda p: p['ts'])
    merged_props = []
    last_by_group = {}
    for p in standalone_props:
        prev = last_by_group.get(p['group'])
        if prev is not None and (p['ts'] - prev['end_ts']) <= 600.0:
            prev['end_ts'] = max(prev['end_ts'], p['ts'])
            prev['count'] += 1
            if p['score'] > prev['peak']['score']:
                prev['peak'] = p
        else:
            ep = {
                'group': p['group'],
                'start_ts': p['ts'],
                'end_ts': p['ts'],
                'count': 1,
                'peak': p,
                'first_log_id': p['log_id'],
            }
            merged_props.append(ep)
            last_by_group[p['group']] = ep

    for ep in reversed(merged_props):
        p = ep['peak']
        cid = f"dosod-{ep['first_log_id']}"
        s, e = ep['start_ts'], ep['end_ts']
        if _has_care_log_near(db, s, e) and cid not in existing:
            continue
        rec = existing.get(cid, {})
        sug = p.get('suggested_action') or ('feed_bottle' if p['group'] == 'feeding_prop' else 'diaper_wet')
        act_zh = ACTION_LABELS.get(sug, sug)
        clip = _find_overlapping_clip(cdir, s, e) if cdir else None
        cnt_tag = f"（时段内检出 {ep['count']} 次，疑似{act_zh}）" if ep['count'] > 1 else f"（疑似{act_zh}）"
        candidates.append({
            'cand_id': cid, 'day': day, 'source_kind': 'dosod_prop',
            'start_ts': s, 'end_ts': e, 'duration_s': round(max(0.0, e - s), 1),
            'title': f"{p['icon']} DOSOD 检出{p['label_zh']}{cnt_tag}",
            'hints': [p['evidence']],
            'suggested_action': rec.get('vlm_action') or sug,
            'dosod_props': [p],
            'dosod_evidence': f"{p['icon']} {p['evidence']}",
            'clip_file': clip,
            'vlm_action': rec.get('vlm_action'),
            'vlm_confidence': rec.get('vlm_confidence'),
            'vlm_evidence': rec.get('vlm_evidence'),
            'verified_action': rec.get('verified_action'),
            'reviewer': rec.get('reviewer'),
        })

    # Sort: unverified first, then newest first
    candidates.sort(key=lambda c: (0 if not c.get('verified_action') else 1, -(c.get('start_ts') or 0.0)))
    pending_count = sum(1 for c in candidates if not c.get('verified_action'))
    verified_count = sum(1 for c in candidates if c.get('verified_action'))
    return {
        'day': day,
        'pending_count': pending_count,
        'verified_count': verified_count,
        'candidates': candidates[:40],
        'action_labels': ACTION_LABELS,
    }


def _parse_vlm_json(text):
    m = re.search(r'\{[\s\S]*\}', text or '')
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def verify_candidate_vlm(db, cloud_ai, cand_id, jpg_bytes, context_text='',
                         adult_face_boxes=(), day_str=None, start_ts=None,
                         source_kind='manual', now=None, log_dir=None):
    """Layer 2: Multimodal DeepSeek/OpenAI verification with fail-closed face blur & privacy gate."""
    ensure_schema(db)
    t = time.time() if now is None else float(now)
    day = day_str or datetime.fromtimestamp(t, LOCAL_TZ).strftime('%Y-%m-%d')
    blocked = cloud_ai._guard_check(db, vision=True, now=t)
    if blocked:
        return {'ok': False, 'status': blocked}

    safe_jpg = jpg_bytes
    if cloud_ai.cfg.get('blur_adult_faces', True) and adult_face_boxes:
        safe_jpg = blur_regions_jpeg(jpg_bytes, adult_face_boxes)

    b64 = base64.b64encode(safe_jpg).decode('ascii')
    prompt = (
        '请客观分析这张婴儿床监控画面（成人人脸已脱敏）及上下文，判断最可能的新生儿照护动作，'
        '仅返回严格 JSON（不要多余文字）：\n'
        '{"action":"feed_bottle|feed_breast|diaper_wet|diaper_dirty|holding_soothe|rollover_awake|sleeping|other",'
        '"confidence":0.0到1.0,"evidence":"一句简短客观中文依据（<=40字），不做医疗诊断"}\n'
        '上下文：' + str(context_text or '婴儿床常规照护核验')
    )
    messages = [
        {'role': 'system', 'content': NON_MEDICAL_SYSTEM_PROMPT},
        {'role': 'user', 'content': [
            {'type': 'text', 'text': prompt},
            {'type': 'image_url', 'image_url': {'url': f'data:image/jpeg;base64,{b64}'}},
        ]},
    ]
    mdl = cloud_ai.cfg.get('vision_model') or cloud_ai.cfg.get('model', 'deepseek-flash')
    burl = cloud_ai.cfg.get('vision_base_url') or cloud_ai.cfg.get('base_url', 'https://api.deepseek.com/v1')
    key = cloud_ai.cfg.get('vision_api_key') or cloud_ai.cfg.get('api_key', '')
    try:
        text, usage, used_mdl = cloud_ai._call_chat(messages, model=mdl, base_url=burl, api_key=key)
        cloud_ai._mark_success()
        cost = cloud_ai._estimate_cost_cny(usage)
        parsed = _parse_vlm_json(text) or {}
        act = parsed.get('action') if parsed.get('action') in ACTION_LABELS else 'other'
        conf = round(max(0.0, min(1.0, float(parsed.get('confidence', 0.5)))), 2)
        evid = str(parsed.get('evidence') or text)[:160]
        cloud_ai._record_review(db, f'actv-{cand_id}', used_mdl, 'action_verify_v1', act, evid, cost, 'ok',
                                now=t, log_dir=log_dir)
        db.execute(
            'INSERT INTO action_verifications(cand_id, day, source_kind, start_ts, vlm_action, '
            'vlm_confidence, vlm_evidence, updated_ts) VALUES (?,?,?,?,?,?,?,?) '
            'ON CONFLICT(cand_id) DO UPDATE SET vlm_action=excluded.vlm_action, '
            'vlm_confidence=excluded.vlm_confidence, vlm_evidence=excluded.vlm_evidence, '
            'updated_ts=excluded.updated_ts',
            (cand_id, day, source_kind, float(start_ts or t), act, conf, evid, t)
        )
        db.commit()
        return {
            'ok': True, 'cand_id': cand_id, 'action': act,
            'action_label': ACTION_LABELS.get(act, act),
            'confidence': conf, 'evidence': evid, 'cost_cny': cost, 'model': used_mdl,
        }
    except Exception as e:
        cloud_ai._mark_failure(t)
        cloud_ai._record_review(db, f'actv-{cand_id}', mdl, 'action_verify_v1', 'error', str(e)[:200], 0.0, 'failed', now=t)
        return {'ok': False, 'status': 'error', 'error': str(e)}


def _infer_candidate_end_ts(db, cand_id, fallback_ts):
    """Recover true event end_ts from source tables when caller omits end_ts."""
    cid = str(cand_id or '')
    try:
        if cid.startswith('cry-'):
            row = db.execute('SELECT end_ts FROM cry_events WHERE cry_id=?', (int(cid[4:]),)).fetchone()
            if row and row[0] is not None:
                return float(row[0])
        elif cid.startswith('cg-'):
            row = db.execute('SELECT end_ts FROM caregiver_interactions WHERE interaction_id=?', (int(cid[3:]),)).fetchone()
            if row and row[0] is not None:
                return float(row[0])
        elif cid.startswith('act-'):
            row = db.execute('SELECT end_ts, duration_s, start_ts FROM action_events WHERE action_id=?', (int(cid[4:]),)).fetchone()
            if row:
                if row[0] is not None:
                    return float(row[0])
                if row[1] is not None and row[2] is not None:
                    return float(row[2]) + float(row[1])
    except (ValueError, Exception):
        pass
    return fallback_ts


def confirm_action_candidate(db, cand_id, verified_action, *, day_str=None, source_kind='candidate',
                             start_ts=None, end_ts=None, amount_ml=None, note='',
                             reviewer='家长', clip_file='', now=None, log_dir=None):
    """Layer 3: Idempotent parent 1-tap confirmation -> sync/replace care_logs & pin/unpin clip."""
    ensure_schema(db)
    if verified_action not in ACTION_LABELS:
        raise ValueError(f'Unsupported verified_action: {verified_action}')
    t = time.time() if now is None else float(now)
    ts_event = float(start_ts) if start_ts is not None else t
    day = day_str or datetime.fromtimestamp(ts_event, LOCAL_TZ).strftime('%Y-%m-%d')
    amt_val = float(amount_ml) if amount_ml not in (None, '') else None
    auto_note = (note or f'动作验证确认 ({cand_id})').strip()[:200]

    prev_row = db.execute(
        'SELECT verified_action, care_log_id, clip_file, end_ts '
        'FROM action_verifications WHERE cand_id=?', (cand_id,)
    ).fetchone()
    prev_action = prev_row[0] if prev_row else None
    prev_care_log_id = prev_row[1] if prev_row else None
    prev_clip_file = prev_row[2] if prev_row else None
    prev_end_ts = prev_row[3] if prev_row else None

    eff_end_ts = (
        float(end_ts) if end_ts is not None
        else (float(prev_end_ts) if prev_end_ts is not None else _infer_candidate_end_ts(db, cand_id, ts_event))
    )
    eff_clip = clip_file or prev_clip_file or ''

    care_log_id = None
    if prev_care_log_id is not None:
        existing_log = db.execute(
            'SELECT log_id FROM care_logs WHERE log_id=?', (prev_care_log_id,)
        ).fetchone()
        if existing_log and verified_action == prev_action and verified_action in CARE_SYNC_ACTIONS:
            # Idempotent retry / amount edit on same action -> update in place, zero duplicates
            db.execute(
                'UPDATE care_logs SET amount_ml=?, note=?, reviewer=? WHERE log_id=?',
                (amt_val, auto_note, reviewer, prev_care_log_id),
            )
            care_log_id = prev_care_log_id
        else:
            # Action changed or revoked (e.g. feed_bottle -> diaper_wet or ignored): retract old row
            db.execute('DELETE FROM care_logs WHERE log_id=?', (prev_care_log_id,))

    if care_log_id is None and verified_action in CARE_SYNC_ACTIONS:
        care_log_id = intervals.add_care_log(
            db, verified_action, ts_event,
            amount_ml=amt_val,
            note=auto_note, is_private=False, reviewer=reviewer, created_ts=t,
        )

    pinned = False
    eid = f'actv-{cand_id}'
    has_event = db.execute('SELECT kind FROM events WHERE event_id=?', (eid,)).fetchone()
    if verified_action == 'ignored':
        if has_event is not None:
            feedback.mark(db, eid, 'false_positive', note=f'[ignored] {note}'.strip(), reviewer=reviewer, now=t)
            db.execute('UPDATE event_clips SET pinned=0 WHERE event_id=?', (eid,))
    elif eff_clip:
        if has_event is None:
            feedback.add_event(db, eid, verified_action, ts_event, source='action_verify', end_ts=eff_end_ts, now=t)
        else:
            db.execute('UPDATE events SET kind=?, end_ts=? WHERE event_id=?', (verified_action, eff_end_ts, eid))
        feedback.attach_clip(db, eid, f'clips/{os.path.basename(eff_clip)}', ts_event, eff_end_ts, pinned=1)
        if not (has_event is not None and prev_action == verified_action):
            feedback.mark(db, eid, 'correct', note=f'[{verified_action}] {note}'.strip(), reviewer=reviewer, now=t)
        pinned = True

    db.execute(
        'INSERT INTO action_verifications(cand_id, day, source_kind, start_ts, end_ts, '
        'verified_action, care_log_id, clip_file, reviewer, verified_ts, updated_ts) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?) '
        'ON CONFLICT(cand_id) DO UPDATE SET verified_action=excluded.verified_action, '
        'end_ts=excluded.end_ts, '
        'care_log_id=excluded.care_log_id, '
        'clip_file=COALESCE(excluded.clip_file, action_verifications.clip_file), '
        'reviewer=excluded.reviewer, verified_ts=excluded.verified_ts, updated_ts=excluded.updated_ts',
        (cand_id, day, source_kind, ts_event, eff_end_ts, verified_action, care_log_id,
         eff_clip or None, reviewer, t, t)
    )
    db.commit()

    if log_dir:
        StructuredEventLogger(db, log_dir=str(log_dir)).emit(
            'action_verify', verified_action, t, source='manual_parent', subject=reviewer,
            payload={'cand_id': cand_id, 'care_log_id': care_log_id, 'amount_ml': amount_ml,
                     'pinned': pinned, 'note': note}
        )
    return {
        'ok': True, 'cand_id': cand_id, 'verified_action': verified_action,
        'label': ACTION_LABELS[verified_action],
        'care_log_id': care_log_id, 'pinned': pinned,
    }
