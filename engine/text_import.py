"""Strict decoding with compact code-point-to-original-byte boundary mappings."""
import codecs
import base64
import struct

from engine.library import LibraryError


def decode_source(raw, encoding='utf-8', *, mapping_version=2):
    if not isinstance(raw, bytes) or len(raw) > 20 * 1024 * 1024:
        raise LibraryError('文本导入只接受不超过 20 MiB 的原始 bytes。')
    if encoding not in ('utf-8', 'utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be', 'gb18030'):
        raise LibraryError('编码不受支持；请显式选择 UTF-8、UTF-16 或 GB18030。')
    codec, bom = encoding, b''
    if encoding in ('utf-8', 'utf-8-sig'):
        codec = 'utf-8'
        if raw.startswith(codecs.BOM_UTF8):
            bom = codecs.BOM_UTF8
    elif encoding.startswith('utf-16'):
        for marker, name in ((codecs.BOM_UTF16_LE, 'utf-16-le'), (codecs.BOM_UTF16_BE, 'utf-16-be')):
            if raw.startswith(marker):
                if encoding != 'utf-16' and encoding != name:
                    raise LibraryError('声明编码与 BOM 不一致。')
                bom, codec = marker, name
                break
        if codec == 'utf-16':
            raise LibraryError('UTF-16 无 BOM 时须显式指定 LE 或 BE。')
    body = raw[len(bom):]
    try:
        decoded = body.decode(codec, errors='strict')
        if decoded.encode(codec) != body:
            raise LibraryError('编码不能逐字节往返，无法建立可靠位置映射。')
    except UnicodeError as exc:
        raise LibraryError('无法按指定编码严格解码，请检查编码；未替换错误字符。') from exc
    if '\x00' in decoded:
        raise LibraryError('文本含 NUL，可能是二进制文件或编码选择错误。')
    if mapping_version not in (1, 2):
        raise LibraryError('未知的文本位置映射版本。')
    runs, widths, checkpoints = [], bytearray(), bytearray()
    position = 0
    source_offset, i, crlf, cr, lf = len(bom), 0, 0, 0, 0
    while i < len(decoded):
        char = decoded[i]
        consumed = char
        if char == '\r':
            if decoded[i:i + 2] == '\r\n':
                consumed = '\r\n'
                crlf += 1
            else:
                cr += 1
            char = '\n'
        elif char == '\n':
            lf += 1
        width, pos = len(consumed.encode(codec)), position
        if mapping_version == 2:
            if pos % 256 == 0:
                checkpoints.extend(struct.pack('<I', source_offset))
            widths.append(width)
        elif runs and runs[-1][3] == width:
            runs[-1][1] = pos + 1
        else:
            runs.append([pos, pos + 1, source_offset, width])
        position += 1
        source_offset += width
        i += len(consumed)
    text = decoded.replace('\r\n', '\n').replace('\r', '\n')
    compact = {'mapping_widths': base64.b64encode(widths).decode('ascii'),
               'mapping_checkpoints': base64.b64encode(checkpoints).decode('ascii')} if mapping_version == 2 else {'mapping_runs': runs}
    return text, {'mapping_version': mapping_version, 'requested_encoding': encoding, 'codec': codec,
                  'bom_bytes': len(bom), 'original_bytes': len(raw), 'text_codepoints': len(text),
                  'newline_counts': {'crlf': crlf, 'cr': cr, 'lf': lf},
                  'transforms': ['strip_initial_bom', 'newlines_to_lf'],
                  **compact}


def original_byte_span(mapping, start, end):
    """Input positions are code points in normalized text, never UTF-16 units."""
    if type(start) is not int or type(end) is not int or not 0 <= start <= end <= mapping['text_codepoints']:
        raise LibraryError('文本坐标越界。')
    def boundary(position):
        if position == mapping['text_codepoints']:
            return mapping['original_bytes']
        if mapping['mapping_version'] == 2:
            # Decode one bounded block instead of the whole file-sized mapping.
            block = position // 256
            offsets = mapping['mapping_checkpoints']
            begin = block * 4
            left = begin // 3 * 4
            chunk = base64.b64decode(offsets[left:((begin + 4 + 2) // 3) * 4], validate=True)
            offset = struct.unpack_from('<I', chunk, begin % 3)[0]
            widths = mapping['mapping_widths']
            begin, end = block * 256, position
            left = begin // 3 * 4
            chunk = base64.b64decode(widths[left:((end + 2) // 3) * 4], validate=True)
            return offset + sum(chunk[begin % 3:begin % 3 + end - begin])
        for left, right, offset, width in mapping['mapping_runs']:
            if left <= position < right:
                return offset + (position - left) * width
        raise LibraryError('位置映射不完整。')
    return boundary(start), boundary(end)
