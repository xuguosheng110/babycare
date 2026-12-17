"""Sessionized counting & growth analytics engine for Babycare 2.1.

Solves the core telemetry problem: raw frame/detector outputs must NEVER be
counted naively as "appearances" or "wakes". Instead, all continuous signals
are debounced and merged into semantically meaningful episodes ("times"):
  * Sleep episodes & wake counts (separating brief stirs from real wakes & night wakes)
  * Away / out-of-crib episodes (filtering short occlusions < min_away_s)
  * Cry episodes (merging interrupted cry bursts within cry_merge_gap_s)
  * Caregiver visit episodes (per person: staying in frame or stepping out briefly
    < reentry_merge_gap_s counts as ONE visit; leaving longer and returning counts
    as a NEW visit)
  * Care logs (feeds + total ml, wet diapers, dirty diapers, with duplicate guard)
  * Honest 100% daily time budget (sleep + awake + away + unknown + offline = 100%)
"""
from datetime import datetime, timezone, timedelta
import json
import time

LOCAL_TZ = timezone(timedelta(hours=8))

DEFAULT_RULES = {
    'min_sleep_s': 600.0,           # >= 10 min ASLEEP counts as a valid sleep episode
    'sleep_merge_gap_s': 300.0,     # brief <= 5 min interruption between ASLEEP blocks merges into 1 sleep
    'min_wake_s': 120.0,            # >= 2 min AWAKE after a valid sleep counts as 1 formal wake
    'night_hours': (22, 7),         # 22:00 - 07:00 local time counts as night wake
    'min_away_s': 60.0,             # EMPTY >= 60 s counts as 1 valid away/leave episode
    'away_merge_gap_s': 30.0,       # flicker < 30 s inside away merges into 1 away episode
    'cry_merge_gap_s': 60.0,        # cry bursts separated by <= 60 s merge into 1 cry episode
    'visit_merge_gap_s': 120.0,     # same caregiver returning within <= 120 s merges into 1 visit
    'min_visit_s': 5.0,             # visits shorter than 5 s ignored as noise
    'care_dedup_s': 60.0,           # accidental double-tap of same care kind within 60 s
}


def day_bounds(day_str):
    """Return (start_ts, end_ts) epoch seconds for local YYYY-MM-DD."""
    dt = datetime.strptime(day_str, '%Y-%m-%d').replace(tzinfo=LOCAL_TZ)
    return dt.timestamp(), (dt + timedelta(days=1)).timestamp()


def _is_night(ts, night_hours=(22, 7)):
    h = datetime.fromtimestamp(ts, LOCAL_TZ).hour
    s, e = night_hours
    return (h >= s or h < e) if s > e else (s <= h < e)


def _clip_span(s, e, win_s, win_e, now_ts):
    # Guard against historical RTC/NTP clock-jump rows (e.g. 2000-01-01 -> 2026)
    if e is not None and (e < s or (e - s) > 86400.0 * 3):
        return None
    if e is None and s < win_s - 86400.0 * 3:
        return None
    e = min(win_e, now_ts) if e is None else e
    s = max(s, win_s)
    e = min(e, win_e)
    return (s, e) if e > s else None


def merge_spans(spans, max_gap_s):
    """Merge sorted (start, end, meta_list) intervals separated by <= max_gap_s."""
    ordered = sorted(spans, key=lambda x: x[0])
    merged = []
    for item in ordered:
        s, e = item[0], item[1]
        meta = item[2] if len(item) > 2 else {}
        if not merged or s - merged[-1]['end_ts'] > max_gap_s:
            merged.append({'start_ts': s, 'end_ts': e, 'parts': [meta]})
        else:
            merged[-1]['end_ts'] = max(merged[-1]['end_ts'], e)
            merged[-1]['parts'].append(meta)
    for ep in merged:
        ep['duration_s'] = round(ep['end_ts'] - ep['start_ts'], 2)
    return merged


