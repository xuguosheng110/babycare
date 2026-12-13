"""Outbound-only Feishu custom bot webhook card sender (zero inbound ports).

Never attaches raw baby/family photos (privacy rule). Sends concise alert cards
with event type, timestamp, details, and LAN playback URL.
"""
import base64
import hashlib
import hmac
import json
import time
import urllib.request


def sign_feishu(secret, timestamp_s):
    string_to_sign = f'{timestamp_s}\n{secret}'.encode('utf-8')
    digest = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode('utf-8')


class FeishuWebhookBot:
    def __init__(self, webhook_url='', secret='', timeout_s=8.0, opener=None):
        self.webhook_url = (webhook_url or '').strip()
        self.secret = (secret or '').strip()
        self.timeout_s = float(timeout_s)
        self._opener = opener or urllib.request.urlopen

    @property
    def configured(self):
        return bool(self.webhook_url and self.webhook_url.startswith('https://'))

    def send_card(self, title, body, severity='high', lan_url=''):
        if not self.configured:
            return {'ok': False, 'status': 'unconfigured'}
        color = {'high': 'red', 'warn': 'orange', 'info': 'blue', 'ok': 'green'}.get(severity, 'blue')
        elements = [{'tag': 'markdown', 'content': body}]
        if lan_url:
            elements.append({'tag': 'markdown', 'content': f'局域网查看入口：`{lan_url}`'})
        payload = {
            'msg_type': 'interactive',
            'card': {
                'header': {'title': {'tag': 'plain_text', 'content': title}, 'template': color},
                'elements': elements,
            },
        }
        if self.secret:
            ts = str(int(time.time()))
            payload['timestamp'] = ts
            payload['sign'] = sign_feishu(self.secret, ts)
        req = urllib.request.Request(
            self.webhook_url,
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with self._opener(req, timeout=self.timeout_s) as r:
                resp = json.loads(r.read().decode('utf-8', 'replace'))
            ok = resp.get('code', resp.get('StatusCode', 0)) == 0
            return {'ok': ok, 'status': 'sent' if ok else 'rejected', 'resp': resp}
        except Exception as e:
            return {'ok': False, 'status': 'failed', 'error': str(e)}
