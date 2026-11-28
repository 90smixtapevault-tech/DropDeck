"""Paths, ffmpeg helpers and the thermal governor."""
import os, shutil, subprocess, threading, time, platform
from pathlib import Path
import numpy as np

SR = 44100
IS_MAC = platform.system() == "Darwin"
HOME = Path(os.environ.get("DROPDECK_HOME") or
            (Path.home() / ("Library/Application Support/DropDeck" if IS_MAC else ".dropdeck")))
OUTPUT = Path(os.environ.get("DROPDECK_OUTPUT") or (Path.home() / "Music/DropDeck Mixes"))
for p in (HOME / "tracks", HOME / "cache", HOME / "incoming", OUTPUT):
    p.mkdir(parents=True, exist_ok=True)

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".flac", ".ogg", ".opus", ".alac"}


def ffmpeg_bin():
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg  # bundled binary, so Homebrew is not required
    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(args, **kw):
    r = subprocess.run([ffmpeg_bin(), "-nostdin", "-v", "error", *args], capture_output=True, **kw)
    if r.returncode:
        raise RuntimeError("ffmpeg: " + r.stderr.decode(errors="replace")[-400:])
    return r.stdout


def decode(path, start=0.0, dur=None, rate=1.0, sr=SR, channels=2):
    """Float32 array (samples, channels). rate>1 plays faster, pitch preserved."""
    args = ["-ss", f"{max(0.0, start):.6f}"]
    if dur is not None:
        args += ["-t", f"{dur:.6f}"]
    args += ["-i", str(path), "-vn"]
    if abs(rate - 1) > 1e-4:
        args += ["-af", f"atempo={rate:.6f}"]
    args += ["-f", "f32le", "-ac", str(channels), "-ar", str(sr), "-"]
    return np.frombuffer(run_ffmpeg(args), np.float32).reshape(-1, channels).copy()


def write_wav(path, audio, sr=SR):
    run_ffmpeg(["-f", "f32le", "-ac", str(audio.shape[1]), "-ar", str(sr), "-i", "-",
                "-c:a", "pcm_f32le", "-y", str(path)], input=audio.astype(np.float32).tobytes())


class Cancelled(Exception):
    pass


def thermal_state():
    """macOS thermal pressure: 0 nominal, 1 fair, 2 serious, 3 critical. None if unknown."""
    try:
        from Foundation import NSProcessInfo
        return int(NSProcessInfo.processInfo().thermalState())
    except Exception:
        return None


class Governor:
    """Keeps the machine cool: one job at a time, rests between work, pauses on heat.
    It cannot control the fans; it limits how hard and how continuously we work."""
    MODES = {"quiet": (2.0, 1), "balanced": (0.5, 2), "performance": (0.0, 3)}  # rest ratio, pause level

    def __init__(self):
        self.mode = "quiet"
        self.cancel = threading.Event()
        self.note = ""

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def run(self, fn, *a, **kw):
        ratio, limit = self.MODES[self.mode]
        self.check()
        while (thermal_state() or 0) >= limit:
            self.note = "Paused: Mac is warm, waiting for it to cool"
            time.sleep(3)
            self.check()
        self.note = ""
        t = time.time()
        out = fn(*a, **kw)
        rest = min((time.time() - t) * ratio, 30)
        end = time.time() + rest
        while time.time() < end:
            self.check()
            time.sleep(min(0.2, max(0, end - time.time())))
        return out


GOV = Governor()
