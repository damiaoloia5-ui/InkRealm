"""Explicit cloud configuration; no default secrets or production fallback."""
from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    directory: Path
    encryption_key: bytes = field(repr=False)
    environment: str = 'development'
    public_origin: str = 'http://127.0.0.1:14800'

    def __post_init__(self):
        if self.environment not in ('development', 'test', 'production'):
            raise ValueError('云服务环境名称无效。')
        if not isinstance(self.encryption_key, bytes) or len(self.encryption_key) != 32:
            raise ValueError('云服务必须配置独立的 32 字节加密密钥。')
        if not self.directory.is_absolute():
            raise ValueError('云服务数据目录必须是绝对路径。')
        parts = urlsplit(self.public_origin)
        if (parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/')
                or not parts.hostname or parts.scheme not in ('http', 'https')):
            raise ValueError('云服务公开地址格式无效。')
        if self.environment == 'production' and parts.scheme != 'https':
            raise ValueError('正式环境必须使用 HTTPS 公开地址。')
        if parts.scheme == 'http' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('非本机服务必须使用 HTTPS。')

    @classmethod
    def from_environment(cls):
        # Never generate a replacement key on restart or silently create a test environment.
        required = ['INKREALM_CLOUD_DATA', 'INKREALM_CLOUD_KEY_FILE', 'INKREALM_CLOUD_ENV', 'INKREALM_CLOUD_ORIGIN']
        if any(not os.environ.get(name) for name in required):
            raise ValueError('缺少云服务环境配置，请参照部署说明。')
        directory = Path(os.environ[required[0]])
        key_path = Path(os.environ[required[1]])
        if not key_path.is_absolute() or key_path.resolve().is_relative_to(directory.resolve()):
            raise ValueError('云服务密钥文件必须使用绝对路径并与数据目录分开。')
        return cls(directory, key_path.read_bytes(), os.environ[required[2]], os.environ[required[3]])
