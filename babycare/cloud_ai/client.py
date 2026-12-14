"""Generic OpenAI-Compatible Cloud AI client (DeepSeek default + pluggable VLM).

Supports any OpenAI-protocol cloud provider (DeepSeek, SiliconFlow, Zhipu GLM,
OpenRouter, Aliyun Bailian, etc.) via ``/etc/babycare/cloud-ai.json`` (0600).
Hard safety & cost guardrails built in:
  1. Privacy window gate: skips vision upload within 30 min of manual private tap.
  2. Local adult-face Gaussian blur before any image leaves the LAN (fail-closed).
  3. Hard daily budget ceiling in CNY (default 20 CNY/day), tracked in SQLite.
  4. Circuit breaker: 3 consecutive errors open the circuit for 10 min (local
     monitoring & alerts keep running 100% unaffected).
  5. Strict non-medical system prompt: parenting rhythm observation only.
"""
import base64
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request

from ..analytics import StructuredEventLogger

log = logging.getLogger('babycare.cloud_ai')
LOCAL_TZ = timezone(timedelta(hours=8))

DEFAULTS = {
    'enabled': False,
    'provider': 'deepseek',
    'base_url': 'https://api.deepseek.com/v1',
    'api_key': '',
    'model': 'deepseek-flash',  # "auto" / "latest" queries /v1/models; "deepseek-flash" is DeepSeek's official rolling latest alias
    'pro_model': 'deepseek-v4-pro',
    'model_preference': 'flash',    # 'flash' (fast multimodal default) or 'pro' (heavy reasoning)
    'auto_latest_model': False,     # True -> always resolve latest via /v1/models (cached 6h)
    'model_cache_ttl_s': 21600.0,
    'vision_base_url': '',      # empty -> reuse base_url
    'vision_api_key': '',       # empty -> reuse api_key
    'vision_model': '',         # empty -> reuse resolved model (DeepSeek V4.1 Flash supports native vision)
    'timeout_s': 45.0,
    'max_tokens': 1600,
    'daily_budget_cny': 20.0,
    'price_per_1k_input_cny': 0.002,
    'price_per_1k_output_cny': 0.008,
    'circuit_fail_threshold': 3,
    'circuit_cooldown_s': 600.0,
    'private_window_s': 1800.0,
    'blur_adult_faces': True,
}

_RETIRED_MODELS = {'deepseek-chat', 'deepseek-reasoner'}
_VER_RE = re.compile(r'v(\d+)(?:\.(\d+))?', re.I)


def _version_tuple(model_id):
    m = _VER_RE.search(str(model_id or ''))
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2) or 0))


def pick_latest_model(model_ids, preference='flash', fallback='deepseek-flash'):
    """Select the newest active model ID returned by an OpenAI-compatible `/v1/models` endpoint.

    Honors DeepSeek's official rolling aliases (`deepseek-flash`, `deepseek-pro`) first
    because DeepSeek routes them automatically to the latest checkpoint (e.g.
    `DeepSeek-V4.1-Flash-1214`), then falls back to highest semantic version `vX.Y`.
    """
    ids = [str(m).strip() for m in (model_ids or ()) if str(m).strip() and str(m).strip().lower() not in _RETIRED_MODELS]
    if not ids:
        return fallback
    pref = str(preference or 'flash').strip().lower()
    low_map = {m.lower(): m for m in ids}

    if pref == 'pro':
        if 'deepseek-pro' in low_map:
            return low_map['deepseek-pro']
        pros = [m for m in ids if 'pro' in m.lower()]
        if pros:
            return max(pros, key=lambda m: (_version_tuple(m), m))
        if 'deepseek-flash' in low_map:
            return low_map['deepseek-flash']
    else:
        # Official rolling latest alias takes priority (always points to newest Flash release)
        if 'deepseek-flash' in low_map:
            return low_map['deepseek-flash']
        flashes = [m for m in ids if 'flash' in m.lower()]
        if flashes:
            return max(flashes, key=lambda m: (_version_tuple(m), m))

    ds = [m for m in ids if 'deepseek' in m.lower()]
    if ds:
        return max(ds, key=lambda m: (_version_tuple(m), m))
    return ids[0]

