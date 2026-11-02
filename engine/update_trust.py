"""Release-build trust anchors. Public keys only; empty builds cannot auto-update.

The release operator replaces this mapping in the reviewed release build, never via
an unsigned server response or an editable desktop preference. Root rotation uses
a separately distributed and verified full package; release keys can rotate under
the signed policy without changing these offline roots.
"""
ROOT_KEYS: dict[str, str] = {}
ROOT_THRESHOLD = 1
UPDATER_VERSION = 1
ENGINE_PROTOCOL = 1
DATA_SCHEMA = 1

# Only a build-time embedded resource can add roots. Environment variables and
# sibling files cannot change the publisher identity of an installed executable.
import json
from pathlib import Path
import re
import sys

if getattr(sys, 'frozen', False):
    resource = Path(sys._MEIPASS) / 'update-trust.json'
    if resource.is_file():
        value = json.loads(resource.read_bytes())
        if (set(value) != {'keys', 'threshold'} or not isinstance(value['keys'], dict)
                or type(value['threshold']) is not int or not 1 <= value['threshold'] <= len(value['keys']) <= 16
                or any(not re.fullmatch('[a-zA-Z0-9_-]{1,64}', key) or not isinstance(public, str)
                       or not re.fullmatch('[0-9a-f]{64}', public) for key, public in value['keys'].items())):
            raise ValueError('内置更新根公钥无效。')
        ROOT_KEYS = value['keys']
        ROOT_THRESHOLD = value['threshold']
