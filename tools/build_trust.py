"""Validate and stage public trust anchors for embedding; never handles private keys."""
import json
from pathlib import Path
import re


def resource(source, target):
    if source is None:return []
    value=json.loads(Path(source).read_text('utf-8'))
    if (set(value)!={'keys','threshold'} or not isinstance(value['keys'],dict)
            or type(value['threshold']) is not int or not 1<=value['threshold']<=len(value['keys'])<=16
            or any(not re.fullmatch('[a-zA-Z0-9_-]{1,64}',key) or not isinstance(public,str)
                   or not re.fullmatch('[0-9a-f]{64}',public) for key,public in value['keys'].items())):
        raise ValueError('只允许根公钥和签名门槛，不接受私钥或其他配置。')
    target.mkdir(parents=True,exist_ok=True)
    path=target/'update-trust.json'
    path.write_text(json.dumps(value,sort_keys=True),'utf-8')
    return ['--add-data',str(path)+';.']
