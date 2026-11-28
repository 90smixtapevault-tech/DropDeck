"""AI Mix: orders songs, picks transition points and styles, and scores them.
The analysis comes from the models; the decisions here are explicit, inspectable rules."""
from . import library, mixer, models, sections, db
from .core import GOV


def key_score(a, b):
    """Camelot wheel. Returns (score, description)."""
    if not a or not b:
        return 60, "key unknown"
    na, nb, ma, mb = int(a[:-1]), int(b[:-1]), a[-1], b[-1]
    step = (nb - na) % 12
    if a == b:
        return 100, "same key"
    if na == nb:
        return 90, "relative major/minor"
    if ma == mb and step in (1, 11):
        return 88, "adjacent key"
    if ma == mb and step == 2:
        return 65, "two steps up (energy boost)"
    return 30, f"risky key change {a} to {b}"


def bpm_score(a, b):
    ra = mixer.stretch_rate(b, a)
    if ra is None:
        return 15
    return round(max(40, 100 - abs(ra - 1) * 500))


def energy_score(a, b):
    d = b - a  # level or a gentle rise is best; a drop hurts more than a jump
    return round(max(0, 100 - (abs(d - 0.5) * 14 if d >= 0 else 7 + abs(d) * 20)))


def pair_cost(a, b):
    return (100 - key_score(a["camelot"], b["camelot"])[0]) * 1.0 + (100 - bpm_score(a["bpm"], b["bpm"])) * 1.2 \
        + (100 - energy_score(a.get("energy", 5), b.get("energy", 5))) * 0.6


def order(infos):
    """Greedy from the calmest song, then swap moves until nothing improves."""
    if len(infos) < 3:
        return sorted(range(len(infos)), key=lambda i: infos[i].get("energy", 5))

    def cost(seq):
        return sum(pair_cost(infos[x], infos[y]) for x, y in zip(seq, seq[1:]))

    left = set(range(len(infos)))
    seq = [min(left, key=lambda i: (infos[i].get("energy", 5), i))]
    left.remove(seq[0])
    while left:
        nxt = min(left, key=lambda i: (pair_cost(infos[seq[-1]], infos[i]), i))
        seq.append(nxt)
        left.remove(nxt)
    improved = len(seq) <= 60   # swap search grows quickly; skip it on huge lists to stay cool
    while improved:
        improved = False
        for i in range(len(seq)):
            for j in range(i + 1, len(seq)):
                trial = seq[:]
                trial[i], trial[j] = trial[j], trial[i]
                if cost(trial) < cost(seq) - 1e-6:
                    seq, improved = trial, True
    return seq


def bar_of(info):
    return 4 * 60 / info["bpm"]


def snap(info, t):
    return min(info["downbeats"], key=lambda d: abs(d - t)) if info["downbeats"] else t


def choose_range(info, seconds=None):
    """Which part of a song to play. Whole song, or a window of about `seconds` around its strongest part."""
    dur, secs = info["duration"], info.get("sections") or []
    first = info["downbeats"][0] if info["downbeats"] else 0.0
    if not seconds or seconds >= dur * 0.9:
        # leave through the outro: start the blend where it begins
        outro = secs[-1]["start"] if secs and secs[-1]["label"] == "outro" else None
        end = min(dur, outro + 8 * bar_of(info)) if outro else dur
        return round(first, 3), round(snap(info, end) if end < dur else dur, 3)
    seconds = max(seconds, 8 * bar_of(info))
    best = None
    for s in secs or [{"start": first}]:
        a = max(first, s["start"])
        b = a + seconds
        if b > dur:
            continue
        inside = [x for x in secs if x["start"] < b and x["end"] > a]
        energy = sum(x["energy"] * (min(b, x["end"]) - max(a, x["start"])) for x in inside) / seconds
        edge_vocals = sum(bool(x["vocals"]) for x in (inside[:1] + inside[-1:]))
        value = energy - 0.15 * edge_vocals  # strong middle, quiet-voiced edges
        if best is None or value > best[0]:
            best = (value, a, b)
    if best is None:
        return round(first, 3), round(dur, 3)
    return round(snap(info, best[1]), 3), round(snap(info, best[2]), 3)


