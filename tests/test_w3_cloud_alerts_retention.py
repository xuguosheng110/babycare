"""Unit tests for W3 deliverables:
- Generic OpenAI-Compatible Cloud AI (DeepSeek): daily report, vision blur, private skip,
  20 CNY/day hard budget ceiling, 3-error circuit breaker
- Dual-path AlertEngine + FeishuWebhookBot: cry alert, cooldown, fault alerts, offline safety
- Automated Retention: 60d clips, 30d snaps, 50 GiB low-space eviction, strict pin protection
"""
import io
import json
import os
import tempfile
import time
import unittest

import numpy as np

from babycare import feedback
from babycare.alerts import AlertEngine, FeishuWebhookBot
from babycare.analytics import summarize_day
from babycare.cloud_ai import CloudAIClient, blur_regions_jpeg
from babycare.cloud_ai.client import pick_latest_model
from babycare.gate import intervals
from babycare.retention import run_retention


class _FakeHTTPResp:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class CloudAITests(unittest.TestCase):
    def test_daily_report_budget_cap_private_skip_and_circuit_breaker(self):
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            calls = []

            def fake_open(req, timeout=30):
                calls.append(json.loads(req.data.decode('utf-8')))
                return _FakeHTTPResp({
                    'choices': [{'message': {'content': '今日作息稳定，建议保持规律喂养。'}}],
                    'usage': {'prompt_tokens': 300, 'completion_tokens': 120},
                })

            cfg = {
                'enabled': True, 'provider': 'deepseek',
                'base_url': 'https://api.deepseek.com/v1',
                'api_key': 'sk-test-dummy', 'model': 'deepseek-flash',
                'daily_budget_cny': 0.01,
                'price_per_1k_input_cny': 0.01, 'price_per_1k_output_cny': 0.05,
                'circuit_fail_threshold': 3, 'circuit_cooldown_s': 600.0,
                'private_window_s': 1800.0, 'blur_adult_faces': True,
            }
            cli = CloudAIClient(cfg, opener=fake_open)
            rep = summarize_day(db, '2026-12-13', now_ts=1797100000.0)
            res = cli.generate_daily_report(db, rep, now=1797100000.0)
            self.assertTrue(res['ok'])
            self.assertIn('今日作息稳定', res['summary'])
            self.assertEqual(calls[0]['model'], 'deepseek-flash')

            # Second call with 0.01 budget cap (first call cost 0.009) -> allow 1 more, then budget_exceeded
            res2 = cli.generate_daily_report(db, rep, now=1797100010.0)
            self.assertTrue(res2['ok'])
            res3 = cli.generate_daily_report(db, rep, now=1797100020.0)
            self.assertFalse(res3['ok'])
            self.assertEqual(res3['status'], 'budget_exceeded')

            # Private period skips vision review
            cli.cfg['daily_budget_cny'] = 20.0
            intervals.add_care_log(db, 'private', 1797100000.0, is_private=True, created_ts=1797100000.0)
            vres = cli.review_event_frame(db, 'ev-1', b'\xff\xd8fake', 'ctx', now=1797100100.0)
            self.assertFalse(vres['ok'])
            self.assertEqual(vres['status'], 'private_period_skipped')

            # Circuit breaker opens after 3 consecutive network errors
            def broken_open(req, timeout=30):
                raise OSError('network down')

            cli2 = CloudAIClient(dict(cfg, daily_budget_cny=20.0), opener=broken_open)
            for i in range(3):
                r = cli2.generate_daily_report(db, rep, now=1797100200.0 + i)
                self.assertFalse(r['ok'])
            self.assertTrue(cli2.circuit_is_open(1797100210.0))
            r4 = cli2.generate_daily_report(db, rep, now=1797100210.0)
            self.assertEqual(r4['status'], 'circuit_open')
            db.close()

    def test_auto_latest_model_resolution_and_retired_model_self_healing(self):
        import urllib.error
        # 1. Pure ranking: prefers DeepSeek official rolling alias `deepseek-flash` (V4.1-Flash-1214+),
        #    ignores retired `deepseek-chat`, and picks highest semantic version for `pro`
        self.assertEqual(
            pick_latest_model(['deepseek-chat', 'deepseek-flash', 'deepseek-v4-pro'], preference='flash'),
            'deepseek-flash',
        )
        self.assertEqual(
            pick_latest_model(['deepseek-v4-flash', 'deepseek-v5-flash'], preference='flash'),
            'deepseek-v5-flash',
        )
        self.assertEqual(
            pick_latest_model(['deepseek-flash', 'deepseek-v4-pro', 'deepseek-v4.1-pro'], preference='pro'),
            'deepseek-v4.1-pro',
        )

        # 2. Live auto-discovery via /v1/models when model="auto"
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            seen_urls = []
            sent_models = []

            def fake_open(req, timeout=30):
                seen_urls.append(req.full_url)
                if req.full_url.endswith('/models'):
                    return _FakeHTTPResp({'data': [{'id': 'deepseek-flash'}, {'id': 'deepseek-v4-pro'}]})
                body = json.loads(req.data.decode('utf-8'))
                sent_models.append(body['model'])
                if body['model'] == 'old-retired-v3':
                    raise urllib.error.HTTPError(req.full_url, 404, 'Not Found', {}, io.BytesIO(b'model not found'))
                return _FakeHTTPResp({
                    'model': body['model'],
                    'choices': [{'message': {'content': '自动选择最新 DeepSeek 模型生成复盘。'}}],
                    'usage': {'prompt_tokens': 100, 'completion_tokens': 50},
                })

            cfg = {
                'enabled': True, 'provider': 'deepseek',
                'base_url': 'https://api.deepseek.com/v1',
                'api_key': 'sk-test-dummy', 'model': 'auto',
                'auto_latest_model': True, 'model_preference': 'flash',
            }
            cli = CloudAIClient(cfg, opener=fake_open)
            rep = summarize_day(db, '2026-12-14', now_ts=1797250000.0)
            res = cli.generate_daily_report(db, rep, now=1797250000.0)
            self.assertTrue(res['ok'])
            self.assertEqual(res['model'], 'deepseek-flash')
            self.assertEqual(sent_models[-1], 'deepseek-flash')
            self.assertTrue(any(u.endswith('/models') for u in seen_urls))

            # 3. Retired model HTTP 404 triggers automatic refresh & single retry with latest model
            cli_old = CloudAIClient(dict(cfg, model='old-retired-v3', auto_latest_model=False), opener=fake_open)
            res_heal = cli_old.generate_daily_report(db, rep, now=1797250010.0)
            self.assertTrue(res_heal['ok'])
            self.assertEqual(res_heal['model'], 'deepseek-flash')
            db.close()

    def test_local_adult_face_blur_modifies_face_box_only(self):
        try:
            import cv2
        except ImportError:
            self.skipTest('cv2 not installed on test host')
        img = np.zeros((160, 160, 3), dtype=np.uint8)
        # Checkerboard high-frequency pattern inside adult face box (20:100, 20:100)
        img[20:100:2, 20:100:2] = 255
        _, enc = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        orig_std = float(cv2.imdecode(np.frombuffer(enc.tobytes(), np.uint8), cv2.IMREAD_COLOR)[30:90, 30:90].std())
        blurred_jpg = blur_regions_jpeg(enc.tobytes(), [(20, 20, 100, 100)])
        blurred = cv2.imdecode(np.frombuffer(blurred_jpg, np.uint8), cv2.IMREAD_COLOR)
        blur_std = float(blurred[30:90, 30:90].std())
        self.assertLess(blur_std, orig_std * 0.4)