def _analyze_sleep_and_wakes(rows, win_s, win_e, now_ts, rules):
    """Sessionize sleep episodes across midnight boundaries and require AWAKE evidence for wakes."""
    horizon = min(win_e, now_ts)
    # Only cap closed cross-midnight spans when querying a live/in-progress window (now_ts < win_e);
    # for completed days (now_ts >= win_e), preserve full closed spans past midnight before clipping.
    stitch_cap = float(now_ts) if now_ts < win_e else None
    asleep_full = []
    awake_full = []
    for state, s, e in rows:
        s_f = float(s)
        e_f = float(now_ts) if e is None else float(e)
        if stitch_cap is not None and e_f > stitch_cap:
            e_f = stitch_cap
        if e_f <= s_f:
            continue
        if state == 'ASLEEP':
            asleep_full.append((s_f, e_f, {'state': state}))
        elif state == 'AWAKE':
            awake_full.append((s_f, e_f))

    # Merge brief stirs & enforce min_sleep_s on UNCLIPPED episodes so cross-midnight sleep
    # (e.g. 23:54 -> 00:06 = 12 min) is never discarded by midnight splitting.
    merged_full = merge_spans(asleep_full, rules['sleep_merge_gap_s'])
    valid_full = [ep for ep in merged_full if ep['duration_s'] >= rules['min_sleep_s']]

    valid_sleeps = []
    for ep in valid_full:
        cs = max(ep['start_ts'], win_s)
        ce = min(ep['end_ts'], horizon)
        if ce <= cs:
            continue
        valid_sleeps.append({
            'start_ts': cs,
            'end_ts': ce,
            'duration_s': round(ce - cs, 2),
            'orig_start_ts': ep['start_ts'],
            'orig_end_ts': ep['end_ts'],
        })

    # Count formal wakes: require genuine AWAKE observation (>= min_wake_s) after a sleep
    # episode that actually ended inside [win_s, horizon) (NO_PERSON / offline is NOT a wake).
    wakes = []
    for i, ep in enumerate(valid_sleeps):
        end_t = ep['orig_end_ts']
        if not (win_s <= end_t < horizon) or abs(end_t - now_ts) < 1.0:
            continue
        # Next full sleep episode start (if any) or window horizon
        next_start = horizon
        for nxt in valid_full:
            if nxt['start_ts'] > end_t:
                next_start = min(horizon, nxt['start_ts'])
                break
        if next_start <= end_t:
            continue
        awake_s = 0.0
        for aw_s, aw_e in awake_full:
            ov = min(aw_e, next_start) - max(aw_s, end_t)
            if ov > 0.0:
                awake_s += ov
        wake_dur = next_start - end_t
        if awake_s >= rules['min_wake_s']:
            wakes.append({
                'ts': round(end_t, 2),
                'wake_window_s': round(wake_dur, 2),
                'is_night': _is_night(end_t, rules['night_hours']),
            })

    total_sleep_s = round(sum(ep['duration_s'] for ep in valid_sleeps), 2)
    longest_sleep_s = round(max((ep['duration_s'] for ep in valid_sleeps), default=0.0), 2)
    night_sleeps = [ep for ep in valid_sleeps if _is_night(ep['start_ts'], rules['night_hours'])]
    day_sleeps = [ep for ep in valid_sleeps if not _is_night(ep['start_ts'], rules['night_hours'])]

    return {
        'sleep_count': len(valid_sleeps),
        'day_nap_count': len(day_sleeps),
        'night_sleep_count': len(night_sleeps),
        'total_sleep_s': total_sleep_s,
        'longest_sleep_s': longest_sleep_s,
        'wake_count': len(wakes),
        'night_wake_count': sum(1 for w in wakes if w['is_night']),
        'avg_wake_window_s': round(
            sum(w['wake_window_s'] for w in wakes) / len(wakes), 1) if wakes else None,
        'episodes': [
            {'start_ts': ep['start_ts'], 'end_ts': ep['end_ts'], 'duration_s': ep['duration_s']}
            for ep in valid_sleeps
        ],
        'wakes': wakes,
    }


def _analyze_away(interval_rows, win_s, win_e, now_ts, rules):
    empty_raw = []
    for state, s, e in interval_rows:
        if state != 'EMPTY':
            continue
        sp = _clip_span(s, e, win_s, win_e, now_ts)
        if sp:
            empty_raw.append((sp[0], sp[1], {}))
    merged = merge_spans(empty_raw, rules['away_merge_gap_s'])
    valid = [ep for ep in merged if ep['duration_s'] >= rules['min_away_s']]
    return {
        'away_count': len(valid),
        'total_away_s': round(sum(ep['duration_s'] for ep in valid), 2),
        'episodes': [
            {'start_ts': ep['start_ts'], 'end_ts': ep['end_ts'], 'duration_s': ep['duration_s']}
            for ep in valid
        ],
    }


