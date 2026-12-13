"""Unit tests for sessionized counting, debouncing, structured event logs & daily growth analytics."""
from datetime import datetime, timezone, timedelta
import json
import os
import tempfile
import unittest

from babycare.analytics import (
    StructuredEventLogger,
    persist_daily_summary,
    summarize_day,
    summarize_range,
)
from babycare.gate import intervals
from babycare.gate.interactions import CaregiverInteractionTracker

TZ = timezone(timedelta(hours=8))


def ts_at(day_str, hh, mm, ss=0):
    dt = datetime.strptime(day_str, '%Y-%m-%d').replace(hour=hh, minute=mm, second=ss, tzinfo=TZ)
    return dt.timestamp()


class SessionizedAnalyticsTests(unittest.TestCase):
    def test_caregiver_visit_counting_merges_brief_exit_and_counts_real_visits(self):
        """Staying in frame or stepping out <120s = 1 visit; leaving >120s and returning = 2 visits."""
        tr = CaregiverInteractionTracker(leave_grace_s=30.0, reentry_merge_gap_s=120.0)
        mom_ev = [{'ts': 1000.0, 'kind': 'known_adult', 'person_id': 1, 'person_name': '妈妈', 'role': 'mom', 'sim': 0.9}]

        # 1. Enters and stays continuously for 20 min with repeated face detections -> still 1 visit
        a1 = tr.on_face_events(1000.0, mom_ev)
        self.assertEqual(len(a1), 1)
        self.assertEqual(tr.on_face_events(1060.0, mom_ev), [])
        self.assertEqual(tr.on_face_events(1600.0, mom_ev), [])
        self.assertEqual(tr.stats['sessions_started'], 1)

        # 2. Steps out briefly (closes after 30s grace, returns 45s later -> < 120s -> MERGED into same visit!)
        tr.tick(1600.0, 'STILL')
        closed = tr.tick(1635.0, 'EMPTY')
        self.assertEqual(closed[0][0], 'interaction_end')
        reopened = tr.on_face_events(1680.0, mom_ev)
        self.assertEqual(reopened[0][0], 'interaction_reopen')
        self.assertEqual(tr.stats['sessions_started'], 1)
        self.assertEqual(tr.stats['sessions_merged'], 1)

        # 3. Leaves for 10 min (> 120s), then returns -> counts as Visit #2
        tr.tick(1700.0, 'STILL')
        tr.tick(1740.0, 'EMPTY')
        a2 = tr.on_face_events(2400.0, mom_ev)
        self.assertEqual(a2[0][0], 'interaction_start')
        self.assertEqual(tr.stats['sessions_started'], 2)

    def test_full_day_growth_analytics_sleep_wake_away_cry_caregivers_and_diapers(self):
        day = '2027-02-01'
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            evlog = StructuredEventLogger(db, log_dir=os.path.join(d, 'logs'))
            evlog.emit('system', 'gate_start', ts_at(day, 0, 0), source='system')

            # Sleep intervals:
            # - Night sleep 00:00 -> 02:30, brief 2 min stir (<=5m merge!) -> 02:32 -> 04:00 (1 continuous 4h night sleep!)
            # - Formal NIGHT WAKE at 04:00 -> 04:30 (30 min awake = 1 night wake!)
            # - Back to sleep 04:30 -> 07:30 (3h sleep -> wakes at 07:30 daytime = 1 day wake)
            # - Daytime nap 10:00 -> 11:30 (1.5h nap -> wakes at 11:30 = 1 day wake)
            # - Short 3-min false micro-sleep 14:00 -> 14:03 (< 10 min min_sleep_s -> ignored!)
            sleep_data = [
                ('ASLEEP', ts_at(day, 0, 0), ts_at(day, 2, 30)),
                ('AWAKE', ts_at(day, 2, 30), ts_at(day, 2, 32)),
                ('ASLEEP', ts_at(day, 2, 32), ts_at(day, 4, 0)),
                ('AWAKE', ts_at(day, 4, 0), ts_at(day, 4, 30)),
                ('ASLEEP', ts_at(day, 4, 30), ts_at(day, 7, 30)),
                ('AWAKE', ts_at(day, 7, 30), ts_at(day, 9, 0)),
                ('NO_PERSON', ts_at(day, 9, 0), ts_at(day, 10, 0)),
                ('ASLEEP', ts_at(day, 10, 0), ts_at(day, 11, 30)),
                ('AWAKE', ts_at(day, 11, 30), ts_at(day, 14, 0)),
                ('ASLEEP', ts_at(day, 14, 0), ts_at(day, 14, 3)),
                ('UNCERTAIN', ts_at(day, 14, 3), ts_at(day, 24 - 1, 59)),
            ]
            for st, s, e in sleep_data:
                db.execute('INSERT INTO sleep_intervals(state, start_ts, end_ts, duration_s) VALUES (?,?,?,?)',
                           (st, s, e, e - s))

            # Away intervals: one 20s occlusion (ignored!) + two real leaves (60m & 25m -> away_count=2)
            away_data = [
                ('EMPTY', ts_at(day, 8, 10, 0), ts_at(day, 8, 10, 20)),
                ('EMPTY', ts_at(day, 9, 0), ts_at(day, 10, 0)),
                ('EMPTY', ts_at(day, 15, 0), ts_at(day, 15, 25)),
            ]
            for st, s, e in away_data:
                db.execute('INSERT INTO intervals(state, start_ts, end_ts, duration_s) VALUES (?,?,?,?)',
                           (st, s, e, e - s))

            # Cries: two bursts 30s apart (merge into 1 episode) + one evening cry -> cry_count=2
            cries = [
                ('c1', ts_at(day, 4, 0), ts_at(day, 4, 1), 0.72),
                ('c2', ts_at(day, 4, 1, 30), ts_at(day, 4, 3), 0.85),
                ('c3', ts_at(day, 18, 0), ts_at(day, 18, 2), 0.66),
            ]
            for eid, s, e, sc in cries:
                db.execute('INSERT INTO cry_events(event_id, start_ts, end_ts, duration_s, trigger_score) VALUES (?,?,?,?,?)',
                           (eid, s, e, e - s, sc))

            # Caregiver interactions:
            # 妈妈: 04:00:20->04:20 & 04:21->04:30 (60s gap -> merges into Visit #1!), plus 11:30->12:00 (Visit #2)
            # 外婆: 15:25->16:10 (Visit #1)
            inters = [
                (1, '妈妈', 'mom', 'cry_response', ts_at(day, 4, 0, 20), ts_at(day, 4, 20), 20.0),
                (1, '妈妈', 'mom', 'bedside_care', ts_at(day, 4, 21), ts_at(day, 4, 30), None),
                (1, '妈妈', 'mom', 'bedside_care', ts_at(day, 11, 30), ts_at(day, 12, 0), None),
                (2, '外婆', 'grandma_maternal', 'bedside_care', ts_at(day, 15, 25), ts_at(day, 16, 10), None),
            ]
            for pid, nm, rl, kd, s, e, lat in inters:
                db.execute(
                    'INSERT INTO caregiver_interactions(person_id, person_name, role, kind, start_ts, end_ts, duration_s, cry_response_latency_s) '
                    'VALUES (?,?,?,?,?,?,?,?)', (pid, nm, rl, kd, s, e, e - s, lat))

            # Care logs: 3 feeds (270 ml) + accidental double-tap within 20s (deduped!), 4 wet + 1 both (=5 wet, 1 dirty)
            intervals.add_care_log(db, 'feed_bottle', ts_at(day, 4, 10), amount_ml=90, reviewer='妈妈')
            intervals.add_care_log(db, 'feed_bottle', ts_at(day, 4, 10, 20), amount_ml=90, reviewer='妈妈')  # dup!
            intervals.add_care_log(db, 'feed_bottle', ts_at(day, 8, 0), amount_ml=90, reviewer='爸爸')
            intervals.add_care_log(db, 'feed_bottle', ts_at(day, 12, 0), amount_ml=90, reviewer='外婆')
            for hh in (4, 8, 12, 16):
                intervals.add_care_log(db, 'diaper_wet', ts_at(day, hh, 5))
            intervals.add_care_log(db, 'diaper_both', ts_at(day, 20, 0), note='金黄色软便')
            db.commit()

            rep = summarize_day(db, day)
            persist_daily_summary(db, rep)

            # Verify sleep & wake sessionized counts
            self.assertEqual(rep['sleep']['sleep_count'], 3)
            self.assertEqual(rep['sleep']['wake_count'], 3)
            self.assertEqual(rep['sleep']['night_wake_count'], 1)
            self.assertAlmostEqual(rep['sleep']['longest_sleep_s'], 4 * 3600, places=0)

            # Verify away count (20s occlusion filtered out)
            self.assertEqual(rep['away']['away_count'], 2)
            self.assertAlmostEqual(rep['away']['total_away_s'], 85 * 60, places=0)

            # Verify cry merged count
            self.assertEqual(rep['cry']['cry_count'], 2)

            # Verify caregiver visit deduplication (妈妈=2 visits not 3, 外婆=1 visit)
            self.assertEqual(rep['caregivers']['total_caregiver_visits'], 3)
            self.assertEqual(rep['caregivers']['by_person']['妈妈']['visit_count'], 2)
            self.assertEqual(rep['caregivers']['by_person']['妈妈']['cry_response_count'], 1)
            self.assertAlmostEqual(rep['caregivers']['by_person']['妈妈']['avg_cry_response_s'], 20.0)
            self.assertEqual(rep['caregivers']['by_person']['外婆']['visit_count'], 1)

            # Verify care logs (double-tap deduped!)
            self.assertEqual(rep['care']['feed_count'], 3)
            self.assertAlmostEqual(rep['care']['feed_ml_total'], 270.0)
            self.assertEqual(rep['care']['diaper_wet_count'], 5)
            self.assertEqual(rep['care']['diaper_dirty_count'], 1)

            # Verify 100.0% strict time budget closure
            tb = rep['time_budget']
            total_pct = round(tb['sleep_pct'] + tb['awake_pct'] + tb['away_pct'] + tb['unknown_pct'] + tb['offline_pct'], 1)
            self.assertEqual(total_pct, 100.0)

            # Verify daily_summary persisted & JSONL written
            row = db.execute('SELECT sleep_count, night_wake_count, diaper_wet_count, feed_ml_total FROM daily_summary WHERE day=?', (day,)).fetchone()
            self.assertEqual(row, (3, 1, 5, 270.0))
            rng_list = summarize_range(db, day, day)
            self.assertEqual(len(rng_list), 1)
            jsonl_path = os.path.join(d, 'logs', f'events-{day}.jsonl')
            self.assertTrue(os.path.isfile(jsonl_path))
            line = json.loads(open(jsonl_path, encoding='utf-8').readline())
            self.assertEqual(line['event_type'], 'gate_start')
            db.close()


if __name__ == '__main__':
    unittest.main()