class AlertsEngineTests(unittest.TestCase):
    def test_cry_and_fault_alerts_with_cooldown_and_feishu_card(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, 'data')
            run_dir = os.path.join(d, 'run')
            os.makedirs(run_dir, exist_ok=True)
            sent_cards = []

            def fake_open(req, timeout=8):
                sent_cards.append(json.loads(req.data.decode('utf-8')))
                return _FakeHTTPResp({'code': 0})

            bot = FeishuWebhookBot('https://open.feishu.cn/open-apis/bot/v2/hook/test', secret='sec123', opener=fake_open)
            now = 2000.0
            with open(os.path.join(run_dir, 'cry-status.json'), 'w') as f:
                json.dump({'open': True, 'last_score': 0.88, 'ts': now}, f)
            with open(os.path.join(run_dir, 'audio-status.json'), 'w') as f:
                json.dump({'updated': now - 100.0}, f)  # stalled!

            eng = AlertEngine(root, run_dir=run_dir, cfg={'cry_cooldown_s': 60, 'fault_cooldown_s': 300, 'min_free_gib': 0},
                              bot=bot, frame_probe=lambda: True)
            fired = eng.check_once(now=now)
            kinds = {x['kind'] for x in fired}
            self.assertEqual(kinds, {'cry', 'fault_audio'})
            self.assertEqual(len(sent_cards), 2)
            self.assertIn('sign', sent_cards[0])

            # Polling again immediately must be suppressed by cooldown
            fired2 = eng.check_once(now=now + 5.0)
            self.assertEqual(fired2, [])

    def test_daily_digest_formats_and_pushes_feishu_card(self):
        from babycare.alerts.daily_digest import run_daily_digest
        with tempfile.TemporaryDirectory() as d:
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            db.execute(
                'INSERT INTO vlm_reviews(event_id, model, prompt_ver, verdict, summary, cost_cny, status, created_ts) '
                'VALUES (?,?,?,?,?,?,?,?)',
                ('daily-report-2026-12-13', 'deepseek-flash', 'daily_v1', 'ok', '今日表现很棒。', 0.005, 'ok', 1000.0))
            db.commit()
            db.close()

            sent = []

            def fake_open(req, timeout=8):
                sent.append(json.loads(req.data.decode('utf-8')))
                return _FakeHTTPResp({'code': 0})

            bot = FeishuWebhookBot('https://open.feishu.cn/open-apis/bot/v2/hook/test', opener=fake_open)
            res = run_daily_digest(d, day_str='2026-12-13', alerts_cfg_path='/nonexistent',
                                   cloud_cfg_path='/nonexistent', bot=bot)
            self.assertTrue(res['ok'])
            self.assertEqual(len(sent), 1)
            self.assertIn('今日表现很棒', sent[0]['card']['elements'][0]['content'])