def _analyze_cries(cry_rows, win_s, win_e, now_ts, rules):
    raw = []
    for eid, s, e, score in cry_rows:
        sp = _clip_span(s, e, win_s, win_e, now_ts)
        if sp:
            raw.append((sp[0], sp[1], {'event_id': eid, 'score': score}))
    merged = merge_spans(raw, rules['cry_merge_gap_s'])
    return {
        'cry_count': len(merged),
        'total_cry_s': round(sum(ep['duration_s'] for ep in merged), 2),
        'episodes': [
            {
                'start_ts': ep['start_ts'],
                'end_ts': ep['end_ts'],
                'duration_s': ep['duration_s'],
                'peak_score': max((p.get('score') or 0.0 for p in ep['parts']), default=0.0),
            }
            for ep in merged
        ],
    }


def _analyze_caregivers(inter_rows, win_s, win_e, now_ts, rules):
    by_person = {}
    for pid, name, role, kind, s, e, lat in inter_rows:
        if role == 'baby':
            continue
        sp = _clip_span(s, e, win_s, win_e, now_ts)
        if not sp:
            continue
        label = name or role
        key = f'{role}:{label}'
        by_person.setdefault(key, {'person_id': pid, 'name': label, 'role': role, 'raw': []})
        by_person[key]['raw'].append((sp[0], sp[1], {'kind': kind, 'latency': lat}))

    summary = {}
    total_visits = 0
    for key, info in by_person.items():
        merged = merge_spans(info['raw'], rules['visit_merge_gap_s'])
        valid = [ep for ep in merged if ep['duration_s'] >= rules['min_visit_s']]
        latencies = [
            p['latency'] for ep in valid for p in ep['parts']
            if p.get('latency') is not None
        ]
        total_visits += len(valid)
        summary[info['name']] = {
            'person_id': info['person_id'],
            'role': info['role'],
            'visit_count': len(valid),
            'total_duration_s': round(sum(ep['duration_s'] for ep in valid), 2),
            'cry_response_count': len(latencies),
            'avg_cry_response_s': round(sum(latencies) / len(latencies), 1) if latencies else None,
            'visits': [
                {'start_ts': ep['start_ts'], 'end_ts': ep['end_ts'], 'duration_s': ep['duration_s']}
                for ep in valid
            ],
        }
    return {
        'total_caregiver_visits': total_visits,
        'by_person': summary,
    }


def _analyze_care_logs(log_rows, win_s, win_e, rules):
    """Aggregate manual parent care_logs with double-tap deduplication."""
    counts = {
        'feed_count': 0,
        'feed_ml_total': 0.0,
        'diaper_wet_count': 0,
        'diaper_dirty_count': 0,
        'private_count': 0,
        'other_count': 0,
    }
    last_seen = {}
    items = []
    for log_id, kind, ts, amount_ml, note, is_priv, reviewer in sorted(log_rows, key=lambda r: r[2]):
        if not (win_s <= ts < win_e):
            continue
        # Guard against accidental duplicate double-tap ONLY when (kind, amount_ml, note) match;
        # intentional distinct/supplemental entries (e.g. force=True 20ml + 40ml) are preserved!
        prev = last_seen.get(kind)
        if (
            prev is not None
            and ts - prev[0] < rules['care_dedup_s']
            and prev[1] == amount_ml
            and (prev[2] or '') == (note or '')
        ):
            continue
        last_seen[kind] = (ts, amount_ml, note or '')
        items.append({
            'log_id': log_id, 'kind': kind, 'ts': ts, 'amount_ml': amount_ml,
            'note': note, 'is_private': bool(is_priv), 'reviewer': reviewer,
        })
        if kind in ('feed', 'feed_bottle', 'feed_breast'):
            counts['feed_count'] += 1
            if amount_ml:
                counts['feed_ml_total'] += float(amount_ml)
        elif kind == 'diaper_wet':
            counts['diaper_wet_count'] += 1
        elif kind == 'diaper_dirty':
            counts['diaper_dirty_count'] += 1
        elif kind == 'diaper_both':
            counts['diaper_wet_count'] += 1
            counts['diaper_dirty_count'] += 1
        elif kind == 'private':
            counts['private_count'] += 1
        else:
            counts['other_count'] += 1
    counts['feed_ml_total'] = round(counts['feed_ml_total'], 1)
    counts['logs'] = items
    return counts


