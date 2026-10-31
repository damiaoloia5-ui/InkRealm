"""Explicit, separately billed DeepSeek connection; fixed official endpoints only."""
import json
import re

import httpx

from engine.subscription import AuthFailure

BASE_URL='https://api.deepseek.com'
ADAPTER_PROFILE='deepseek-responses-text-v1'
# Only documented Responses models. A model must also be returned by this account.
RESPONSES_MODELS=frozenset({'deepseek-flash','deepseek-v4-pro'})


def validate_api_key(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,512}',value):
        raise AuthFailure('API 密钥格式无效，请核对后重新输入。')
    return value


class DeepSeekProvider:
    def __init__(self,*,transport=None):self.transport=transport

    def list_models(self,credential):
        key=validate_api_key(credential.get('access_token'))
        try:
            with httpx.Client(timeout=20,follow_redirects=False,transport=self.transport) as client:
                with client.stream('GET',BASE_URL+'/models',headers={'Authorization':'Bearer '+key}) as response:
                    if response.status_code!=200:raise ValueError()
                    raw=bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw)>256000:raise ValueError()
            data=json.loads(raw)
            if not isinstance(data,dict) or not isinstance(data.get('data'),list) or len(data['data'])>500:raise ValueError()
            models=[]
            for item in data['data']:
                if not isinstance(item,dict) or not isinstance(item.get('id'),str):raise ValueError()
                if item['id'] not in RESPONSES_MODELS:continue
                name=item.get('name',item['id'])
                if not isinstance(name,str) or not 1<=len(name)<=500:raise ValueError()
                models.append({'id':item['id'],'name':name})
            return models
        except (httpx.HTTPError,ValueError,TypeError,KeyError):
            raise AuthFailure('DeepSeek 官方模型目录未能查询，请核对密钥、账户或网络。') from None
