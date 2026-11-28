"""Track library: ingest, analyse, persist."""
import hashlib, re
from pathlib import Path
import numpy as np
from scipy.signal import stft
from .core import HOME, SR, AUDIO_EXT, GOV, run_ffmpeg, decode
from . import models, sections, db

NOTES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def wav_path(tid):
    return HOME / "tracks" / f"{tid}.wav"


def load():
    return db.tracks()


def remove(tid):
    db.delete_track(tid)
    wav_path(tid).unlink(missing_ok=True)


def camelot(root, minor):
    num = ((root * 7 + (4 if minor else 7)) % 12) + 1
    return f"{num}{'A' if minor else 'B'}"


def detect_key(mono, sr):
    f, _, Z = stft(mono, sr, nperseg=8192, noverlap=4096)
    sel = (f > 55) & (f < 2000)
    pc = np.round(12 * np.log2(f[sel] / 261.626)).astype(int) % 12
    chroma = np.bincount(pc, weights=np.abs(Z[sel]).sum(1), minlength=12)
    if chroma.std() == 0:
        return "?", ""
    best = max(((np.corrcoef(chroma, np.roll(p, r))[0, 1], r, m) for r in range(12)
                for m, p in ((False, MAJ), (True, MIN))))
    _, root, minor = best
    return NOTES[root] + ("m" if minor else ""), camelot(root, minor)


def suggest(mono, sr, downbeats, bars=16, count=3):
    """Loudest non-overlapping phrases: a starting point, the user decides."""
    if len(downbeats) <= bars:
        return []
    c = np.concatenate([[0], np.cumsum(mono.astype(np.float64) ** 2)])
    cand = []
    for i in range(0, len(downbeats) - bars, 4):
        a, b = downbeats[i], downbeats[i + bars]
        ia, ib = int(a * sr), min(int(b * sr), len(mono))
        if ib > ia:
            cand.append(((c[ib] - c[ia]) / (ib - ia), a, b))
    picked = []
    for _, a, b in sorted(cand, reverse=True):
        if all(b <= x or a >= y for x, y in picked):
            picked.append((a, b))
        if len(picked) == count:
            break
    return [[round(float(a), 3), round(float(b), 3)] for a, b in sorted(picked)]


def add(path, title=None):
    path = Path(path)
    if path.suffix.lower() == ".m4p":
        raise ValueError("Apple DRM-protected file (.m4p); it cannot be mixed")
    if path.suffix.lower() not in AUDIO_EXT:
        raise ValueError("not a supported audio file")
    st = path.stat()
    permanent = HOME / "incoming" not in path.parents
    if permanent:  # unchanged file seen before: no hashing, no analysis
        hit = db.known_file(str(path), st.st_size, st.st_mtime)
        if hit and wav_path(hit).exists():
            return hit
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    tid = h.hexdigest()[:16]
    if permanent:
        db.remember_file(str(path), st.st_size, st.st_mtime, tid)
    if tid in load() and wav_path(tid).exists():
        return tid
    wav = wav_path(tid)
    GOV.run(run_ffmpeg, ["-i", str(path), "-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", "-y", str(wav)])
    mono = decode(wav, sr=22050, channels=1)[:, 0]
    if len(mono) < 22050 * 10:
        wav.unlink()
        raise ValueError("shorter than 10 seconds")
    bt, downs, engine = GOV.run(models.beats, mono, 22050)
    bpm = float(60 / np.median(np.diff(bt))) if len(bt) > 1 else 120.0
    key, cam = detect_key(mono, 22050)
    bins = 1600
    step = max(1, len(mono) // bins)
    peaks = np.abs(mono[: step * (len(mono) // step)]).reshape(-1, step).max(1)
    info = {"id": tid, "title": title or re.sub(r"[_]+", " ", path.stem), "duration": len(mono) / 22050,
            "bpm": round(bpm, 2), "key": key, "camelot": cam, "engine": engine,
            "downbeats": [round(float(x), 3) for x in downs],
            "peaks": [round(float(p), 3) for p in peaks / max(peaks.max(), 1e-6)],
            "suggestions": suggest(mono, 22050, downs)}
    info["sections"], info["energy"] = sections.analyse(wav, mono, 22050, info["duration"], downs)
    db.save_track(info)
    if permanent:
        db.remember_file(str(path), st.st_size, st.st_mtime, tid)
    return tid


def ensure_sections(tid):
    """Fill in sections for tracks analysed before sections (or before the stem model) existed."""
    info = load()[tid]
    have = info.get("sections")
    if have and (have[0].get("vocals") is not None or not models.installed("demucs_mlx")):
        return info
    mono = decode(wav_path(tid), sr=22050, channels=1)[:, 0]
    info["sections"], info["energy"] = sections.analyse(wav_path(tid), mono, 22050, info["duration"], info["downbeats"])
    db.save_track(info)
    return info
