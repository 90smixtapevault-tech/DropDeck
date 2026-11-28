"""Checks the real models and (optionally) live share links. Fails loudly if a fallback was used."""
import os, platform, shutil, tempfile, time
import numpy as np
from . import models, importers, library, mixer, planner, stats, playback, db
from .core import SR, GOV, thermal_state, write_wav


def run():
    GOV.mode = "performance"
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
        # the leftover is added to "other", so also make sure the model itself separated something
        assert np.abs(s["drums"]).max() > .05, "drum stem is silent on a click track"

    def director():
        plan, engine = models.direct("long smooth blends", ["A (124 bpm)", "B (126 bpm)"])
        assert engine == "local AI model", f"fell back: {models.errors.get('director')}"
        return plan

    def full_mix():
        with tempfile.TemporaryDirectory() as td:
            wav = os.path.join(td, "song.wav")
            write_wav(wav, tone(60))
            tid = library.add(wav, "selftest")
            try:
                clip = {"track": tid, "start": 10, "end": 40, "style": "stems", "bars": 4}
                out, marks = mixer.export([dict(clip), dict(clip)], 120, "mp3")
                size = out.stat().st_size
                out.unlink()
                out.with_suffix(".txt").unlink()
                assert marks[1][2] == "stems", f"fell back to {marks[1][2]}: {models.errors}"
                return f"{size} byte mp3, engine {library.load()[tid]['engine']}"
            finally:
                library.remove(tid)

    def ai_mix():
        with tempfile.TemporaryDirectory() as td:
            ids = []
            for n, gain in enumerate((.6, .8, 1.0)):
                wav = os.path.join(td, f"{n}.wav")
                write_wav(wav, tone(60 + n) * gain)
                ids.append(library.add(wav, f"selftest {n}"))
            try:
                plan = planner.ai_mix([{"track": i} for i in ids])
                assert len(plan["transitions"]) == 2 and plan["scores"]["vocal"] is not None, plan
                assert all(library.load()[i]["sections"][0]["vocals"] is not None for i in ids)
                out, _ = mixer.export(plan["clips"], plan["bpm"], "mp3")
                for f in out.parent.glob(out.stem + "*"):
                    f.unlink()
                return [t["style"] for t in plan["transitions"]]
            finally:
                for i in ids:
                    library.remove(i)

    def playlist():
        with tempfile.TemporaryDirectory() as td:
            ids = []
            for n in range(2):
                wav = os.path.join(td, f"{n}.wav")
                write_wav(wav, tone(60 + n) * (.7 + .2 * n))
                ids.append(library.add(wav, f"selftest list {n}"))
            pid = db.save_playlist("selftest", ids)
            try:
                made = playback.build(pid, loop=True)
                assert (playback.FOLDER / made["file"]).stat().st_size > 1_000_000
                assert playback.build(pid, loop=True)["reused"]
                assert playback.awake(True), "caffeinate did not start"
                playback.awake(False)
                for f in playback.FOLDER.glob(made["file"][:-4] + "*"):
                    f.unlink()
            finally:
                db.delete_playlist(pid)
                for i in ids:
                    library.remove(i)

    def meters():
        s = stats.read()
        assert s["cpu"] is not None and s["heat"], s
        return s

    print(platform.platform(), platform.machine(), "thermal state:", thermal_state())
    check("model download", download)
    check("beat model", beats)
    check("stem model", stems)
    check("instruction model", director)
    check("stem-blended mix export", full_mix)
    check("AI Mix end to end", ai_mix)
    check("looping playlist", playlist)
    check("meters", meters)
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