class RetentionTests(unittest.TestCase):
    def test_retention_deletes_expired_and_low_space_while_protecting_pinned(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'clips'))
            os.makedirs(os.path.join(d, 'snapshots'))
            os.makedirs(os.path.join(d, 'logs'))
            db = intervals.connect(os.path.join(d, 'babycare.sqlite'))
            db.executescript(feedback.SCHEMA)
            now = time.time()
            # Pin one old clip!
            feedback.add_event(db, 'ev-pin', 'cry', now - 90 * 86400)
            feedback.attach_clip(db, 'ev-pin', 'clips/old_pinned.mp4', now - 90 * 86400, now - 90 * 86400 + 20, pinned=1)
            db.commit()
            db.close()

            def _mk(rel, age_days, size=1024):
                p = os.path.join(d, rel)
                with open(p, 'wb') as f:
                    f.write(b'x' * size)
                mt = now - age_days * 86400
                os.utime(p, (mt, mt))
                return p

            p_pin = _mk('clips/old_pinned.mp4', 90, 2048)
            p_old = _mk('clips/old_unpinned.mp4', 75, 2048)
            p_old_j = _mk('clips/old_unpinned.json', 75, 128)
            p_fresh = _mk('clips/fresh.mp4', 5, 4096)
            p_snap_old = _mk('snapshots/old.jpg', 40, 512)
            p_snap_new = _mk('snapshots/new.jpg', 2, 512)

            # First run: normal free space (200 GiB) -> deletes only expired unpinned
            res = run_retention(d, clip_days=60, snap_days=30, min_free_gib=50, now=now,
                                free_bytes_fn=lambda: 200 * (1024 ** 3))
            self.assertEqual(res['deleted_clips'], 1)
            self.assertEqual(res['deleted_snaps'], 1)
            self.assertTrue(os.path.exists(p_pin))      # PINNED PROTECTED!
            self.assertFalse(os.path.exists(p_old))
            self.assertFalse(os.path.exists(p_old_j))
            self.assertTrue(os.path.exists(p_fresh))
            self.assertFalse(os.path.exists(p_snap_old))
            self.assertTrue(os.path.exists(p_snap_new))

            # Second run: simulate low disk space (10 GiB < 50 GiB) -> evicts fresh unpinned, STILL protects pinned!
            res2 = run_retention(d, clip_days=60, snap_days=30, min_free_gib=50, now=now,
                                 free_bytes_fn=lambda: 10 * (1024 ** 3))
            self.assertGreaterEqual(res2['low_space_evictions'], 1)
            self.assertTrue(os.path.exists(p_pin))      # PINNED STILL PROTECTED!
            self.assertFalse(os.path.exists(p_fresh))


if __name__ == '__main__':
    unittest.main()
