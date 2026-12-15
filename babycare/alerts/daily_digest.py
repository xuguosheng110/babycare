"""Daily Babycare growth & caregiving digest pushed via outbound Feishu bot.

Computes sessionized daily summary (sleep/wake/night-wake/away/cry/care/caregivers),
generates (or reuses cached) DeepSeek / OpenAI-compatible AI review, and sends a
clean Chinese interactive card to the configured Feishu group webhook (zero raw images).
"""
import argparse
import json
import logging
import os
import sys

from ..analytics import persist_daily_summary, summarize_day, summarize_range
from ..cloud_ai import CloudAIClient, load_cloud_ai_config
from ..gate import intervals
from ..portal_v2 import today_str
from .engine import load_alerts_config, resolve_lan_portal_url
from .feishu_bot import FeishuWebhookBot

log = logging.getLogger('babycare.daily_digest')


def format_digest_markdown(summary, ai_text=None):
    sl = summary['sleep']
    aw = summary['away']
    cr = summary['cry']
    ca = summary['care']
    tb = summary['time_budget']
    lines = [
        f"**📅 日期**：{summary['day']}（有效覆盖率 **{tb['coverage_pct']}%**）",
        f"**😴 睡眠与夜醒**：睡 **{sl['sleep_count']}** 次（共 **{sl['total_sleep_s']/3600:.1f}h**，最长连睡 **{sl['longest_sleep_s']/3600:.1f}h**），醒 **{sl['wake_count']}** 次（夜醒 **{sl['night_wake_count']}** 次）",
        f"**🍼 吃拉尿记录**：喂奶 **{ca['feed_count']}** 次（共 **{ca['feed_ml_total']} ml**）｜尿湿 **{ca['diaper_wet_count']}** 次｜大便 **{ca['diaper_dirty_count']}** 次",
        f"**😭 哭闹与离开**：哭闹 **{cr['cry_count']}** 次（共 {int(cr['total_cry_s'])}s）｜离开 **{aw['away_count']}** 次（共 {round(aw['total_away_s']/60, 1)} 分钟）",
    ]
    cg = summary.get('caregivers', {}).get('by_person') or {}
    if cg:
        parts = [f"{name} {v['visit_count']}次/{round(v['total_duration_s']/60)}分" for name, v in cg.items()]
        lines.append('**👨‍👩‍👧 家人陪护**：' + ' ｜ '.join(parts))
    lines.append(
        f"**⏱ 占比闭合 100%**：睡眠 {tb['sleep_pct']}% · 清醒 {tb['awake_pct']}% · "
        f"离开 {tb['away_pct']}% · 待确认 {tb['unknown_pct']}% · 离线 {tb['offline_pct']}%"
    )
    if ai_text:
        lines.append('---\n**✨ AI 成长复盘（DeepSeek）**\n' + ai_text.strip())
    return '\n'.join(lines)


def run_daily_digest(data_root, *, day_str=None, alerts_cfg_path='/etc/babycare/alerts.json',
                     cloud_cfg_path='/etc/babycare/cloud-ai.json', dry_run=False,
                     bot=None, cloud_client=None):
    day = day_str or today_str()
    acfg = load_alerts_config(alerts_cfg_path)

    # Check destination channel BEFORE calling Cloud AI so unconfigured digest never wastes API tokens!
    sender = bot
    if not dry_run:
        if not acfg.get('digest_enabled', True):
            return {'ok': True, 'day': day, 'send_result': {'ok': True, 'status': 'digest_disabled'}}
        if sender is None:
            d_hook = (acfg.get('digest_feishu_webhook') or '').strip()
            d_sec = (acfg.get('digest_feishu_secret') or '').strip()
            if not d_hook and acfg.get('digest_fallback_to_alerts', False):
                d_hook = (acfg.get('feishu_webhook') or '').strip()
                d_sec = (acfg.get('feishu_secret') or '').strip()
            sender = FeishuWebhookBot(d_hook, d_sec)
        if not sender.configured:
            return {
                'ok': True, 'day': day,
                'send_result': {'ok': False, 'status': 'digest_channel_unconfigured'},
                'note': '日报专属 Webhook 未配置（已与实时报警隔离，未触发云端模型扣费；请在 alerts.json 填写 digest_feishu_webhook 或将 digest_fallback_to_alerts 设为 true）',
            }

    db_path = os.path.join(data_root, 'babycare.sqlite')
    logs_dir = os.path.join(data_root, 'logs')
    db = intervals.connect(db_path)
    try:
        summary = summarize_day(db, day)
        persist_daily_summary(db, summary)

        # Reuse existing today AI report if already generated, else call Cloud AI
        eid = f'daily-report-{day}'
        row = db.execute(
            'SELECT summary FROM vlm_reviews WHERE event_id=? AND status="ok" ORDER BY created_ts DESC LIMIT 1',
            (eid,)
        ).fetchone()
        ai_text = row[0] if row else None
        if not ai_text:
            cli = cloud_client or CloudAIClient(load_cloud_ai_config(cloud_cfg_path))
            if cli.enabled:
                from datetime import datetime, timedelta
                end_dt = datetime.strptime(day, '%Y-%m-%d')
                start_day = (end_dt - timedelta(days=6)).strftime('%Y-%m-%d')
                trend = {'days': summarize_range(db, start_day, day)}
                res = cli.generate_daily_report(db, summary, trend=trend, log_dir=logs_dir)
                if res.get('ok'):
                    ai_text = res.get('summary')
    finally:
        db.close()

    md = format_digest_markdown(summary, ai_text=ai_text)
    title = f'🍼 Babycare 每日成长与陪护日报（{day}）'
    if dry_run:
        return {'ok': True, 'dry_run': True, 'title': title, 'markdown': md}

    lan_url = resolve_lan_portal_url(acfg.get('lan_portal_url', ''))
    send_res = sender.send_card(title, md, severity='info', lan_url=lan_url)
    return {'ok': bool(send_res.get('ok')), 'day': day, 'send_result': send_res}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', default='/mnt/babycare-data/babycare/gate-clips')
    p.add_argument('--day', default=None)
    p.add_argument('--alerts-config', default='/etc/babycare/alerts.json')
    p.add_argument('--cloud-config', default='/etc/babycare/cloud-ai.json')
    p.add_argument('--dry-run', action='store_true')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(levelname)s %(message)s')
    res = run_daily_digest(a.data_root, day_str=a.day, alerts_cfg_path=a.alerts_config,
                           cloud_cfg_path=a.cloud_config, dry_run=a.dry_run)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
