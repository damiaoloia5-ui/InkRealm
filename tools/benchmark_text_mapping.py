"""Synthetic, isolated text-mapping comparison; never reads user manuscripts."""
import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def peak_working_set():
    if sys.platform != 'win32': return None
    class Counters(ctypes.Structure):
        _fields_ = [('cb',wintypes.DWORD),('faults',wintypes.DWORD),
                    *[(name,ctypes.c_size_t) for name in ('peak','working','peak_paged','paged','peak_nonpaged','nonpaged','pagefile','peak_pagefile')]]
    result=Counters(); result.cb=ctypes.sizeof(result)
    kernel=ctypes.WinDLL('kernel32'); kernel.GetCurrentProcess.restype=wintypes.HANDLE
    psapi=ctypes.WinDLL('psapi'); psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.c_void_p,wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(result),result.cb): raise ctypes.WinError()
    return round(result.peak/1048576,3)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--case');parser.add_argument('--version',type=int,choices=(1,2))
    args=parser.parse_args()
    if not args.case:
        for case in ('alternating-400k','alternating-1m','chinese'):
            for version in (1,2):
                subprocess.run([sys.executable,__file__,'--case',case,'--version',str(version)],check=True)
        return
    from engine.text_import import decode_source, original_byte_span
    if args.version == 1:
        # Fixed pre-optimization project code, not a moving working-tree baseline.
        source=subprocess.check_output(['git','show','369a879:engine/text_import.py'],cwd=Path(__file__).resolve().parents[1])
        namespace={};exec(compile(source,'baseline/text_import.py','exec'),namespace)
        decode_source=namespace['decode_source']
    raw = ('中a' * (100000 if args.case=='alternating-400k' else 262144)).encode() if args.case!='chinese' else ('她把信交给母亲，等着一个回答。\r\n'*20000).encode()
    tracemalloc.start();start=time.perf_counter()
    text,mapping=decode_source(raw) if args.version == 1 else decode_source(raw,mapping_version=2)
    elapsed=time.perf_counter()-start
    _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    assert original_byte_span(mapping,0,len(text)) == (0,len(raw))
    print(json.dumps({'case':args.case,'version':args.version,'bytes':len(raw),'peak_allocated_mib':round(peak/1048576,3),
                      'process_peak_mib':peak_working_set(),'seconds':round(elapsed,3),'mapping_json_bytes':len(json.dumps(mapping))}),flush=True)


if __name__=='__main__':main()