def _time_budget_100pct(sleep_rows, interval_rows, win_s, win_e, now_ts):
    """Compute honest daily percentages strictly summing to 100.0%."""
    span_end = min(win_e, now_ts)
    elapsed = max(0.0, span_end - win_s)
    if elapsed <= 0:
        return {
            'elapsed_s': 0.0, 'coverage_pct': 0.0,
            'sleep_pct': 0.0, 'awake_pct': 0.0, 'away_pct': 0.0,
            'unknown_pct': 0.0, 'offline_pct': 100.0,
        }
    buckets = {'ASLEEP': 0.0, 'AWAKE': 0.0, 'NO_PERSON': 0.0, 'UNCERTAIN': 0.0}
    for state, s, e in sleep_rows:
        sp = _clip_span(s, e, win_s, win_e, now_ts)
        if sp and state in buckets:
            buckets[state] += sp[1] - sp[0]
    covered = sum(buckets.values())
    if covered <= 0.0:
        # Fallback to gate intervals if sleep_intervals has no rows yet
        for state, s, e in interval_rows:
            sp = _clip_span(s, e, win_s, win_e, now_ts)
            if not sp:
                continue
            dur = sp[1] - sp[0]
            if state == 'EMPTY':
                buckets['NO_PERSON'] += dur
            elif state == 'ACTIVE':
                buckets['AWAKE'] += dur
            else:
                buckets['UNCERTAIN'] += dur
        covered = sum(buckets.values())

    # Clamp covered <= elapsed so rounding/overlap never exceeds 100%
    if covered > elapsed:
        scale = elapsed / covered
        for k in buckets:
            buckets[k] *= scale
        covered = elapsed
    offline_s = max(0.0, elapsed - covered)

    raw_pcts = {
        'sleep_pct': buckets['ASLEEP'] * 100.0 / elapsed,
        'awake_pct': buckets['AWAKE'] * 100.0 / elapsed,
        'away_pct': buckets['NO_PERSON'] * 100.0 / elapsed,
        'unknown_pct': buckets['UNCERTAIN'] * 100.0 / elapsed,
        'offline_pct': offline_s * 100.0 / elapsed,
    }
    rounded = {k: round(v, 1) for k, v in raw_pcts.items()}
    # Adjust largest bucket by residual <= 0.2 so sum is strictly 100.0%
    diff = round(100.0 - sum(rounded.values()), 1)
    if diff != 0.0:
        biggest = max(rounded, key=lambda k: rounded[k])
        rounded[biggest] = round(rounded[biggest] + diff, 1)
    rounded['elapsed_s'] = round(elapsed, 1)
    rounded['coverage_pct'] = round(covered * 100.0 / elapsed, 1)
    return rounded


