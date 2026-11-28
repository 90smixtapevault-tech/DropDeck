"""Checks the real models and (optionally) live share links. Fails loudly if a fallback was used."""
import os, platform, shutil, tempfile, time
import numpy as np
from . import models, importers
from .core import SR, GOV, thermal_state


def run():
    GOV.mode = "fast"
    failed = []

    def check(name, fn):
        t = time.time()
        try:
            detail = fn()
            print(f"PASS {name} ({time.time() - t:.1f}s) {detail or ''}", flush=True)
        except Exception as e:
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}", flush=True)

    def download():
        models.download_all(lambda f, m: print("    ", m, flush=True))
        assert not models.errors, models.errors

    def tone(secs):
        x = np.random.default_rng(1).normal(0, .02, SR * secs).astype(np.float32)
        for i in range(secs * 2):  # 120 BPM clicks
            a = i * SR // 2
            x[a:a + 2000] += np.sin(np.arange(2000) * 2 * np.pi * 70 / SR).astype(np.float32) * .8
        return np.stack([x, x], 1)

    def beats():
        b, _, engine = models.beats(tone(30)[::2, 0], SR // 2)
        assert engine == "beat_this", f"fell back: {models.errors.get('beats')}"
        return f"{len(b)} beats"

    def stems():
        x = tone(20)
        s = models.stems(x)
        assert s is not None, models.errors.get("stems", "not installed")
        assert all(v.shape == x.shape and np.isfinite(v).all() for v in s.values())

    def director():
        plan, engine = models.direct("long smooth blends", ["A (124 bpm)", "B (126 bpm)"])
        assert engine == "local AI model", f"fell back: {models.errors.get('director')}"
        return plan

    print(platform.platform(), platform.machine(), "thermal state:", thermal_state())
    check("model download", download)
    check("beat model", beats)
    check("stem model", stems)
    check("instruction model", director)
    for var in ("DRIVE_TEST_LINK", "DROPBOX_TEST_LINK"):
        link = os.environ.get(var)
        if not link:
            print(f"SKIP {var}: no link given")
            continue

        def fetch(link=link):
            files = importers.fetch_link(link)
            shutil.rmtree(files[0].parent, ignore_errors=True)
            return f"{len(files)} file(s)"
        check(var, fetch)
    print("FAILED: " + ", ".join(failed) if failed else "SELFTEST PASSED")
    return 1 if failed else 0
