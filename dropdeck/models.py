"""Wrappers around the downloadable models, each with a plain-DSP fallback."""
import hashlib, importlib.util, json, re, tempfile
from pathlib import Path
import numpy as np
from scipy.signal import butter, sosfiltfilt, stft
from .core import SR, HOME, GOV, write_wav

LLM_REPO = "mlx-community/Qwen3.5-4B-MLX-4bit"
STEM_NAMES = ("drums", "bass", "other", "vocals")
_loaded = {}
errors = {}


def installed(mod):
    return importlib.util.find_spec(mod) is not None


def status():
    ready = _read_ready()
    return {k: {"installed": installed(m), "ready": ready.get(k, False), "error": errors.get(k, "")}
            for k, m in (("stems", "demucs_mlx"), ("beats", "beat_this"), ("director", "mlx_lm"))}


def _read_ready():
    try:
        return json.loads((HOME / "models.json").read_text())
    except Exception:
        return {}


def _mark(name):
    d = _read_ready()
    d[name] = True
    (HOME / "models.json").write_text(json.dumps(d))


def separator():
    if "stems" not in _loaded:
        from demucs_mlx import Separator
        _loaded["stems"] = Separator()
        _mark("stems")
    return _loaded["stems"]


def beat_model():
    if "beats" not in _loaded:
        import torch
        from beat_this.inference import Audio2Beats
        torch.set_num_threads(2)
        # the beat model is small: in quiet mode keep it off the GPU
        dev = "mps" if torch.backends.mps.is_available() and GOV.mode != "quiet" else "cpu"
        _loaded["beats"] = Audio2Beats(checkpoint_path="final0", device=dev, dbn=False)
        _mark("beats")
    return _loaded["beats"]


def llm():
    if "director" not in _loaded:
        from mlx_lm import load
        _loaded["director"] = load(LLM_REPO)
        _mark("director")
    return _loaded["director"]


def download_all(progress):
    for i, (name, fn) in enumerate((("beats", beat_model), ("stems", separator), ("director", llm))):
        progress(i / 3, f"Downloading / loading {name} model")
        try:
            GOV.run(fn)
            errors.pop(name, None)
        except ImportError as e:
            errors[name] = f"not installed ({e.name})"
        except Exception as e:
            errors[name] = str(e)[:300]
    progress(1, "Done" if not errors else "Finished with problems: " + ", ".join(errors))


# ---------- beats ----------
def beats(mono, sr=SR):
    """returns (beat_times, downbeat_times, engine_name)"""
    if installed("beat_this"):
        try:
            b, d = beat_model()(mono, sr)
            if len(b) > 8:
                return np.asarray(b, float), np.asarray(d, float), "beat_this"
        except Exception as e:
            errors["beats"] = str(e)[:300]
    return (*_dsp_beats(mono, sr), "basic")


def _dsp_beats(x, sr):
    hop, n = 441, 2048
    _, _, Z = stft(x, sr, nperseg=n, noverlap=n - hop, boundary="zeros", padded=True)
    mag = np.log1p(100 * np.abs(Z))
    flux = np.maximum(np.diff(mag, axis=1, prepend=0), 0)
    onset = flux.mean(0)
    low = flux[: int(150 * n / sr) + 1].mean(0)
    onset = np.maximum(onset - np.convolve(onset, np.ones(50) / 50, "same"), 0)
    fps = sr / hop
    dur = len(x) / sr
    t = np.arange(len(onset))

    def comb(bpm):
        period = 60 * fps / bpm
        phases = np.arange(0, period, 1.0)
        grid = np.arange(0, len(onset) - period, period)
        if not len(grid):
            return 0, 0
        scores = np.interp(grid[None, :] + phases[:, None], t, onset).mean(1)
        i = int(scores.argmax())
        return scores[i] * np.exp(-0.5 * (np.log2(bpm / 122) / 0.8) ** 2), phases[i]

    coarse = max(np.arange(70, 180, 0.5), key=lambda b: comb(b)[0])
    bpm = max(np.arange(coarse - 0.5, coarse + 0.5, 0.02), key=lambda b: comb(b)[0])
    phase = comb(bpm)[1] / fps
    bt = np.arange(phase, dur, 60 / bpm)
    strength = [np.interp(bt[k::4] * fps, t, low).mean() if len(bt[k::4]) else 0 for k in range(4)]
    return bt, bt[int(np.argmax(strength))::4]


