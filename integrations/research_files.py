"""Bounded local TXT/EPUB/exchange import. Never extracts ZIPs or follows links."""
import base64
from dataclasses import asdict
from datetime import datetime, timezone
from html.parser import HTMLParser
from hashlib import sha256
import io
import json
from pathlib import PurePosixPath
import re
import stat
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile

from integrations.novel_source import BookManifest, ChapterRef, ChapterText, text_hash, validate_manifest, verify_delivery
from integrations.opennovel import encoded

MAX_FILE = 16 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_CHAPTERS = 10000


def fail(message):
    raise ValueError(message)


def path_name(name):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name or '\x00' in name:
        fail('压缩包包含无效路径。')
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or str(path) != name.rstrip('/'):
        fail('压缩包路径必须是规范的相对路径。')
    return str(path)


def archive(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        items = z.infolist()
        if not items or len(items) > 20000 or sum(i.file_size for i in items) > MAX_EXPANDED:
            fail('压缩包展开后超过 64 MiB 或条目过多。')
        names = set()
        for item in items:
            name = path_name(item.orig_filename)
            if name in names or item.flag_bits & 1 or stat.S_ISLNK(item.external_attr >> 16):
                fail('压缩包含重复路径、加密文件或符号链接。')
            names.add(name)
            if item.file_size > MAX_FILE or item.file_size > max(item.compress_size * 300, 1024 * 1024):
                fail('单个文件或压缩比超过导入上限。')
        # Reading every member validates CRC, including unused metadata. No extraction.
        return {i.filename: z.read(i) for i in items if not i.is_dir()}
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
        raise ValueError('压缩包损坏或压缩格式不支持。') from exc


def decode(data, encoding='utf-8-sig'):
    if encoding not in ('utf-8-sig', 'utf-16', 'gb18030'): fail('请选择 UTF-8、UTF-16 或 GB18030。')
    try:
        text = data.decode(encoding, errors='strict')
        text.encode('utf-8', errors='strict')
    except UnicodeError as exc:
        raise ValueError('文字编码不匹配，请选择实际编码后重试；未丢弃乱码。') from exc
    if '\x00' in text: fail('文本含 NUL，可能不是指定编码的文字文件。')
    return text


def txt_chapters(data, encoding):
    original = decode(data, encoding)
    # Conservative heading recognition, with retained unmapped preface as a chapter.
    headings = list(re.finditer(r'(?m)^[ \t\u3000]*(?:第[零〇一二三四五六七八九十百千万两\d]+[章回节卷]|Chapter\s+\d+)[^\r\n]{0,150}\r?$', original, re.I))
    ranges = []
    if not headings:
        ranges = [('未识别章节的全文', 0, len(original))]
    else:
        if original[:headings[0].start()].strip(): ranges.append(('正文前材料（请核对）', 0, headings[0].start()))
        for index, heading in enumerate(headings):
            start = heading.end()
            if start < len(original) and original[start] == '\n': start += 1
            end = headings[index + 1].start() if index + 1 < len(headings) else len(original)
            ranges.append((heading.group().strip(), start, end))
    chapters, mapping, missing = [], [], []
    for ordinal, (title, start, end) in enumerate(ranges, 1):
        text = original[start:end]
        if not text.strip():
            missing.append({'ordinal': ordinal, 'title': title, 'reason': '空正文'})
            continue
        key = 'txt-' + str(ordinal)
        chapters.append({'chapter_id': key, 'ordinal': ordinal, 'title': title, 'text': text})
        mapping.append({'chapter_id': key, 'file': 'original', 'start': start, 'end': end,
                        'algorithm': 'decoded_unicode_codepoints_identity'})
    return chapters, {'mapping': mapping, 'missing': missing, 'heading_detection': 'conservative_v1',
                      'encoding': encoding, 'warning': '自动分章须人工核对；原章节 ID、总数和全书完整性未知。'}


def xml(data):
    try:
        decoded = data.decode('utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
        if re.search(r'<!\s*(?:DOCTYPE|ENTITY)', decoded, re.I): fail('不接受含 DTD 或实体声明的 XML。')
        return ET.fromstring(decoded)
    except (ET.ParseError, UnicodeError) as exc: raise ValueError('EPUB XML 结构或编码无效。') from exc


class BodyText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []; self.suppressed = []; self.mapping = []; self.offset = 0
        self.raw = ''

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'head', 'iframe', 'object', 'svg', 'noscript'):
            self.suppressed.append(tag)
        if not self.suppressed and tag in ('p', 'div', 'br', 'h1', 'h2', 'li', 'section'):
            self.parts.append('\n'); self.offset += 1

    def handle_endtag(self, tag):
        if tag in self.suppressed:
            self.suppressed = self.suppressed[:self.suppressed.index(tag)]

    def handle_data(self, text):
        if not self.suppressed:
            line, column = self.getpos()
            self.mapping.append({'start': self.offset, 'end': self.offset + len(text), 'html_line': line, 'html_column': column})
            self.parts.append(text); self.offset += len(text)


def epub_chapters(files):
    if files.get('mimetype') != b'application/epub+zip': fail('缺少有效 EPUB mimetype。')
    if 'META-INF/encryption.xml' in files: fail('不读取加密 EPUB；请使用已授权的明文导出。')
    root = xml(files.get('META-INF/container.xml', b''))
    roots = [e.attrib.get('full-path') for e in root.iter() if e.tag.split('}')[-1] == 'rootfile']
    if len(roots) != 1: fail('EPUB 须包含唯一内容包。')
    opf = path_name(roots[0]); package = xml(files.get(opf, b''))
    manifest = {}; order = []
    for node in package.iter():
        tag = node.tag.split('}')[-1]
        if tag == 'item':
            key = node.attrib.get('id'); href = node.attrib.get('href', '')
            if not key or key in manifest: fail('EPUB 清单 ID 重复或缺失。')
            url = urlsplit(href)
            if url.scheme or url.netloc or url.query: fail('EPUB 正文只允许包内相对路径。')
            local = path_name(unquote(url.path))
            manifest[key] = (path_name(str(PurePosixPath(opf).parent / local)), node.attrib.get('media-type'))
        if tag == 'itemref': order.append(node.attrib.get('idref'))
    if not order or len(order) != len(set(order)): fail('EPUB 书脊为空或重复。')
    chapters, mapping = [], []
    for ordinal, key in enumerate(order, 1):
        if key not in manifest: fail('EPUB 书脊引用不存在。')
        filename, media = manifest[key]
        if media not in ('application/xhtml+xml', 'text/html') or filename not in files:
            fail('EPUB 书脊正文缺失或不是文字章节。')
        html = decode(files[filename]); parser = BodyText(); parser.feed(html); parser.close()
        text = ''.join(parser.parts)
        if not text.strip(): fail('EPUB 书脊包含空正文，请核对导出内容。')
        chapter_id = 'epub-' + text_hash(key)[:24]
        title_match = re.search(r'<h[12][^>]*>(.*?)</h[12]>', html, re.I | re.S)
        title = re.sub('<[^>]+>', '', title_match.group(1)).strip() if title_match else filename
        chapters.append({'chapter_id': chapter_id, 'ordinal': ordinal, 'title': title or filename, 'text': text})
        mapping.append({'chapter_id': chapter_id, 'file': filename, 'algorithm': 'htmlparser_data_positions_v1', 'segments': parser.mapping})
    return chapters, {'mapping': mapping, 'missing': [], 'order': 'epub_spine',
                      'warning': 'EPUB 文件内书脊读完不等于原作全书完整；未执行脚本或读取外部资源。'}


def exchange(files):
    try: value = json.loads(decode(files['manifest.json']))
    except (KeyError, ValueError, TypeError, RecursionError) as exc: raise ValueError('交接包须含有效 manifest.json。') from exc
    if not isinstance(value, dict) or value.get('protocol') != 'inkrealm-source-v1': fail('交接协议不兼容，需 inkrealm-source-v1。')
    required = ('platform_id', 'book_id', 'title', 'author', 'source_url', 'snapshot_id', 'exported_at', 'chapters', 'catalog_complete', 'published_chapter_count', 'publication_status', 'analysis_allowed', 'remote_processing_allowed', 'missing')
    if any(k not in value for k in required): fail('交接清单缺少身份、覆盖、时间或权限字段。')
    for k in ('platform_id', 'book_id', 'title', 'source_url', 'snapshot_id'):
        if not isinstance(value[k], str) or not 1 <= len(value[k]) <= 4000: fail('交接身份字段无效。')
    if not isinstance(value['author'], str) or len(value['author']) > 4000: fail('作者字段无效。')
    try:
        if datetime.fromisoformat(value['exported_at']).utcoffset() is None: fail('导出时间须含时区。')
    except (TypeError, ValueError) as exc: raise ValueError('导出时间无效。') from exc
    if not isinstance(value['chapters'], list) or not 1 <= len(value['chapters']) <= MAX_CHAPTERS: fail('交接章节数量无效。')
    if not isinstance(value['missing'], list) or len(value['missing']) > MAX_CHAPTERS: fail('缺章说明无效。')
    for flag in ('analysis_allowed', 'remote_processing_allowed', 'catalog_complete'):
        if type(value[flag]) is not bool: fail('权限与覆盖字段必须是布尔值。')
    chapters = []; seen_files = set()
    for c in value['chapters']:
        if not isinstance(c, dict) or any(k not in c for k in ('chapter_id', 'ordinal', 'title', 'sha256')): fail('章节清单字段缺失。')
        if 'text' in c and 'file' in c: fail('同一章节只能提供正文或文件之一。')
        if 'file' in c:
            name = path_name(c['file'])
            if name in seen_files or name not in files: fail('正文文件重复或缺失。')
            seen_files.add(name); text = decode(files[name])
        else: text = c.get('text')
        if not isinstance(text, str) or not text.strip() or text_hash(text) != c['sha256']: fail('章节为空或 SHA-256 不匹配。')
        chapters.append({k: c[k] for k in ('chapter_id', 'ordinal', 'title')} | {'text': text})
    return chapters, value


def snapshot(data, filename, *, title, author='', source_key='', encoding='utf-8-sig', analysis_allowed=False, remote_processing_allowed=False):
    if not data or len(data) > MAX_FILE: fail('请选择不超过 16 MiB 的非空资料文件。')
    if remote_processing_allowed and not analysis_allowed: fail('远端处理须先允许研究。')
    suffix = PurePosixPath(filename).suffix.lower(); metadata = {}
    if suffix == '.txt': chapters, provenance = txt_chapters(data, encoding)
    elif suffix == '.epub': chapters, provenance = epub_chapters(archive(data))
    elif suffix in ('.zip', '.json'):
        chapters, metadata = exchange(archive(data) if suffix == '.zip' else {'manifest.json': data})
        provenance = {'missing': metadata['missing'], 'upstream_snapshot_id': metadata['snapshot_id'], 'exported_at': metadata['exported_at']}
        analysis_allowed = analysis_allowed and metadata['analysis_allowed'] is True
        remote_processing_allowed = remote_processing_allowed and metadata['remote_processing_allowed'] is True and analysis_allowed
    else: fail('仅支持 TXT、EPUB、JSON 清单或 ZIP 交接包。')
    if not chapters or len(chapters) > MAX_CHAPTERS: fail('没有可分析正文或超过一万章上限。')
    for c in chapters:
        if not isinstance(c['title'], str) or not c['title'].strip() or len(c['title']) > 4000: fail('章节标题无效。')
        if type(c['ordinal']) is not int or c['ordinal'] < 1: fail('章节顺序必须是正整数。')
    identity = metadata.get('book_id') or source_key or sha256(data).hexdigest()
    raw = {'adapter_version': 'local-files-v1', 'book': {'title': metadata.get('title') or title, 'author': metadata.get('author', author)},
        'original': {'filename': filename, 'base64': base64.b64encode(data).decode(), 'sha256': sha256(data).hexdigest()},
        'chapters': [{'chapter_id': c['chapter_id'], 'position': c['ordinal'] - 1, 'title': c['title'], 'paragraphs': encoded([c['text']])} for c in chapters],
        'source_metadata': metadata, 'conversion': json.loads(encoded(provenance)), 'analysis_allowed': analysis_allowed, 'remote_processing_allowed': remote_processing_allowed}
    key = text_hash(encoded(raw)); count = metadata.get('published_chapter_count')
    manifest = BookManifest(source_id='local-file', platform_id=metadata.get('platform_id', 'unknown'), book_id=identity,
        snapshot_id=key, title=raw['book']['title'], author_id='name-sha256:' + text_hash(raw['book']['author']) if raw['book']['author'] else 'unknown',
        source_url=metadata.get('source_url', 'local:unknown'), captured_at=datetime.now(timezone.utc),
        publication_status=metadata.get('publication_status', 'unknown'), catalog_complete=metadata.get('catalog_complete', False),
        published_chapter_count=count, analysis_allowed=analysis_allowed, remote_processing_allowed=remote_processing_allowed,
        chapters=tuple(ChapterRef(c['chapter_id'], c['ordinal'], c['title'], text_hash(c['text'])) for c in chapters))
    validate_manifest(manifest)
    if manifest.catalog_complete and (provenance['missing'] or [c.ordinal for c in manifest.chapters] != list(range(1, count + 1))):
        fail('宣称完整的目录不能含缺章或顺序缺口。')
    texts = {c['chapter_id']: ChapterText(manifest.source_id, manifest.platform_id, identity, key, c['chapter_id'], c['text']) for c in chapters}
    provenance.update(saved_chapters=len(chapters), declared_catalog_count=count, missing_from_saved_count=count - len(chapters) if count is not None else None,
                      permissions='caller_declaration_intersect_exchange', raw_snapshot_sha256=key)
    result = {'manifest': asdict(manifest) | {'captured_at': manifest.captured_at.isoformat()}, 'raw': raw, 'provenance': provenance,
        'coverage': verify_delivery(manifest, texts) if analysis_allowed else 'analysis_not_authorized'}
    if len(encoded(result).encode('utf-8')) > 128 * 1024 * 1024: fail('导入快照超过 128 MiB 上限。')
    return result
