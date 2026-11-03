"""Explicit image protocols; fixed origins, single image, no URL downloads or retries."""
import base64
import io
import json
import time
import httpx
from PIL import Image
from engine.subscription import AuthFailure

IMAGE_MODELS = {
    'openai': ['gpt-image-2.5-flare', 'gpt-image-1.5'],
    'doubao': ['doubao-seedream-5-0-flash-260915', 'doubao-seedream-5-0-pro-260628'],
}
IMAGE_URLS = {'openai': 'https://api.openai.com/v1/images/generations',
              'doubao': 'https://ark.cn-beijing.volces.com/api/v3/images/generations'}


def image_model_allowed(profile, model):
    provider = profile.get('provider_id')
    return profile.get('billing_route') == str(provider) + '_api' and model in IMAGE_MODELS.get(provider, [])


class ImageFailure(Exception):
    def __init__(self, message, *, unknown=True):
        super().__init__(message)
        self.unknown = unknown


def generate_image(provider, model, prompt, key, *, transport=None):
    if model not in IMAGE_MODELS.get(provider, []): raise AuthFailure('此连接不支持所选绘图模型。')
    body = {'model': model, 'prompt': prompt}
    if provider == 'openai':
        body.update(n=1, size='1024x1536', quality='low', output_format='png')
    else:
        body.update(size='1536x2048', response_format='b64_json', output_format='png', watermark=True)
    try:
        deadline = time.monotonic() + 180
        with httpx.Client(timeout=httpx.Timeout(180, connect=15), follow_redirects=False, transport=transport) as client:
            with client.stream('POST', IMAGE_URLS[provider], headers={'Authorization': 'Bearer ' + key}, json=body) as response:
                if response.status_code != 200:
                    raise ImageFailure('绘图服务未返回图片，请核对账户、模型权限和官方账单。', unknown=response.status_code >= 500 or response.status_code == 408)
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if time.monotonic() > deadline or len(raw) + len(chunk) > 24_000_000:
                        raise ImageFailure('绘图响应超时或超过大小上限，结果未知，请先核对账单。')
                    raw.extend(chunk)
        payload = json.loads(raw)
        items = payload['data']
        if not isinstance(items, list) or len(items) != 1: raise ValueError()
        encoded = items[0]['b64_json']
        if not isinstance(encoded, str) or len(encoded) > 23_000_000: raise ValueError()
        picture = base64.b64decode(encoded, validate=True)
        if len(picture) > 18_000_000: raise ValueError()
        with Image.open(io.BytesIO(picture)) as image:
            if image.format not in ('PNG', 'JPEG') or max(image.size) > 4096 or min(image.size) < 1: raise ValueError()
            mime = 'image/png' if image.format == 'PNG' else 'image/jpeg'
            image.verify()
        usage = payload.get('usage')
        return picture, mime, usage if isinstance(usage, dict) else None
    except ImageFailure: raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError, OSError, Image.DecompressionBombError):
        raise ImageFailure('没有收到可安全保存的完整图片。结果未知，请先核对账单，不会自动重发。') from None
