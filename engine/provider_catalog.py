"""Official text endpoints. Billing routes are explicit and never fall back."""
import json
import re

import httpx
from engine.subscription import AuthFailure


CATALOG = {
    'deepseek': dict(name='DeepSeek', base='https://api.deepseek.com', protocol='deepseek',
        docs='https://api-docs.deepseek.com/', note='使用开放平台余额；聊天会员不等于 API 额度。'),
    'openai': dict(name='OpenAI', base='https://api.openai.com/v1', protocol='chat',
        docs='https://developers.openai.com/api/docs/guides/chatgpt-api-credits',
        note='使用 API 账户额度；符合资格的订阅赠送 API credits 须先在官方账户领取。也可单独选择下方 ChatGPT 套餐登录。'),
    'anthropic': dict(name='Claude', base='https://api.anthropic.com/v1', protocol='anthropic',
        docs='https://code.claude.com/docs/en/legal-and-compliance',
        note='使用 Claude Console 额度；官方不允许第三方应用转接 Claude.ai 会员令牌。'),
    'gemini': dict(name='Google Gemini', base='https://generativelanguage.googleapis.com/v1beta/openai', protocol='chat',
        docs='https://ai.google.dev/gemini-api/docs/openai',
        note='使用 Google AI Studio 的 API 免费额度或已关联计费账户；以官方项目账单为准。'),
    'qwen': dict(name='通义千问 · 阿里云百炼', base='https://dashscope.aliyuncs.com/compatible-mode/v1', protocol='chat',
        docs='https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope',
        note='中国内地服务，使用通用 API 额度。Coding Plan 编程套餐不能直接用于此写作软件。'),
    'moonshot': dict(name='Kimi · 月之暗面', base='https://api.moonshot.cn/v1', protocol='chat',
        docs='https://www.kimi.com/help/kimi-api/api-overview',
        note='使用中国内地开放平台的 API 余额；Kimi 会员与 Kimi Code 是不同产品。'),
    'glm': dict(name='智谱 GLM', base='https://open.bigmodel.cn/api/paas/v4', protocol='chat',
        docs='https://docs.bigmodel.cn/cn/api/introduction',
        note='使用模型标准 API 的密钥和额度；个人编程套餐、团队套餐密钥不能混用。', manual=True),
    'minimax': dict(name='MiniMax', base='https://api.minimax.cn/anthropic/v1', protocol='anthropic',
        docs='https://platform.minimax.cn/docs/api-reference/text-anthropic-api', manual=True,
        note='使用开放平台通用 API 密钥与额度。本入口不转接编程套餐；请填写官方支持的文本模型名称。'),
    'doubao': dict(name='豆包 · 火山方舟', base='https://ark.cn-beijing.volces.com/api/v3', protocol='chat',
        docs='https://www.volcengine.com/docs/82379/1494384', manual=True,
        note='使用火山方舟 API 账户额度。填写已开通的模型名称或推理接入点编号；豆包聊天产品与方舟分别管理。'),
    'xai': dict(name='Grok · xAI', base='https://api.x.ai/v1', protocol='chat',
        docs='https://docs.x.ai/developers/rest-api-reference/inference/chat-completions',
        note='使用 xAI API 控制台额度；本入口不读取或转接 X、Grok 网页会员的登录令牌。'),
}


def provider_spec(provider_id):
    if provider_id not in CATALOG:
        raise AuthFailure('暂不支持此服务商，请从列表选择。')
    return CATALOG[provider_id]


def is_api_profile(profile):
    return profile.get('billing_route') in {name + '_api' for name in CATALOG}


def api_key(value):
    # Some official keys contain dots (GLM); reject whitespace and header injection.
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{8,512}', value):
        raise AuthFailure('服务商密钥格式无效，请核对后重新输入。')
    return value


def model_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,200}', value):
        raise AuthFailure('模型名称无效，请复制官方控制台中的模型名称。')
    return value


def catalog():
    return [dict(id=key, name=value['name'], docs=value['docs'], note=value['note'],
                 manual=bool(value.get('manual'))) for key, value in CATALOG.items()]


class ApiProvider:
    def __init__(self, provider_id, *, transport=None):
        self.spec = provider_spec(provider_id)
        self.transport = transport

    def list_models(self, credential):
        key = api_key(credential.get('access_token'))
        headers = {'Authorization': 'Bearer ' + key}
        if self.spec['protocol'] == 'anthropic':
            headers = {'x-api-key': key, 'anthropic-version': '2023-06-01'}
        try:
            with httpx.Client(timeout=20, follow_redirects=False, transport=self.transport) as client:
                with client.stream('GET', self.spec['base'] + '/models', headers=headers) as response:
                    if response.status_code != 200:
                        raise ValueError()
                    raw = bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 256000:
                            raise ValueError()
            data = json.loads(raw)['data']
            if not isinstance(data, list) or len(data) > 500:
                raise ValueError()
            result = []
            for item in data:
                identifier = model_id(item['id'])
                # Non-text endpoints cannot be used by this adapter.
                if any(word in identifier.lower() for word in ('embedding', 'whisper', 'tts', 'dall-e', 'image', 'moderation', 'realtime', 'transcribe')):
                    continue
                result.append({'id': identifier, 'name': identifier})
            return result
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AuthFailure):
            raise AuthFailure('官方模型列表未能读取，请检查密钥和网络，或填写官方控制台中的文本模型名称。') from None
