"""Transitions and the streaming renderer (memory use does not grow with mix length)."""
import subprocess, time
import numpy as np
from scipy.signal import butter, sosfilt
from .core import SR, OUTPUT, GOV, decode, ffmpeg_bin
from . import models, library, plugins

MAX_STRETCH = 0.12
BEATMATCHED = {"blend", "long", "club", "radio", "megamix", "stems", "drums_first", "filter", "lift"}
DEFAULT_BARS = {"blend": 16, "long": 32, "club": 16, "radio": 4, "megamix": 8, "echo": 4, "filter": 8, "cut": 1,
                "drums_first": 16, "lift": 8, "stems": 16}
# styles in which both songs' full vocals can be heard at the same time
OVERLAPS_VOCALS = {"blend", "long", "club", "radio", "megamix", "filter", "drums_first"}


def stretch_rate(bpm, target):
    """Playback rate to reach target (allowing half/double time), or None if too far."""
    best = min((target / (bpm * m) for m in (0.5, 1, 2)), key=lambda r: abs(r - 1))
    return best if abs(best - 1) <= MAX_STRETCH else None


def ramp(t, a, b):
    """0 before a, 1 after b, smooth between."""
    x = np.clip((t - a) / (b - a), 0, 1)
    return (x * x * (3 - 2 * x)).astype(np.float32)[:, None]


def fade_pair(t):
    return np.cos(t * np.pi / 2).astype(np.float32)[:, None], np.sin(t * np.pi / 2).astype(np.float32)[:, None]


def keys_clash(a, b):
    if not a or not b:
        return False
    na, nb = int(a[:-1]), int(b[:-1])
    dist = min((na - nb) % 12, (nb - na) % 12)
    return not (dist == 0 or (dist == 1 and a[-1] == b[-1]))


