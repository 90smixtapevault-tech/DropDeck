"""A mix of over an hour: checks length and that memory does not grow with it."""
import os, sys, tempfile, time
from pathlib import Path
tmp = Path(tempfile.mkdtemp())
os.environ["DROPDECK_HOME"] = str(tmp / "home")
os.environ["DROPDECK_OUTPUT"] = str(tmp / "out")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import resource
import numpy as np
from dropdeck.core import SR, GOV, write_wav, run_ffmpeg
from dropdeck import library, mixer

GOV.mode = "performance"
t = np.arange(SR * 240) / SR
x = (.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
x[::SR // 2] = .9
write_wav(tmp / "a.wav", np.stack([x, x], 1))
tid = library.add(tmp / "a.wav")
unit = 1 if sys.platform == "darwin" else 1024


def peak_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit / 1e6


def mix(n):
    start = time.time()
    clips = [{"track": tid, "start": 30, "end": 210, "style": "blend", "bars": 16} for _ in range(n)]
    out, _ = mixer.export(clips, 120, "mp3")
    info = run_ffmpeg(["-i", str(out), "-f", "s16le", "-ac", "1", "-ar", "100", "-"])
    mins = len(info) / 2 / 100 / 60
    print(f"{n} picks: {mins:.1f} min mix, rendered in {time.time() - start:.0f}s, peak memory {peak_mb():.0f} MB")
    return mins, peak_mb()


_, short = mix(4)
mins, long = mix(50)
assert mins > 120 and long < short * 1.25 + 50
print("LONG MIX PASSED")
