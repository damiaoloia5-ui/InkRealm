"""Opt-in, two short real requests. Key comes from stdin and is never saved.

Run only with explicit approval for real API usage. Uses the production adapter.
"""
import asyncio
import json
import re
import sys
import time
import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from engine.deepseek_provider import DeepSeekProvider, validate_api_key
from engine.deepseek_adapter import DeepSeekRequest, DeepSeekTextAdapter
from engine.model_adapter import TextRequest


async def main():
    key = validate_api_key(getpass.getpass('DeepSeek key (hidden): ') if '--key-prompt' in sys.argv else json.loads(sys.stdin.readline())['api_key'])
    report = {'real_service': True, 'provider': 'deepseek', 'requests': [], 'key_saved': False}
    print('Checking official model directory...', flush=True)
    # Keep provider error payloads and credentials out of output.
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        response = client.get('https://api.deepseek.com/models', headers={'Authorization': 'Bearer ' + key})
        report['model_directory_http_status'] = response.status_code
    print(json.dumps({'model_directory_http_status': response.status_code}), flush=True)
    if response.status_code != 200:
        print(json.dumps(report, ensure_ascii=False)); return
    try:
        models = DeepSeekProvider().list_models({'access_token': key})
    except Exception:
        report['model_directory_error'] = 'model_discovery_failed'
        print(json.dumps(report, ensure_ascii=False)); return
    ids = [item['id'] for item in models]
    report['supported_models'] = ids
    if not ids:
        print(json.dumps(report, ensure_ascii=False)); return
    model = 'deepseek-flash' if 'deepseek-flash' in ids else ids[0]
    prompts = [
        ('connection', '只回复：墨境连接测试完成。', 64),
        ('title', '为以下虚构小说起一个中文书名，只输出书名。主角被逐出家门，却必须救回陷害自己的人才能查清父亲失踪的真相。书名体现矛盾和情绪，不使用具体数字或数量，不超过二十个字。', 128),
    ]
    for name, prompt, limit in prompts:
        request = TextRequest.create({'model': model, 'input': [{'role': 'user', 'content': prompt}], 'stream': True, 'store': False})
        wire = DeepSeekRequest.from_text(request, limit)
        began = time.monotonic(); chunks = []; terminal = None
        async for event in DeepSeekTextAdapter(timeout_seconds=60).stream(wire, key):
            if event['type'] == 'delta': chunks.append(event.get('text', ''))
            else: terminal = event
        reply = ''.join(chunks).replace(key, '[redacted]')
        result = {'task': name, 'model': model, 'seconds': round(time.monotonic() - began, 2),
                  'output_limit': limit, 'output': reply,
                  'terminal': {field: (terminal or {}).get(field) for field in ('type', 'outcome', 'category', 'usage')}}
        if name == 'connection': result['expected_reply_present'] = '墨境连接测试完成' in reply
        else: result['no_numeric_characters'] = not bool(re.search(r'[0-9零〇一二三四五六七八九十百千万亿两]', reply))
        report['requests'].append(result)
        if not terminal or terminal.get('type') != 'completed': break
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as exc:
        print(json.dumps({'error_type': type(exc).__name__, 'detail': 'Real check stopped; no automatic retry.'}))
        sys.exit(1)
