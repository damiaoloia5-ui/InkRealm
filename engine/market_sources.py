"""Bounded anonymous reads of fixed public catalogue pages, never inferred ranks."""
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
import re
import time
import httpx
from engine.library import LibraryError

SOURCES = {
    'qidian': ('起点月票榜', 'https://www.qidian.com/rank/yuepiao/', 'qidian.com', r'/book/\d+/?$'),
    'fanqie': ('番茄排行榜', 'https://fanqienovel.com/rank', 'fanqienovel.com', r'/page/\d+/?$'),
}


class Books(HTMLParser):
    def __init__(self, base, host, pattern):
        super().__init__(convert_charrefs=True)
        self.base, self.host, self.pattern = base, host, pattern
        self.link = None
        self.parts = []
        self.entries = {}
        self.unreadable = 0
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'): self.skip += 1
        if tag == 'a' and not self.skip:
            self.link = None; self.parts = []
            href = dict(attrs).get('href', '')
            if not href: return
            url = urljoin(self.base, href)
            parsed = urlsplit(url)
            if (parsed.scheme == 'https' and not parsed.username and not parsed.password
                    and parsed.hostname in (self.host, 'www.' + self.host, 'book.' + self.host)
                    and re.fullmatch(self.pattern, parsed.path)):
                self.link = url.split('?')[0].split('#')[0]

    def handle_data(self, data):
        if self.link and not self.skip: self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ('script', 'style'): self.skip = max(0, self.skip - 1)
        if tag == 'a':
            title = ' '.join(''.join(self.parts).split())
            unreadable = any(0xE000 <= ord(char) <= 0xF8FF or 0xF0000 <= ord(char) <= 0x10FFFD for char in title)
            if self.link and unreadable: self.unreadable += 1
            if self.link and not unreadable and 1 <= len(title) <= 100 and len(self.entries) < 100:
                self.entries.setdefault(self.link, title)
            self.link = None; self.parts = []


def fetch_books(source, *, transport=None):
    if source not in SOURCES: raise LibraryError('请从已支持的公开来源中选择。')
    label, url, host, pattern = SOURCES[source]
    try:
        deadline = time.monotonic() + 20
        with httpx.Client(timeout=httpx.Timeout(12), follow_redirects=False, transport=transport) as client:
            with client.stream('GET', url, headers={'User-Agent': 'InkRealm/0.3 (public catalogue reader)', 'Accept': 'text/html'}) as response:
                if response.status_code != 200 or 'text/html' not in response.headers.get('content-type', ''):
                    raise LibraryError('公开页面暂不能直接读取。可打开原网站，粘贴并核对榜单；未尝试登录或绕过限制。')
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if time.monotonic() > deadline: raise LibraryError('公开来源读取超时，请稍后重试或手动录入。')
                    raw.extend(chunk)
                    if len(raw) > 2 * 1024 * 1024: raise LibraryError('网页过大，已停止读取。请粘贴需要的榜单范围。')
        parser = Books(url, host, pattern)
        parser.feed(raw.decode('utf-8', errors='replace'))
    except httpx.HTTPError:
        raise LibraryError('公开来源读取失败，请稍后再试，或从原网页粘贴榜单。') from None
    if not parser.entries: raise LibraryError('网页未提供可直接读取的完整书名，可能使用特殊字体或需要浏览器加载。请在原网站核对并粘贴榜单。')
    return {'source': label, 'url': url, 'fetched_at': datetime.now(timezone.utc).isoformat(),
            'unreadable_titles': parser.unreadable,
            'coverage': 'page_links_unranked', 'entries': [{'title': title, 'url': link} for link, title in parser.entries.items()]}
