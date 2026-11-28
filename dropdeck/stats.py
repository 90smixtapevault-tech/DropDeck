"""Live resource readings for the meters."""
import re, subprocess, time
import psutil
from .core import IS_MAC, thermal_state

_proc = psutil.Process()
_cache = {"at": 0, "data": {}}
_proc.cpu_percent()


def gpu_percent():
    if not IS_MAC:
        return None
    try:
        text = subprocess.run(["/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator"],
                              capture_output=True, text=True, timeout=3).stdout
        m = re.search(r'"Device Utilization %"\s*=\s*(\d+)', text)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def read():
    if time.time() - _cache["at"] < 2:
        return _cache["data"]
    mem = _proc.memory_info().rss
    for child in _proc.children(recursive=True):
        try:
            mem += child.memory_info().rss
        except psutil.Error:
            pass
    heat = thermal_state()
    _cache.update(at=time.time(), data={
        "cpu": round(psutil.cpu_percent()), "gpu": gpu_percent(),
        "app_memory_gb": round(mem / 1e9, 2), "memory_percent": round(psutil.virtual_memory().percent),
        "heat": None if heat is None else ["Low", "Moderate", "High", "Critical"][heat]})
    return _cache["data"]