def transition(a, b, style, bpm):
    """Mix equal-length overlaps. Starts as pure A and ends as pure B. Returns (audio, style used)."""
    n = len(a)
    t = np.linspace(0, 1, n, dtype=np.float32)
    sa = sb = None
    if style in ("stems", "drums_first"):
        sa, sb = models.stems(a), models.stems(b)
        if sa is None or sb is None:
            # never fall back to something that could layer two voices
            return transition(a, b, "echo", bpm)
    if style == "stems":      # vocal-safe: A's vocal leaves before B's arrives, one bassline at a time
        out = (sa["drums"] * (1 - ramp(t, .4, .75)) + sb["drums"] * ramp(t, .0, .45)
               + sa["bass"] * (1 - ramp(t, .48, .52)) + sb["bass"] * ramp(t, .48, .52)
               + sa["other"] * (1 - ramp(t, .35, 1.0)) + sb["other"] * ramp(t, .15, .85)
               + sa["vocals"] * (1 - ramp(t, .25, .45)) + sb["vocals"] * ramp(t, .62, .9))
    elif style == "drums_first":
        rest_a = sa["bass"] + sa["other"] + sa["vocals"]
        rest_b = sb["bass"] + sb["other"] + sb["vocals"]
        swap = ramp(t, .5, .56)
        out = (sa["drums"] * (1 - ramp(t, .5, .9)) + sb["drums"] * ramp(t, .0, .3)
               + rest_a * (1 - swap) + rest_b * swap)
    elif style in ("club", "radio", "megamix"):
        la, ha = models.low_high(a)
        lb, hb = models.low_high(b)
        if style == "club":      # both on top through the middle, a hard bass swap on the half
            swap = ramp(t, .495, .505)
            out = ha * (1 - ramp(t, .7, 1.0)) + hb * ramp(t, .0, .3) + la * (1 - swap) + lb * swap
        elif style == "radio":   # short, plain equal-power crossfade
            fo, fi = fade_pair(ramp(t, 0, 1)[:, 0])
            out = a * fo + b * fi
        else:                    # megamix: tease the next song's top end, then switch on the half
            swap = ramp(t, .48, .52)
            out = (la + ha) * (1 - swap) + lb * swap + hb * np.maximum(.35 * ramp(t, .0, .25), swap)
    elif style == "lift":        # thin the outgoing song, then drop the incoming one on the half
        wet = a
        thin = a.copy()
        for i, hz in enumerate((150, 400, 900, 2000)):
            wet = sosfilt(butter(2, hz, "high", fs=SR, output="sos"), a, axis=0).astype(np.float32)
            w = ramp(t, i * .11, (i + 1) * .11)
            thin = thin * (1 - w) + wet * w
        drop = ramp(t, .498, .502)
        out = thin * (1 - drop) + b * drop
    elif style in ("blend", "long"):
        la, ha = models.low_high(a)
        lb, hb = models.low_high(b)
        swap = ramp(t, .47, .53)
        out = ha * (1 - ramp(t, .4, 1.0)) + hb * ramp(t, .0, .6) + la * (1 - swap) + lb * swap
    elif style == "filter":
        wet = a
        out_a = a.copy()
        for i, hz in enumerate((200, 600, 1500, 4000)):
            wet = sosfilt(butter(2, hz, "high", fs=SR, output="sos"), a, axis=0).astype(np.float32)
            w = ramp(t, i * .2, (i + 1) * .2)
            out_a = out_a * (1 - w) + wet * w
        out = out_a * (1 - ramp(t, .7, 1.0)) + b * ramp(t, .1, .8)
    elif style == "echo":     # A repeats its last beat and dies away while B starts on the bar
        beat = int(SR * 60 / bpm)
        bar = beat * 4
        start = min(max(0, (n // 2) // bar * bar), max(0, n - beat))
        loop = a[max(0, start - beat):start] if start >= beat else a[:beat]
        out = a.copy()
        out[start:] = 0
        pos, gain = start, 0.7
        while pos < n and len(loop):
            m = min(len(loop), n - pos)
            out[pos:pos + m] = loop[:m] * gain
            pos += m
            gain *= 0.65
        out[start:] *= 1 - ramp(t[start:], t[start], 1.0)
        out[start:] += b[start:] * ramp(t[start:], t[start], min(1.0, t[start] + .08))
    else:
        raise ValueError(style)
    return out.astype(np.float32), style


def choose(info_a, info_b, matched):
    """Fallback for "auto" in a hand-built set. AI Mix makes a fuller choice in planner.py."""
    if not matched:
        return "echo"
    if keys_clash(info_a["camelot"], info_b["camelot"]):
        return "filter"
    return "stems" if models.installed("demucs_mlx") else "blend"


def level(x, target_db=-16.0):
    """Even out loudness between clips (gated RMS, gain limited to +/-9 dB)."""
    block = SR // 2
    if len(x) < block:
        return x
    m = x[: len(x) // block * block].reshape(-1, block, 2)
    p = (m ** 2).mean((1, 2))
    p = p[p > p.max() * 0.1]
    if not len(p) or p.mean() <= 0:
        return x
    gain = np.clip(target_db - 10 * np.log10(p.mean()), -9, 9)
    return x * np.float32(10 ** (gain / 20))


def limit(x, knee=0.85, ceil=0.98):
    mag = np.abs(x)
    soft = knee + (ceil - knee) * np.tanh((mag - knee) / (ceil - knee))
    return np.where(mag > knee, np.sign(x) * soft, x).astype(np.float32)


def validate(clips, lib):
    if not clips:
        raise ValueError("Add at least one pick to the set")
    for c in clips:
        info = lib.get(c.get("track"))
        if not info:
            raise ValueError("A pick refers to a track that was removed")
        c["start"] = max(0.0, float(c["start"]))
        c["end"] = min(float(c["end"]), info["duration"])
        if c["end"] - c["start"] < 4:
            raise ValueError(f"Pick from '{info['title']}' is shorter than 4 seconds")
        if c.get("style", "auto") not in models.STYLES:
            raise ValueError("Unknown transition style")
        c["bars"] = max(1, min(int(c.get("bars", 16)), 64))


def plan(clips, lib, target, loop=False):
    """Decide rates, styles, overlap lengths and the source range needed for each clip."""
    infos = [lib[c["track"]] for c in clips]
    rates = [stretch_rate(i["bpm"], target) for i in infos]
    items = [{"info": i, "rate": r or 1.0, "pick": (c["start"], c["end"]), "in": 0, "out": 0}
             for c, i, r in zip(clips, infos, rates)]
    trans = []
    count = len(clips)
    for k in range(count if loop else count - 1):   # looping adds a transition from the last back to the first
        j = (k + 1) % count
        matched = rates[k] is not None and rates[j] is not None
        style = clips[k].get("style", "auto")
        if style == "auto":
            style = choose(infos[k], infos[j], matched)
        elif not matched and style in BEATMATCHED:
            style = "echo"
        bars = min(clips[k]["bars"], 4) if style == "echo" else clips[k]["bars"]
        a, b = items[k], items[j]
        len_a = (a["pick"][1] - a["pick"][0]) / a["rate"]
        len_b = (b["pick"][1] - b["pick"][0]) / b["rate"]
        bar = 4 * 60 / target
        # whole bars only (keeps downbeats lined up), at most 45% of either pick
        sec = 0.03 if style == "cut" else bar * max(1, min(bars, int(0.45 * min(len_a, len_b) / bar)))
        a["out"] = b["in"] = sec
        trans.append({"style": style, "sec": sec, "matched": matched})
    for k, it in enumerate(items):
        s, e = it["pick"]
        r, dur = it["rate"], it["info"]["duration"]
        # The blend uses audio just outside the pick when the song has it.
        pre = it["in"] * r if (k or loop) and s >= it["in"] * r else 0
        post = it["out"] * r if (k < len(items) - 1 or loop) and dur - e >= it["out"] * r else 0
        it["src"] = (s - pre, e + post)
    return items, trans


def segment(item):
    s, e = item["src"]
    x = decode(library.wav_path(item["info"]["id"]), s, e - s, item["rate"])
    want = int(round((e - s) / item["rate"] * SR))   # atempo is off by a few ms; fix length
    if len(x) < want:
        x = np.concatenate([x, np.zeros((want - len(x), 2), np.float32)])
    return level(x[:want])


def render(clips, target, sink, progress=lambda f, m: None, loop=False):
    """Streams the mix into sink(audio). Returns tracklist [(seconds, title, transition)]."""
    lib = library.load()
    validate(clips, lib)
    items, trans = plan(clips, lib, target, loop)
    tail, written, marks, opening = None, 0, [], None

    def join(a, b, style):
        if style == "cut":
            fo, fi = fade_pair(np.linspace(0, 1, len(a), dtype=np.float32))
            return a * fo + b * fi, "cut"
        return GOV.run(transition, a, b, style, target)

    def emit(x):
        nonlocal written
        if len(x):
            sink(limit(x))
            written += len(x)

    for k, item in enumerate(items):
        GOV.check()
        progress(k / len(items), f"Mixing {k + 1}/{len(items)}: {item['info']['title']}")
        x = GOV.run(segment, item)
        head = 0
        used = "start"
        if k:
            n = min(len(tail), int(len(x) * 0.75))
            emit(tail[:len(tail) - n])
            at = written
            mixed, used = join(tail[-n:], x[:n], trans[k - 1]["style"])
            emit(mixed)
            head = n
        else:
            at = 0
            if loop:   # the file starts after the first song's lead-in; the closing blend ends exactly there
                head = min(int(item["in"] * SR), int(len(x) * 0.45))
                opening = x[:head].copy()
        marks.append((at / SR, item["info"]["title"], used))
        keep = int(item["out"] * SR) if k < len(items) - 1 or loop else 0
        keep = min(keep, len(x) - head)
        body = x[head:len(x) - keep].copy()
        if k == len(items) - 1 and not loop:
            f = min(len(body), SR * 3)
            if f:
                body[-f:] *= np.linspace(1, 0, f, dtype=np.float32)[:, None]
        emit(body)
        tail = x[len(x) - keep:].copy()
    if loop:
        n = min(len(tail), len(opening))
        emit(tail[:len(tail) - n])
        if n:
            emit(join(tail[-n:], opening[-n:], trans[-1]["style"])[0])
    return marks


def stamp(sec):
    h, rem = divmod(int(sec), 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}"


def export(clips, target, fmt="mp3", progress=lambda f, m: None, loop=False, folder=None):
    if fmt not in ("mp3", "wav", "play"):
        raise ValueError("format must be mp3 or wav")
    name = time.strftime("mix-%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1000:03d}"
    out = (folder or OUTPUT) / f"{name}.{'mp3' if fmt == 'mp3' else 'wav'}"
    # "play" is 16-bit WAV: nearly free to play back and it loops without MP3 padding gaps
    codec = {"mp3": ["-c:a", "libmp3lame", "-b:a", "320k"], "wav": ["-c:a", "pcm_s24le", "-rf64", "auto"],
             "play": ["-c:a", "pcm_s16le", "-rf64", "auto"]}[fmt]
    proc = subprocess.Popen([ffmpeg_bin(), "-v", "error", "-f", "f32le", "-ac", "2", "-ar", str(SR), "-i", "-",
                             *codec, "-threads", "2", "-y", str(out)], stdin=subprocess.PIPE)
    try:
        marks = render(clips, target, lambda x: proc.stdin.write(x.tobytes()), progress, loop)
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("encoding failed")
    except BaseException:
        proc.kill()
        proc.wait()
        out.unlink(missing_ok=True)
        raise
    plugins.run_exports(out, marks)
    return out, marks


def preview(clips, index, target, path, context=8.0, loop=False):
    """Render only one transition with a few seconds either side."""
    from .core import write_wav
    lib = library.load()
    validate(clips, lib)
    if not 0 <= index < len(clips) - (0 if loop else 1):
        raise ValueError("No transition there")
    items, trans = plan(clips, lib, target, loop)
    a, b, tr = items[index], items[(index + 1) % len(items)], trans[index]
    # decode just what is audible: the tail of A and the head of B
    a_need = (tr["sec"] + context) * a["rate"]
    b_need = (tr["sec"] + context) * b["rate"]
    a = dict(a, src=(max(a["src"][0], a["src"][1] - a_need), a["src"][1]))
    b = dict(b, src=(b["src"][0], min(b["src"][1], b["src"][0] + b_need)))
    xa, xb = GOV.run(segment, a), GOV.run(segment, b)
    n = min(int(tr["sec"] * SR), len(xa), len(xb))
    if tr["style"] == "cut":
        fo, fi = fade_pair(np.linspace(0, 1, n, dtype=np.float32))
        mixed, used = xa[-n:] * fo + xb[:n] * fi, "cut"
    else:
        mixed, used = GOV.run(transition, xa[-n:], xb[:n], tr["style"], target)
    write_wav(path, limit(np.concatenate([xa[:-n], mixed, xb[n:]])))
    return used
