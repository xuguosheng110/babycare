#!/usr/bin/python3
import json,os,pathlib,sys,shutil
os.umask(0o077)
h=pathlib.Path.home()
c=json.loads((h/'.config/babycare-claude/provider.json').read_text())
e=dict(os.environ)
for k in list(e):
 if k.startswith(('ANTHROPIC_','CLAUDE_CODE_')): e.pop(k)
e.update(ANTHROPIC_API_KEY=c['api_key'],ANTHROPIC_BASE_URL=c['base_url'],ANTHROPIC_MODEL=c['model'],ANTHROPIC_DEFAULT_OPUS_MODEL=c['model'],ANTHROPIC_DEFAULT_SONNET_MODEL=c['model'],ANTHROPIC_DEFAULT_HAIKU_MODEL=c['model'],CLAUDE_CODE_SUBAGENT_MODEL=c['model'],CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',DISABLE_TELEMETRY='1',DISABLE_ERROR_REPORTING='1',DISABLE_AUTOUPDATER='1',CLAUDE_CONFIG_DIR=str(h/'.config/babycare-claude/client'),CLAUDE_CODE_MAX_OUTPUT_TOKENS='32000',MAX_THINKING_TOKENS='2048')
legacy=h/'.local/share/babycare-claude/2.1.293/claude'
b=c.get('claude_binary') or (str(legacy) if legacy.is_file() else shutil.which('claude'))
if not b or not pathlib.Path(b).is_absolute() or not os.access(b, os.X_OK):
 raise SystemExit('Claude Code executable unavailable; configure claude_binary')
os.execve(b,[b,*sys.argv[1:]],e)
