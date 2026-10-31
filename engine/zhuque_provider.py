"""Bounded synchronous-result Zhuque gateway profile, per official Tencent docs."""
import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit

import httpx

from engine.detection_evidence import read_json
from engine.library import LibraryError

PROFILE='zhuque-edgeone-sync-v1'
SEMANTICS='https://intl.cloud.tencent.com/zh/document/product/1145/82374'
ROUTE='/v1/providers/zhuque-text/classify'
LOCAL_TEXT_LIMIT=20000
MAX_REPORT_BYTES=2000000


def gateway_origin(value):
    if not isinstance(value,str) or len(value)>253:raise LibraryError('请填写官方控制台提供的 HTTPS 网关地址。')
    try:
        url=urlsplit(value);port=url.port
    except ValueError:raise LibraryError('网关地址格式无效。') from None
    if (url.scheme!='https' or url.username or url.password or url.query or url.fragment or
            url.path not in ('','/') or port not in (None,443) or not url.hostname or
            not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',url.hostname) or '.' not in url.hostname or
            any(not label or len(label)>63 or label.startswith('-') or label.endswith('-') for label in url.hostname.split('.'))):
        raise LibraryError('网关须为 HTTPS 域名，不含路径、凭据、查询参数或自定义端口。')
    try:ipaddress.ip_address(url.hostname)
    except ValueError:pass
    else:raise LibraryError('网关须使用官方控制台提供的域名，不能填写 IP 地址。')
    if url.hostname.endswith(('.localhost','.local','.internal','.home','.lan')):raise LibraryError('网关不能使用本地域名。')
    return 'https://'+url.hostname


def gateway_key(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9._~-]{8,2048}',value):
        raise LibraryError('网关密钥格式无效。')
    return value


def public_gateway(origin):
    try:addresses=socket.getaddrinfo(urlsplit(origin).hostname,443,type=socket.SOCK_STREAM)
    except OSError:raise LibraryError('无法解析网关域名，尚未发送正文。') from None
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise LibraryError('网关解析到非公网地址，尚未发送正文。')


def validate_result(raw,text):
    data=read_json(raw)
    if not isinstance(data,dict) or data.get('status')!='success':raise ValueError('检测未返回成功业务结果。')
    ratios=data.get('labels_ratio')
    if not isinstance(ratios,dict) or set(ratios)!={'0','1','2'}:raise ValueError('报告缺少独立的人工、AI、疑似占比。')
    for value in ratios.values():
        if type(value) not in (int,float) or not 0<=value<=1:raise ValueError('检测占比不是有效概率值。')
    segments=data.get('segment_labels')
    if not isinstance(segments,list) or not 1<=len(segments)<=20000:raise ValueError('报告缺少可核对的分段。')
    covered=[]
    for segment in segments:
        if not isinstance(segment,dict) or segment.get('label') not in (0,1,2) or type(segment.get('label')) is not int:
            raise ValueError('分段标签无效。')
        position=segment.get('position')
        if (not isinstance(position,list) or len(position)!=2 or any(type(n) is not int for n in position)
                or not 0<=position[0]<position[1]<=len(text) or segment.get('text')!=text[position[0]:position[1]]):
            raise ValueError('服务分段位置或文字无法与提交原文精确对应。')
        covered.append(position)
    cursor=0
    for start,end in sorted(covered):
        if start>cursor:raise ValueError('报告分段未覆盖提交全文，不能按完整结果归档。')
        cursor=max(cursor,end)
    if cursor!=len(text):raise ValueError('报告分段未覆盖提交全文。')
    return {metric:ratios[key] for metric,key in (('human','0'),('ai','1'),('suspected','2'))}


class ZhuqueProvider:
    def __init__(self,*,transport=None,resolver=public_gateway):
        self.transport,self.resolver=transport,resolver

    async def classify(self,origin,key,text):
        origin=gateway_origin(origin);gateway_key(key)
        if not isinstance(text,str) or not 1<=len(text)<=LOCAL_TEXT_LIMIT:raise LibraryError('当前连接单次仅支持 1–20000 个字符，不自动拆分或截断。')
        try:
            async with asyncio.timeout(60),httpx.AsyncClient(timeout=30,follow_redirects=False,trust_env=False,transport=self.transport) as client:
                async with client.stream('POST',origin+ROUTE,json={'text':text,'is_merge':True},
                        headers={'Authorization':'Bearer '+key,'Accept':'application/json'}) as response:
                    if response.status_code!=200:
                        return {'state':'failed','reason':{401:'网关密钥无效或登录权限不足。',403:'网关尚未开通该服务或权限不足。',402:'检测额度不足，请检查官方账单。',429:'检测额度或请求频率受限。'}.get(response.status_code,'检测请求未成功，不自动重发。'),
                            'http_status':response.status_code,'pause':response.status_code in (401,402,403,429)}
                    raw=bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw)>MAX_REPORT_BYTES:raise ValueError()
                    raw=bytes(raw)
                    if key.encode() in raw:raise ValueError()
                    try:values=validate_result(raw,text)
                    except (ValueError,TypeError,KeyError,RecursionError):
                        return {'state':'unverified_report','raw':raw,'reason':'已取得原件，但响应字段或分段与原文无法核对；不据此判断目标。','pause':False}
                    return {'state':'received','raw':raw,'values':values,'reason':'原始响应已保存，等待作者预览并确认归档。','pause':False}
        except (httpx.HTTPError,TimeoutError,ValueError,UnicodeError):
            return {'state':'unknown','reason':'响应中断或超出安全边界；结果与费用未知，不自动重发。','pause':False}
