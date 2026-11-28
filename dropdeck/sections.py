"""Section and vocal estimates. The stem model only ever hears short excerpts, never a whole song."""
import numpy as np
from . import models, db
from .core import SR, decode

EXCERPT = 4.0  # seconds probed per 8-bar phrase
LABELS = ("intro", "verse", "chorus", "breakdown", "instrumental", "drums", "outro", "peak", "section")


def phrases(duration, downbeats, bars=8):
    edges = [downbeats[i] for i in range(0, len(downbeats), bars)] if len(downbeats) > bars else \
        list(np.arange(0, duration, 15.0))
    edges = [0.0] + [e for e in edges if 2 < e < duration - 4] + [duration]
    return list(zip(edges[:-1], edges[1:]))


def vocal_ratio(stems):
    """(share of energy that is vocals, share that is drums)"""
    p = {k: float(np.mean(v ** 2)) for k, v in stems.items()}
    total = sum(p.values()) or 1e-12
    return p["vocals"] / total, p["drums"] / total


def probe(wav, spans):
    """Separate one excerpt from the middle of each phrase, all in a single model call."""
    if not models.installed("demucs_mlx"):
        return None
    cuts = []
    for a, b in spans:
        length = min(EXCERPT, b - a)
        x = decode(wav, a + (b - a - length) / 2, length)
        cuts.append(np.pad(x, ((0, max(0, int(EXCERPT * SR) - len(x))), (0, 0)))[: int(EXCERPT * SR)])
    stems = models.stems(np.concatenate(cuts))
    if stems is None:
        return None
    n = int(EXCERPT * SR)
    return [vocal_ratio({k: v[i * n:(i + 1) * n] for k, v in stems.items()}) for i in range(len(cuts))]


def analyse(wav, mono, sr, duration, downbeats):
    spans = phrases(duration, downbeats)
    rms = np.array([np.sqrt(np.mean(mono[int(a * sr):int(b * sr)] ** 2) + 1e-12) for a, b in spans])
    energy = rms / max(np.percentile(rms, 90), 1e-9)
    ratios = probe(wav, spans)
    out = []
    for i, (a, b) in enumerate(spans):
        e = float(min(energy[i], 1.0))
        vocals = None if ratios is None else bool(ratios[i][0] > 0.12)
        drums = None if ratios is None else bool(ratios[i][1] > 0.7 and ratios[i][0] < 0.08)
        if i == 0 and (e < 0.85 or vocals is False):
            label = "intro"
        elif i == len(spans) - 1 and (e < 0.85 or vocals is False):
            label = "outro"
        elif drums:
            label = "drums"
        elif e < 0.55:
            label = "breakdown"
        elif vocals is None:
            label = "peak" if e > 0.85 else "section"
        elif not vocals:
            label = "instrumental"
        else:
            label = "chorus" if e > 0.85 else "verse"
        out.append({"start": round(float(a), 3), "end": round(float(b), 3), "label": label,
                    "energy": round(e, 3), "vocals": vocals})
    level = 20 * np.log10(np.sqrt(np.mean(mono ** 2)) + 1e-9)
    score = int(np.clip(round((level + 30) / 24 * 10), 1, 10))  # 1-10 from loudness
    return out, score


def region_vocals(tid, wav, start, end):
    """Fraction of a transition region that has vocals (checked second by second), cached. None if unknown."""
    key = f"vox:{tid}:{start:.1f}:{end:.1f}"
    hit = db.get(key)
    if hit is not None:
        return hit
    if end - start < 0.5 or not models.installed("demucs_mlx"):
        return None
    x = decode(wav, start, end - start)
    stems = models.stems(x)
    if stems is None:
        return None
    flags = []
    for i in range(0, max(1, len(x) - SR // 2), SR):
        total = sum(float(np.mean(v[i:i + SR] ** 2)) for v in stems.values()) or 1e-12
        flags.append(float(np.mean(stems["vocals"][i:i + SR] ** 2)) / total > 0.12)
    value = round(float(np.mean(flags)), 3)
    db.put(key, value)
    return value