def summarize_day(db, day_str, now_ts=None, rules=None):
    """Compute complete sessionized daily growth & care report from babycare.sqlite."""
    r = dict(DEFAULT_RULES)
    if rules:
        r.update(rules)
    win_s, win_e = day_bounds(day_str)
    if now_ts is None:
        now = min(win_e, time.time()) if win_s <= time.time() < win_e else win_e
    else:
        now = float(now_ts)

    # Fetch ±12h padded sleep rows so cross-midnight episodes are stitched before daily clipping
    sleep_pad_s = 43200.0
    sleep_rows = db.execute(
        'SELECT state, start_ts, end_ts FROM sleep_intervals '
        'WHERE start_ts < ? AND (end_ts IS NULL OR end_ts > ?)',
        (win_e + sleep_pad_s, win_s - sleep_pad_s),
    ).fetchall()
    interval_rows = db.execute(
        'SELECT state, start_ts, end_ts FROM intervals '
        'WHERE start_ts < ? AND (end_ts IS NULL OR end_ts > ?)', (win_e, win_s)
    ).fetchall()
    cry_rows = db.execute(
        'SELECT event_id, start_ts, end_ts, trigger_score FROM cry_events '
        'WHERE start_ts < ? AND (end_ts IS NULL OR end_ts > ?)', (win_e, win_s)
    ).fetchall()
    inter_rows = db.execute(
        'SELECT person_id, person_name, role, kind, start_ts, end_ts, cry_response_latency_s '
        'FROM caregiver_interactions '
        'WHERE start_ts < ? AND (end_ts IS NULL OR end_ts > ?)', (win_e, win_s)
    ).fetchall()
    care_rows = db.execute(
        'SELECT log_id, kind, ts, amount_ml, note, is_private, reviewer '
        'FROM care_logs WHERE ts >= ? AND ts < ?', (win_s, win_e)
    ).fetchall()

    sleep = _analyze_sleep_and_wakes(sleep_rows, win_s, win_e, now, r)
    away = _analyze_away(interval_rows, win_s, win_e, now, r)
    cry = _analyze_cries(cry_rows, win_s, win_e, now, r)
    caregivers = _analyze_caregivers(inter_rows, win_s, win_e, now, r)
    care = _analyze_care_logs(care_rows, win_s, win_e, r)
    budget = _time_budget_100pct(sleep_rows, interval_rows, win_s, win_e, now)

    return {
        'day': day_str,
        'sleep': sleep,
        'away': away,
        'cry': cry,
        'caregivers': caregivers,
        'care': care,
        'time_budget': budget,
    }


def persist_daily_summary(db, summary, now_ts=None):
    """Upsert computed summary into ``daily_summary`` for fast multi-day trend charts."""
    ts = datetime.now(LOCAL_TZ).timestamp() if now_ts is None else float(now_ts)
    db.execute(
        """INSERT INTO daily_summary(
             day, sleep_count, total_sleep_s, longest_sleep_s, wake_count, night_wake_count,
             away_count, total_away_s, cry_count, total_cry_s,
             feed_count, feed_ml_total, diaper_wet_count, diaper_dirty_count,
             caregiver_json, budget_json, updated_ts
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(day) DO UPDATE SET
             sleep_count=excluded.sleep_count, total_sleep_s=excluded.total_sleep_s,
             longest_sleep_s=excluded.longest_sleep_s, wake_count=excluded.wake_count,
             night_wake_count=excluded.night_wake_count, away_count=excluded.away_count,
             total_away_s=excluded.total_away_s, cry_count=excluded.cry_count,
             total_cry_s=excluded.total_cry_s, feed_count=excluded.feed_count,
             feed_ml_total=excluded.feed_ml_total, diaper_wet_count=excluded.diaper_wet_count,
             diaper_dirty_count=excluded.diaper_dirty_count,
             caregiver_json=excluded.caregiver_json, budget_json=excluded.budget_json,
             updated_ts=excluded.updated_ts""",
        (
            summary['day'],
            summary['sleep']['sleep_count'],
            summary['sleep']['total_sleep_s'],
            summary['sleep']['longest_sleep_s'],
            summary['sleep']['wake_count'],
            summary['sleep']['night_wake_count'],
            summary['away']['away_count'],
            summary['away']['total_away_s'],
            summary['cry']['cry_count'],
            summary['cry']['total_cry_s'],
            summary['care']['feed_count'],
            summary['care']['feed_ml_total'],
            summary['care']['diaper_wet_count'],
            summary['care']['diaper_dirty_count'],
            json.dumps(summary['caregivers']['by_person'], ensure_ascii=False),
            json.dumps(summary['time_budget'], ensure_ascii=False),
            ts,
        ),
    )
    db.commit()


def summarize_range(db, start_day, end_day, now_ts=None, rules=None):
    """Multi-day growth trend list between start_day and end_day (inclusive)."""
    cur = datetime.strptime(start_day, '%Y-%m-%d')
    end = datetime.strptime(end_day, '%Y-%m-%d')
    days = []
    while cur <= end:
        ds = cur.strftime('%Y-%m-%d')
        days.append(summarize_day(db, ds, now_ts=now_ts, rules=rules))
        cur += timedelta(days=1)
    return days