def section_at(info, a, b):
    secs = info.get("sections") or []
    if not secs:
        return None
    return max(secs, key=lambda s: min(b, s["end"]) - max(a, s["start"]))


def regions(clips, lib, bpm, k, loop=False):
    """Source ranges actually heard during transition k."""
    items, trans = mixer.plan(clips, lib, bpm, loop)
    a, b, sec = items[k], items[(k + 1) % len(items)], trans[k]["sec"]
    return ((max(0, a["src"][1] - sec * a["rate"]), a["src"][1]),
            (b["src"][0], b["src"][0] + sec * b["rate"]), trans[k])


def vocals_in(info, span):
    """Measured on the region itself when the stem model is there, else the section estimate, else None."""
    v = sections.region_vocals(info["id"], library.wav_path(info["id"]), *span)
    if v is not None:
        return v
    s = section_at(info, *span)
    return None if not s or s["vocals"] is None else float(s["vocals"])


def decide(a, b, va, vb, mode, matched, allow_overlap, stems_ok):
    """Pick the style. Returns (style, reasons)."""
    why = []
    clash = None if va is None or vb is None else (va > 0.2 and vb > 0.2)
    ks, kd = key_score(a["camelot"], b["camelot"])
    sa, sb = a.get("_out"), b.get("_in")
    if not matched:
        return "echo", ["tempos too far apart to beatmatch"]
    if mode != "auto":
        style = mode
        why.append("your chosen mode")
    elif ks < 50:
        style = "filter"
        why.append(kd)
    elif b.get("energy", 5) - a.get("energy", 5) >= 2:
        style = "lift"
        why.append("energy steps up")
    elif sa and sb and "drums" in (sa["label"], sb["label"]) and stems_ok:
        style = "drums_first"
        why.append("drum-only section available")
    elif va is not None and vb is not None and va < 0.05 and vb < 0.05:
        style = "long"
        why.append("both sides instrumental")
    else:
        style = "blend"
        why.append(kd)
    if not allow_overlap and style in mixer.OVERLAPS_VOCALS and clash is not False:
        safer = "stems" if stems_ok else "echo"
        why.append(("vocals on both sides" if clash else "vocals unknown") +
                   f": using {'a stem swap' if safer == 'stems' else 'an echo out'} instead")
        style = safer
    return style, why


def score(a, b, style, va, vb, matched):
    ks, kd = key_score(a["camelot"], b["camelot"])
    both = None if va is None or vb is None else min(va, vb)
    if style in ("stems", "echo", "lift", "cut"):
        vocal = 95 if style != "cut" else 90   # the two voices are never layered
    elif both is None:
        vocal = None
    else:
        vocal = round(100 * (1 - both))
    s = {"bpm": bpm_score(a["bpm"], b["bpm"]) if matched else 25, "harmonic": ks, "vocal": vocal,
         "energy": energy_score(a.get("energy", 5), b.get("energy", 5))}
    parts = [(s["bpm"], .3), (s["harmonic"], .25), (s["vocal"], .3), (s["energy"], .15)]
    s["overall"] = round(sum(v * w for v, w in parts if v is not None) / sum(w for v, w in parts if v is not None))
    s["key_note"] = kd
    return s


def advice(trans):
    tips = []
    for i, t in enumerate(trans, 1):
        s = t["scores"]
        if s["harmonic"] < 50:
            tips.append(f"Transition {i}: {s['key_note']}. Reorder, or keep the blend short.")
        if s["bpm"] < 50:
            tips.append(f"Transition {i}: tempos are far apart. Put a song with a middle tempo between them.")
        if s["vocal"] is not None and s["vocal"] < 70:
            tips.append(f"Transition {i}: voices overlap. Try Vocal-safe or Echo Out.")
        if s["vocal"] is None:
            tips.append(f"Transition {i}: vocals could not be checked (stem model not available).")
        if s["energy"] < 60:
            tips.append(f"Transition {i}: big energy change. Consider another order.")
    return tips