# ---------- stems ----------
def stems(audio, gov=True):
    """dict of 4 stems matching audio's length, or None when the model is unavailable."""
    if not installed("demucs_mlx"):
        return None
    key = hashlib.sha1(audio.tobytes()).hexdigest()
    cache = HOME / "cache" / f"{key}.npz"
    if cache.exists():
        with np.load(cache) as z:
            return {k: z[k].astype(np.float32) for k in STEM_NAMES}

    def work():
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "window.wav"
            write_wav(wav, audio)
            _, out = separator().separate_audio_file(str(wav))
            res = {}
            for k in STEM_NAMES:
                a = np.array(out[k], dtype=np.float32)
                if a.shape[0] == 2 and a.shape[1] != 2:
                    a = a.T
                fixed = np.zeros_like(audio)
                m = min(len(a), len(audio))
                fixed[:m] = a[:m]
                res[k] = fixed
            return res
    try:
        res = GOV.run(work)
    except Exception as e:
        from .core import Cancelled
        if isinstance(e, Cancelled):
            raise
        errors["stems"] = str(e)[:300]
        return None
    # give whatever the model dropped back to "other" so the stems sum to the original
    res["other"] += audio - sum(res.values())
    np.savez(cache, **{k: v.astype(np.float16) for k, v in res.items()})
    return res


def low_high(x, hz=180):
    low = sosfiltfilt(butter(4, hz, "low", fs=SR, output="sos"), x, axis=0).astype(np.float32)
    return low, x - low


# ---------- director (text instructions -> transition settings) ----------
STYLES = ("auto", "blend", "long", "club", "radio", "megamix", "echo", "filter", "cut", "drums_first", "lift", "stems")


def direct(instruction, clips):
    """clips: list of descriptions. Returns (plan for len-1 transitions, engine)."""
    n = len(clips) - 1
    if installed("mlx_lm") and _read_ready().get("director"):
        try:
            from mlx_lm import generate
            model, tok = llm()
            sys = ("You plan DJ transitions. Styles: blend (smooth), long, club, radio, megamix, echo (echo out), "
                   "filter (filter sweep), cut (quick cut), drums_first (drum mix), lift (energy lift), "
                   "stems (vocal-safe), auto. bars is 4, 8, 16 or 32. "
                   f"Reply with ONLY a JSON array of exactly {n} objects like "
                   '{"style":"blend","bars":16}, one per transition in order.')
            user = "Tracks in order:\n" + "\n".join(f"{i+1}. {c}" for i, c in enumerate(clips)) + \
                   f"\nInstruction: {instruction}"
            prompt = tok.apply_chat_template([{"role": "system", "content": sys}, {"role": "user", "content": user}],
                                             add_generation_prompt=True, enable_thinking=False, tokenize=False)
            text = GOV.run(generate, model, tok, prompt=prompt, max_tokens=60 + 25 * n, verbose=False)
            raw = json.loads(re.search(r"\[.*\]", text, re.S).group(0))
            if len(raw) == n:
                return [_clean(r) for r in raw], "local AI model"
        except Exception as e:
            errors["director"] = str(e)[:300]
    return _keywords(instruction, n), "keyword rules"


def _clean(r):
    style = r.get("style") if r.get("style") in STYLES else "auto"
    try:
        bars = min((4, 8, 16, 32), key=lambda b: abs(b - int(r.get("bars", 16))))
    except (TypeError, ValueError):
        bars = 16
    return {"style": style, "bars": bars}


def _keywords(text, n):
    t = text.lower()
    style = "auto"
    for name, words in (("lift", ("lift", "energy", "build")), ("megamix", ("megamix",)), ("club", ("club",)),
                        ("radio", ("radio",)), ("long", ("long blend",)), ("echo", ("echo",)), ("filter", ("filter", "sweep")), ("drums_first", ("drum",)),
                        ("stems", ("vocal", "acapella", "stem")), ("cut", ("cut", "hard", "slam")),
                        ("blend", ("smooth", "blend", "seamless"))):
        if any(w in t for w in words):
            style = name
            break
    m = re.search(r"(\d+)\s*bar", t)
    bars = int(m.group(1)) if m else 32 if "long" in t else 8 if any(w in t for w in ("short", "quick", "fast")) else 16
    return [_clean({"style": style, "bars": bars}) for _ in range(n)]
