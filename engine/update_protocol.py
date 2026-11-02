"""Small signed update protocol. This is not an implementation of the full TUF spec."""
import hashlib
import json
import re
import stat
import zipfile
from typing import Literal
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

PROGRAMS = ('inkrealm.exe', 'inkrealm-engine.exe')
MAX_PACKAGE = 2_000_000_000
HEX = r'^[0-9a-f]{64}$'


class UpdateError(ValueError): pass


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class FileEntry(StrictModel):
    size: StrictInt = Field(ge=2, le=MAX_PACKAGE)
    sha256: StrictStr = Field(pattern=HEX)


class Manifest(StrictModel):
    protocol: Literal['inkrealm-update-1']
    sequence: StrictInt = Field(ge=1)
    release_id: StrictStr = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    version: StrictStr = Field(pattern=r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$', max_length=50)
    channel: Literal['stable', 'preview']
    platform: Literal['windows-x86_64']
    package_kind: Literal['portable']
    size: StrictInt = Field(ge=1, le=MAX_PACKAGE)
    sha256: StrictStr = Field(pattern=HEX)
    files: dict[StrictStr, FileEntry]
    published_at: StrictInt = Field(ge=1)
    expires_at: StrictInt = Field(ge=1)
    min_updater: StrictInt = Field(ge=1)
    engine_protocol: StrictInt = Field(ge=1)
    data_schema_min: StrictInt = Field(ge=1)
    data_schema_max: StrictInt = Field(ge=1)
    notes: StrictStr = Field(min_length=1, max_length=12000)


class TrustPolicy(StrictModel):
    protocol: Literal['inkrealm-trust-1']
    sequence: StrictInt = Field(ge=1)
    published_at: StrictInt = Field(ge=1)
    expires_at: StrictInt = Field(ge=1)
    keys: dict[StrictStr, StrictStr]
    revoked: list[StrictStr] = Field(default_factory=list,max_length=100)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def sha256_file(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def verify_envelope(envelope, keys, threshold=1):
    if (not isinstance(envelope,dict) or set(envelope)!={'signed','signatures'} or not isinstance(envelope['signed'],dict)
            or not isinstance(envelope['signatures'],dict) or len(envelope['signatures'])>16 or threshold<1):
        raise UpdateError('更新签名格式无效。')
    data=canonical(envelope['signed']); valid=set()
    for key_id, signature in envelope['signatures'].items():
        if key_id not in keys:continue
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys[key_id])).verify(bytes.fromhex(signature),data)
            valid.add(key_id)
        except (InvalidSignature,ValueError,TypeError):continue
    if len(valid)<threshold:raise UpdateError('无法确认更新发布者，已停止更新。')
    return envelope['signed']


def verify_policy(envelope, roots, now, *, minimum_sequence=0, threshold=1):
    try:policy=TrustPolicy.model_validate(verify_envelope(envelope,roots,threshold))
    except ValueError as exc:raise UpdateError('更新信任记录无效。') from exc
    if (policy.sequence<minimum_sequence or policy.published_at>now or policy.expires_at<=now
            or policy.expires_at<=policy.published_at or len(policy.keys)>16 or not policy.keys):
        raise UpdateError('更新信任记录已过期或发生回放，请使用官方完整包恢复。')
    for key_id, value in policy.keys.items():
        if not re.fullmatch('[a-zA-Z0-9_-]{1,64}',key_id) or not re.fullmatch(HEX,value):raise UpdateError('发布公钥无效。')
    return policy


def verify_manifest(envelope, policy, now, *, channel, current_version, minimum_sequence=0,
                    updater_version=1, engine_protocol=1, data_schema=1, installing=True):
    keys={key:value for key,value in policy.keys.items() if key not in policy.revoked}
    try:value=Manifest.model_validate(verify_envelope(envelope,keys))
    except ValueError as exc:raise UpdateError('更新清单或签名无效。') from exc
    if (set(value.files)!=set(PROGRAMS) or value.channel!=channel or value.sequence<minimum_sequence
            or value.published_at>now or value.expires_at<=now or value.expires_at<=value.published_at
            or value.expires_at>policy.expires_at or value.min_updater>updater_version
            or value.engine_protocol!=engine_protocol or value.data_schema_min!=data_schema or value.data_schema_max!=data_schema):
        raise UpdateError('更新已过期、被回放或与当前资料格式不兼容，未安装。')
    if installing and tuple(map(int,value.version.split('.')))<=tuple(map(int,current_version.split('.'))):
        raise UpdateError('不能安装相同或更旧的版本。')
    if sum(item.size for item in value.files.values())>MAX_PACKAGE:raise UpdateError('更新解压体积过大。')
    return value


def validate_archive(path, manifest):
    if path.stat().st_size!=manifest.size or sha256_file(path)!=manifest.sha256:
        raise UpdateError('下载内容不完整或已损坏。')
    try:
        with zipfile.ZipFile(path) as archive:
            entries=archive.infolist()
            if len(entries)!=len(PROGRAMS) or {entry.filename for entry in entries}!=set(PROGRAMS):
                raise UpdateError('更新包包含未允许的文件。')
            for info in entries:
                expected=manifest.files[info.filename]
                if (info.is_dir() or info.flag_bits&1 or stat.S_ISLNK(info.external_attr>>16)
                        or info.file_size!=expected.size or info.file_size>MAX_PACKAGE):
                    raise UpdateError('更新包条目无效。')
                digest=hashlib.sha256();size=0
                with archive.open(info) as stream:
                    while chunk:=stream.read(1024*1024):
                        if size==0 and not chunk.startswith(b'MZ'):raise UpdateError('程序文件格式无效。')
                        size+=len(chunk)
                        if size>expected.size:raise UpdateError('程序文件超过清单体积。')
                        digest.update(chunk)
                if size!=expected.size or digest.hexdigest()!=expected.sha256:raise UpdateError('程序内容与签名清单不符。')
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise UpdateError('更新包无法读取，未安装。') from exc
    return True