def summarise(trans):
    if not trans:
        return {"scores": {}, "tips": []}
    out = {}
    for k in ("bpm", "harmonic", "vocal", "energy", "overall"):
        vals = [t["scores"][k] for t in trans if t["scores"][k] is not None]
        out[k] = round(sum(vals) / len(vals)) if vals else None
    return {"scores": out, "tips": advice(trans)}


def analyse_set(clips, bpm, styles=None, progress=lambda f, m: None):
    """Score a set as it stands. `styles` is what was really rendered, if known."""
    lib = library.load()
    mixer.validate(clips, lib)
    out = []
    for k in range(len(clips) - 1):
        GOV.check()
        progress(k / max(1, len(clips) - 1), f"Checking transition {k + 1}")
        ra, rb, tr = regions(clips, lib, bpm, k)
        a, b = lib[clips[k]["track"]], lib[clips[k + 1]["track"]]
        va, vb = vocals_in(a, ra), vocals_in(b, rb)
        style = styles[k] if styles else tr["style"]
        out.append({"style": style, "scores": score(a, b, style, va, vb, tr["matched"]),
                    "out": [round(x, 2) for x in ra], "in": [round(x, 2) for x in rb]})
    return out


def ai_mix(clips, bpm=0, mode="auto", keep_order=False, allow_overlap=False, minutes=0, progress=lambda f, m: None, loop=False):
    """clips: [{track, start?, end?}]. Ranges the user picked are never changed. Returns a proposal to review."""
    if len(clips) < 2:
        raise ValueError("AI Mix needs at least two songs")
    if mode not in models.STYLES:
        raise ValueError("Unknown mix mode")
    infos = []
    for i, c in enumerate(clips):
        GOV.check()
        if c.get("track") not in library.load():
            raise ValueError("A song in the selection was removed")
        progress(0.4 * i / len(clips), f"Reading sections {i + 1}/{len(clips)}")
        infos.append(library.ensure_sections(c["track"]))
    seq = list(range(len(clips))) if keep_order else order(infos)
    clips, infos = [clips[i] for i in seq], [infos[i] for i in seq]
    bpm = float(bpm) or sorted(i["bpm"] for i in infos)[len(infos) // 2]
    per_song = minutes * 60 / len(clips) if minutes else None
    out = []
    for c, info in zip(clips, infos):
        if c.get("start") is not None and c.get("end") is not None:
            start, end = c["start"], c["end"]
        else:
            start, end = choose_range(info, per_song)
        out.append({"track": info["id"], "start": start, "end": end, "style": "blend", "bars": 16})
    lib = library.load()
    stems_ok = models.installed("demucs_mlx")
    chosen = []
    count = len(out) if loop else len(out) - 1
    for k in range(count):
        GOV.check()
        j = (k + 1) % len(out)
        progress(0.4 + 0.6 * k / count, f"Planning transition {k + 1}/{count}")
        a, b = dict(infos[k]), dict(infos[j])
        out[k]["style"] = mode if mode != "auto" else "blend"
        out[k]["bars"] = mixer.DEFAULT_BARS.get(out[k]["style"], 16)
        ra, rb, tr = regions(out, lib, bpm, k, loop)
        a["_out"], b["_in"] = section_at(a, *ra), section_at(b, *rb)
        va, vb = vocals_in(a, ra), vocals_in(b, rb)
        style, why = decide(a, b, va, vb, mode, tr["matched"], allow_overlap, stems_ok)
        out[k].update(style=style, bars=mixer.DEFAULT_BARS[style])
        ra, rb, tr = regions(out, lib, bpm, k, loop)  # length depends on the style
        va, vb = vocals_in(a, ra), vocals_in(b, rb)
        s = score(a, b, style, va, vb, tr["matched"])
        chosen.append({"style": style, "bars": out[k]["bars"], "why": why, "scores": s,
                       "out": [round(x, 2) for x in ra], "in": [round(x, 2) for x in rb]})
    items, trans = mixer.plan(out, lib, bpm, loop)
    length = sum((i["src"][1] - i["src"][0]) / i["rate"] for i in items) - sum(t["sec"] for t in trans)
    return dict(clips=out, bpm=round(bpm, 2), transitions=chosen, seconds=round(length), **summarise(chosen))
