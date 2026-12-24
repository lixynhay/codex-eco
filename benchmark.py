"""One private llama-server process, fixed local probe, no project data."""
import json
import statistics
import time
import os
import ctypes
from engine import Engine, gpu


def working_set(proc):
    if os.name != "nt":
        return None
    from ctypes import wintypes as w
    class Counters(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("faults", w.DWORD), ("peak", ctypes.c_size_t),
                    ("current", ctypes.c_size_t), ("other", ctypes.c_size_t*6)]
    kernel = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(Counters), w.DWORD]
    handle = kernel.OpenProcess(0x410, False, proc.pid)
    if not handle:
        return None
    try:
        c = Counters()
        c.cb = ctypes.sizeof(c)
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(c), c.cb):
            return round(c.current / 1048576, 1)
    finally:
        kernel.CloseHandle(handle)


def measure():
    e = Engine()
    def probe():
        start = time.perf_counter()
        reply = e.control("start")
        return (time.perf_counter()-start)*1000, reply["dimensions"]
    before = gpu()
    try:
        cold, dimensions = probe()
        warm = [probe()[0] for _ in range(5)]
        rss = working_set(e.proc)
        during = gpu()
    finally:
        e.stop()
    after = gpu()
    return dict(first_ms=round(cold,2), warm_median_ms=round(statistics.median(warm),2),
                warm_samples_ms=[round(x,2) for x in warm], dimensions=dimensions,
                server_working_set_mib=rss, gpu_before=before, gpu_loaded=during,
                gpu_after_stop=after, gpu_delta_mib=before["free_mib"]-during["free_mib"]
                if before and during else None, running=e.live())


if __name__ == "__main__":
    print(json.dumps(measure(),indent=2))