DEFAULT_PATHS = (
    os.environ.get('BABYCARE_CLOUD_AI_CONFIG'),
    '/etc/babycare/cloud-ai.json',
)

NON_MEDICAL_SYSTEM_PROMPT = (
    '你是 Babycare 家庭育儿作息与成长复盘助手。请基于客观数据给出温暖、简洁、可执行的中文护理观察与建议。'
    '严格遵守非医疗红线：绝对不做疾病诊断、不开具医疗处方、不宣称预防婴儿猝死；'
    '若发现异常高频夜醒或喂养/排便骤变，仅温和提醒家长结合实际情况必要时咨询儿科医生。'
)


def load_cloud_ai_config(path=None):
    cfg = dict(DEFAULTS)
    paths = [path] if path else [p for p in DEFAULT_PATHS if p]
    for p in paths:
        try:
            data = json.loads(open(p, encoding='utf-8').read())
            if isinstance(data, dict):
                cfg.update({k: data[k] for k in cfg if k in data})
                break
        except (OSError, json.JSONDecodeError, TypeError):
            continue
    if os.environ.get('BABYCARE_CLOUD_API_KEY'):
        cfg['api_key'] = os.environ['BABYCARE_CLOUD_API_KEY'].strip()
    return cfg


def blur_regions_jpeg(jpg_bytes, boxes, quality=82):
    """Apply strong local Gaussian blur to adult face bounding boxes before cloud upload.

    Fail-closed: if boxes are present and cv2/numpy cannot decode or blur the image,
    raises ValueError rather than uploading unblurred adult faces.
    """
    if not boxes:
        return jpg_bytes
    import cv2
    import numpy as np
    arr = np.frombuffer(jpg_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError('Cannot decode JPEG for local face blur')
    h, w = img.shape[:2]
    for b in boxes:
        x1 = max(0, int(b[0]) - 8)
        y1 = max(0, int(b[1]) - 8)
        x2 = min(w, int(b[2]) + 8)
        y2 = min(h, int(b[3]) + 8)
        if x2 <= x1 or y2 <= y1:
            continue
        roi = img[y1:y2, x1:x2]
        k = max(21, ((min(x2 - x1, y2 - y1) // 2) | 1))
        img[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (k, k), 0)
    ok, enc = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise ValueError('Failed to re-encode blurred JPEG')
    return enc.tobytes()


class CloudAIClient:
    """OpenAI-compatible cloud client with budget cap, privacy gate & circuit breaker."""

    def __init__(self, cfg=None, opener=None):
        self.cfg = dict(DEFAULTS, **cfg) if isinstance(cfg, dict) else load_cloud_ai_config(cfg)
        self._opener = opener or urllib.request.urlopen
        self._consecutive_fails = 0
        self._circuit_open_until = 0.0
        self._models_cache = []
        self._models_cache_ts = 0.0
        self._resolved_model = None

    def list_available_models(self, *, base_url=None, api_key=None, force_refresh=False, now=None):
        """Fetch and cache model IDs from `{base_url}/models`."""
        t = time.time() if now is None else float(now)
        ttl = float(self.cfg.get('model_cache_ttl_s', 21600.0))
        if not force_refresh and self._models_cache and (t - self._models_cache_ts) < ttl:
            return list(self._models_cache)
        key = api_key or self.cfg.get('api_key', '')
        if not key:
            return []
        url = (base_url or self.cfg['base_url']).rstrip('/') + '/models'
        req = urllib.request.Request(
            url,
            headers={'Authorization': f'Bearer {key}', 'User-Agent': 'babycare-cloud-ai'},
            method='GET',
        )
        try:
            with self._opener(req, timeout=min(12.0, float(self.cfg.get('timeout_s', 45.0)))) as resp:
                data = json.loads(resp.read().decode('utf-8', 'replace'))
            ids = [str(m.get('id')).strip() for m in (data.get('data') or []) if isinstance(m, dict) and m.get('id')]
            if ids:
                self._models_cache = ids
                self._models_cache_ts = t
            return ids
        except Exception as e:
            log.debug('Failed to fetch /models from %s: %s', url, e)
            return list(self._models_cache)

    def resolve_model(self, requested=None, *, base_url=None, api_key=None, force_refresh=False, now=None):
        """Resolve `"auto"` / `"latest"` / retired aliases to the newest live model ID."""
        req_m = str(requested if requested is not None else self.cfg.get('model') or '').strip()
        auto_mode = (
            req_m.lower() in ('', 'auto', 'latest')
            or req_m.lower() in _RETIRED_MODELS
            or bool(self.cfg.get('auto_latest_model'))
        )
        if not auto_mode and not force_refresh:
            return req_m
        pref = self.cfg.get('model_preference', 'flash')
        fallback = 'deepseek-v4-pro' if str(pref).lower() == 'pro' else 'deepseek-flash'
        ids = self.list_available_models(base_url=base_url, api_key=api_key, force_refresh=force_refresh, now=now)
        chosen = pick_latest_model(ids, preference=pref, fallback=fallback)
        self._resolved_model = chosen
        return chosen

    @property
    def enabled(self):
        return bool(self.cfg.get('enabled') and self.cfg.get('api_key'))

    def circuit_is_open(self, now=None):
        t = time.time() if now is None else float(now)
        return t < self._circuit_open_until

    def today_spent_cny(self, db, now=None):
        t = time.time() if now is None else float(now)
        dt0 = datetime.fromtimestamp(t, LOCAL_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
        start_ts = dt0.timestamp()
        row = db.execute(
            'SELECT COALESCE(SUM(cost_cny), 0.0) FROM vlm_reviews WHERE created_ts >= ?',
            (start_ts,)
        ).fetchone()
        return round(float(row[0] or 0.0), 4)

    def is_private_active(self, db, now=None):
        t = time.time() if now is None else float(now)
        win = float(self.cfg.get('private_window_s', 1800.0))
        row = db.execute(
            'SELECT ts FROM care_logs WHERE is_private=1 AND ts >= ? ORDER BY ts DESC LIMIT 1',
            (t - win,)
        ).fetchone()
        return row is not None

    def _estimate_cost_cny(self, usage):
        if not isinstance(usage, dict):
            return 0.005
        pt = float(usage.get('prompt_tokens') or 0)
        ct = float(usage.get('completion_tokens') or 0)
        cost = (pt / 1000.0) * float(self.cfg['price_per_1k_input_cny']) + \
               (ct / 1000.0) * float(self.cfg['price_per_1k_output_cny'])
        return round(max(cost, 0.0001), 5)

    def _post_chat_once(self, url, key, mdl, messages, max_tokens):
        payload = {
            'model': mdl,
            'messages': messages,
            'max_tokens': int(max_tokens or self.cfg.get('max_tokens', 1600)),
            'temperature': 0.4,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={
                'Authorization': f'Bearer {key}',
                'Content-Type': 'application/json',
            },
            method='POST',
        )
        with self._opener(req, timeout=float(self.cfg.get('timeout_s', 45.0))) as resp:
            raw = resp.read().decode('utf-8', 'replace')
        data = json.loads(raw)
        choice = (data.get('choices') or [{}])[0].get('message') or {}
        content = (choice.get('content') or '').strip()
        if not content and choice.get('reasoning_content'):
            content = str(choice['reasoning_content']).strip()
        usage = data.get('usage') or {}
        actual_model = str(data.get('model') or mdl)
        return content, usage, actual_model

    def _call_chat(self, messages, *, model=None, base_url=None, api_key=None, max_tokens=None):
        burl = (base_url or self.cfg['base_url']).rstrip('/')
        url = burl + '/chat/completions'
        key = api_key or self.cfg['api_key']
        mdl = self.resolve_model(model, base_url=burl, api_key=key)
        try:
            return self._post_chat_once(url, key, mdl, messages, max_tokens)
        except urllib.error.HTTPError as e:
            # Self-healing fallback: if a model ID was retired (HTTP 400/404), query /v1/models and retry once
            if e.code in (400, 404):
                fresh = self.resolve_model('auto', base_url=burl, api_key=key, force_refresh=True)
                if fresh and fresh != mdl:
                    log.warning('Cloud AI model %s returned HTTP %s; auto-switched to latest %s', mdl, e.code, fresh)
                    return self._post_chat_once(url, key, fresh, messages, max_tokens)
            raise

    def _guard_check(self, db, *, vision=False, now=None):
        t = time.time() if now is None else float(now)
        if not self.enabled:
            return 'disabled'
        if self.circuit_is_open(t):
            return 'circuit_open'
        spent = self.today_spent_cny(db, t)
        if spent >= float(self.cfg.get('daily_budget_cny', 20.0)):
            return 'budget_exceeded'
        if vision and self.is_private_active(db, t):
            return 'private_period_skipped'
        return None

    def _record_review(self, db, event_id, model, prompt_ver, verdict, summary, cost_cny, status, now=None, log_dir=None):
        t = time.time() if now is None else float(now)
        cur = db.execute(
            'INSERT INTO vlm_reviews(event_id, model, prompt_ver, verdict, summary, cost_cny, status, created_ts) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (event_id, model, prompt_ver, verdict, summary, float(cost_cny), status, t))
        db.commit()
        if log_dir:
            StructuredEventLogger(db, log_dir=log_dir).emit(
                'cloud_ai', prompt_ver, t, source='cloud_ai', subject=model,
                payload={'event_id': event_id, 'status': status, 'cost_cny': cost_cny})
        return cur.lastrowid

    def _mark_failure(self, now=None):
        t = time.time() if now is None else float(now)
        self._consecutive_fails += 1
        if self._consecutive_fails >= int(self.cfg.get('circuit_fail_threshold', 3)):
            self._circuit_open_until = t + float(self.cfg.get('circuit_cooldown_s', 600.0))
            log.warning('Cloud AI circuit breaker opened for %.0fs after %d errors',
                        self.cfg.get('circuit_cooldown_s', 600.0), self._consecutive_fails)

    def _mark_success(self):
        self._consecutive_fails = 0
        self._circuit_open_until = 0.0

    def generate_daily_report(self, db, summary, trend=None, now=None, log_dir=None):
        """Generate a concise Chinese daily parenting/growth insight report via DeepSeek/OpenAI API."""
        t = time.time() if now is None else float(now)
        day = summary.get('day', '')
        event_id = f'daily-report-{day}'
        blocked = self._guard_check(db, vision=False, now=t)
        if blocked:
            return {'ok': False, 'status': blocked, 'spent_cny': self.today_spent_cny(db, t),
                    'budget_cny': self.cfg['daily_budget_cny']}

        compact_ctx = {
            'day': day,
            'sleep': {k: summary['sleep'][k] for k in (
                'sleep_count', 'day_nap_count', 'night_sleep_count',
                'total_sleep_s', 'longest_sleep_s', 'wake_count', 'night_wake_count', 'avg_wake_window_s')},
            'away': {'away_count': summary['away']['away_count'], 'total_away_s': summary['away']['total_away_s']},
            'cry': {'cry_count': summary['cry']['cry_count'], 'total_cry_s': summary['cry']['total_cry_s']},
            'care': {k: summary['care'][k] for k in (
                'feed_count', 'feed_ml_total', 'diaper_wet_count', 'diaper_dirty_count')},
            'caregivers': {
                name: {k: v[k] for k in ('role', 'visit_count', 'total_duration_s', 'cry_response_count', 'avg_cry_response_s')}
                for name, v in (summary.get('caregivers', {}).get('by_person') or {}).items()
            },
            'time_budget': summary['time_budget'],
        }
        if trend:
            compact_ctx['recent_days'] = trend.get('days', [])[-7:]

        user_prompt = (
            '请基于以下 Babycare 今日实测成长统计 JSON（全部已防抖归并），输出一份简洁清晰的中文每日育儿复盘（不超过 350 字），'
            '分成 4 个小点：1）睡眠与夜醒观察；2）吃拉尿与哭声规律；3）家人陪护亮点；4）明日小建议。'
            '如果某项数据为 0 或覆盖率偏低，请诚实说明“尚在采集/未记录”，禁止编造数据。\n\n'
            + json.dumps(compact_ctx, ensure_ascii=False)
        )
        messages = [
            {'role': 'system', 'content': NON_MEDICAL_SYSTEM_PROMPT},
            {'role': 'user', 'content': user_prompt},
        ]
        try:
            text, usage, mdl = self._call_chat(messages)
            self._mark_success()
            cost = self._estimate_cost_cny(usage)
            rid = self._record_review(db, event_id, mdl, 'daily_v1', 'ok', text, cost, 'ok', now=t, log_dir=log_dir)
            return {
                'ok': True, 'review_id': rid, 'day': day, 'model': mdl,
                'summary': text, 'cost_cny': cost,
                'spent_cny': self.today_spent_cny(db, t),
                'budget_cny': self.cfg['daily_budget_cny'],
            }
        except Exception as e:
            self._mark_failure(t)
            self._record_review(db, event_id, self.cfg['model'], 'daily_v1', 'error', str(e)[:300], 0.0, 'failed', now=t)
            return {'ok': False, 'status': 'error', 'error': str(e),
                    'circuit_open': self.circuit_is_open(t)}

    def review_event_frame(self, db, event_id, jpg_bytes, prompt_context,
                           adult_face_boxes=(), now=None, log_dir=None):
        """Multimodal visual review (works with deepseek-flash or any OpenAI vision provider)."""
        t = time.time() if now is None else float(now)
        blocked = self._guard_check(db, vision=True, now=t)
        if blocked:
            self._record_review(db, event_id, self.cfg.get('vision_model') or self.cfg['model'],
                                'vision_v1', blocked, '', 0.0, 'skipped', now=t)
            return {'ok': False, 'status': blocked}

        safe_jpg = jpg_bytes
        if self.cfg.get('blur_adult_faces', True) and adult_face_boxes:
            safe_jpg = blur_regions_jpeg(jpg_bytes, adult_face_boxes)

        b64 = base64.b64encode(safe_jpg).decode('ascii')
        messages = [
            {'role': 'system', 'content': NON_MEDICAL_SYSTEM_PROMPT},
            {'role': 'user', 'content': [
                {'type': 'text', 'text': (
                    '请结合以下画面与上下文，用 2 句话简述当前婴儿床状态（是否有宝宝/大人、是否安静或活动、画面是否遮挡），'
                    '仅陈述客观画面，不做医疗判断。上下文：' + str(prompt_context)
                )},
                {'type': 'image_url', 'image_url': {'url': f'data:image/jpeg;base64,{b64}'}},
            ]},
        ]
        mdl = self.cfg.get('vision_model') or self.cfg['model']
        burl = self.cfg.get('vision_base_url') or self.cfg['base_url']
        key = self.cfg.get('vision_api_key') or self.cfg['api_key']
        try:
            text, usage, used_mdl = self._call_chat(messages, model=mdl, base_url=burl, api_key=key)
            self._mark_success()
            cost = self._estimate_cost_cny(usage)
            rid = self._record_review(db, event_id, used_mdl, 'vision_v1', 'reviewed', text, cost, 'ok', now=t, log_dir=log_dir)
            return {'ok': True, 'review_id': rid, 'model': used_mdl, 'summary': text, 'cost_cny': cost}
        except Exception as e:
            self._mark_failure(t)
            self._record_review(db, event_id, mdl, 'vision_v1', 'error', str(e)[:300], 0.0, 'failed', now=t)
            return {'ok': False, 'status': 'error', 'error': str(e), 'circuit_open': self.circuit_is_open(t)}
