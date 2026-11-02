"""Authenticated, route-specific limits on actual bytes before JSON parsing."""
import io
import re

from starlette.responses import JSONResponse

from integrations.research_files import MAX_FILE


DEFAULT_BODY_LIMIT = 2_000_000
_PROJECT = r'/workspace/studio/projects/[^/]+'
# JSON envelopes need room for metadata as well as Base64 file contents.
_FILE_ROUTES = (
    (re.compile(_PROJECT + r'/research/files(?:/preview)?'), ((MAX_FILE + 2) // 3) * 4 + 65536),
    (re.compile(_PROJECT + r'/workshop/unit-import/(?:preview|save)'), 3_000_000),
    (re.compile(_PROJECT + r'/workshop/exchange/(?:preview|import)'), 25_000_000),
    (re.compile(_PROJECT + r'/workshop/atlas/image'), 3_000_000),
    (re.compile(_PROJECT + r'/workshop/atlas/(?:preview|save|export)'), 17_000_000),
    (re.compile(r'/storage/exports'), 25_000_000),
)


def body_limit(scope):
    if scope['method'] == 'POST':
        for pattern, limit in _FILE_ROUTES:
            if pattern.fullmatch(scope['path']):
                return limit
    return DEFAULT_BODY_LIMIT


class RequestBodyLimitMiddleware:
    """Install inside the session boundary so unauthorized uploads are not read.

    Buffer only bounded bytes in memory, never a plaintext temporary file. The
    unlocked child shares the checked size to avoid buffering the same body twice.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        limit = body_limit(scope)
        headers = [value for key, value in scope['headers'] if key.lower() == b'content-length']
        if (len(headers) > 1 or headers and
                (not headers[0].isdigit() or len(headers[0]) > 10 or int(headers[0]) > limit)):
            return await self.reject(scope, receive, send)
        checked = scope.get('inkrealm.checked_body')
        if checked is not None and checked[:2] == (scope['method'], scope['path']) and checked[2] <= limit:
            return await self.app(scope, receive, send)

        with io.BytesIO() as buffer:
            size = 0
            while True:
                message = await receive()
                if message['type'] == 'http.disconnect':
                    # Outer HTTP middleware still needs a response to unwind its
                    # active-command guard even when the client has gone away.
                    return await JSONResponse({'detail': '文件传输已中断，请重新选择文件。'},
                                              status_code=400)(scope, receive, send)
                chunk = message.get('body', b'')
                size += len(chunk)
                if size > limit:
                    return await self.reject(scope, receive, send)
                buffer.write(chunk)
                if not message.get('more_body', False):
                    break
            body = buffer.getvalue()
        scope['inkrealm.checked_body'] = (scope['method'], scope['path'], size)

        async def replay():
            nonlocal body
            if body is not None:
                message = {'type': 'http.request', 'body': body, 'more_body': False}
                body = None
                return message
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def reject(scope, receive, send):
        await JSONResponse({'detail': '内容超过此操作的大小上限，请缩小文件或分开处理。'},
                           status_code=413)(scope, receive, send)
