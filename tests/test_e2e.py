"""End-to-end test through the HTTP API with synthetic tracks. Run: python tests/test_e2e.py"""
import io, os, sys, tempfile, time, zipfile, plistlib
from pathlib import Path
tmp = Path(tempfile.mkdtemp())
os.environ["DROPDECK_HOME"] = str(tmp / "home")
os.environ["DROPDECK_OUTPUT"] = str(tmp / "out")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from dropdeck.core import SR, write_wav, decode, run_ffmpeg
from dropdeck.server import app, TOKEN
from dropdeck import mixer, models, library, importers


def song(bpm, freq, secs=90):
    x = np.zeros(SR * secs, np.float32)
    beat = SR * 60 / bpm
    t = np.arange(int(SR * .12)) / SR
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 30)
    for i in range(int(len(x) / beat)):
        a = int(i * beat)
        m = min(len(kick), len(x) - a)
        x[a:a + m] += kick[:m] * (.9 if i % 4 == 0 else .5)
    tt = np.arange(len(x)) / SR
    x += .08 * (np.sin(2 * np.pi * freq * tt) + np.sin(2 * np.pi * freq * 1.5 * tt))
    return np.stack([x, x], 1)


folder = tmp / "music"
folder.mkdir()
for name, bpm, f in (("a", 124, 220), ("b", 128, 247), ("c", 90, 262)):
    write_wav(tmp / f"{name}.wav", song(bpm, f))
    run_ffmpeg(["-i", str(tmp / f"{name}.wav"), "-b:a", "192k", str(folder / f"{name}.mp3")])

c = app.test_client()
H = {"X-Token": TOKEN}


def wait(r):
    assert r.status_code == 200, r.json
    while True:
        j = next(j for j in c.get("/api/state", headers=H).json["jobs"] if j["id"] == r.json["job"])
        if j["state"] not in ("queued", "running"):
            assert j["state"] == "done", j
            return j.get("result")
        time.sleep(.2)


assert c.get("/api/state").status_code == 403
assert c.get("/api/state", headers=H, base_url="http://evil.example").status_code == 403
c.post("/api/mode", json={"mode": "performance"}, headers=H)
wait(c.post("/api/folder", json={"path": str(folder)}, headers=H))
tr = {t["title"]: t for t in c.get("/api/state", headers=H).json["tracks"]}
assert len(tr) == 3
for name, bpm in (("a", 124), ("b", 128), ("c", 90)):
    print(name, "detected", tr[name]["bpm"], "expected", bpm, tr[name]["engine"])
    assert abs(tr[name]["bpm"] - bpm) < 1

# upload path
wait(c.post("/api/upload", headers=H, data={"files": (io.BytesIO((folder / "a.mp3").read_bytes()), "again.mp3")}))

clips = [{"track": tr[n]["id"], "start": 20, "end": 55, "style": s, "bars": 8}
         for n, s in (("a", "blend"), ("b", "filter"), ("a", "stems"), ("c", "auto"), ("b", "cut"), ("a", "auto"))]
for fmt in ("mp3", "wav"):
    res = wait(c.post("/api/render", json={"clips": clips, "bpm": 126, "format": fmt}, headers=H))
    audio = decode(tmp / "out" / res["file"])
    print(fmt, f"{len(audio) / SR:.1f}s", "peak", round(float(np.abs(audio).max()), 3), res["tracklist"])
    assert 150 < len(audio) / SR < 280 and np.isfinite(audio).all() and np.abs(audio).max() <= 1.01
    assert c.get(f"/api/mix/{res['file']}?token={TOKEN}").status_code == 200
wait(c.post("/api/preview", json={"clips": clips, "bpm": 126, "index": 0}, headers=H))
assert c.get(f"/api/preview.wav?token={TOKEN}").status_code == 200
r = wait(c.post("/api/direct", json={"clips": clips, "instruction": "long smooth blends"}, headers=H))
assert r["plan"][0] == {"style": "blend", "bars": 32}, r
assert c.post("/api/render", json={"clips": []}, headers=H).status_code == 400

# transitions start as A and end as B; stem styles tested with a stand-in separator
real = models.stems
models.stems = lambda x: {k: x / 4 for k in models.STEM_NAMES}
a, b = song(126, 220, 16), song(126, 330, 16)
for style in ("blend", "stems", "drums_first", "filter", "echo"):
    out, used = mixer.transition(a, b, style, 126)
    assert used == style and len(out) == len(a) and np.isfinite(out).all()
    start_err = np.abs(out[:2000] - a[:2000]).max()
    end_err = np.abs(out[-2000:] - b[-2000:]).max()
    print(style, "start err", round(float(start_err), 3), "end err", round(float(end_err), 3))
    assert start_err < .08 and end_err < .08
models.stems = real

# Music library XML, and zip extraction cannot escape its folder
xml = tmp / "Library.xml"
xml.write_bytes(plistlib.dumps({"Tracks": {"1": {"Name": "A", "Artist": "Me", "Location": (folder / "a.mp3").as_uri()},
                                           "2": {"Name": "P", "Location": "file:///x.m4p"}},
                                "Playlists": [{"Name": "Set", "Playlist Items": [{"Track ID": 1}, {"Track ID": 2}]}]}))
assert [t["title"] for t in importers.read_music_xml(xml)[0]["tracks"]] == ["Me - A"]
z = tmp / "z.zip"
with zipfile.ZipFile(z, "w") as zf:
    zf.writestr("../../evil.mp3", "x")
    zf.writestr("notes.txt", "x")
(tmp / "unz").mkdir()
importers._unzip_audio(z, tmp / "unz")
assert [p.name for p in (tmp / "unz").iterdir()] == ["evil.mp3"] and not (tmp.parent / "evil.mp3").exists()
for bad in ("http://dropbox.com/x", "https://dropbox.com.evil.com/x"):
    try:
        importers.fetch_link(bad)
        raise AssertionError(bad)
    except ValueError:
        pass
print("ALL PASSED")

# kicks from both songs must coincide inside a beatmatched overlap
lib = library.load()
items, trans = mixer.plan([dict(clips[0], bars=8), dict(clips[1])], lib, 126)
xa, xb = mixer.segment(items[0]), mixer.segment(items[1])
n = int(trans[0]["sec"] * SR)


def onsets(x):
    from scipy.signal import butter, sosfiltfilt
    e = np.abs(sosfiltfilt(butter(4, 100, "low", fs=SR, output="sos"), x[:, 0]))
    from scipy.signal import find_peaks
    return find_peaks(e, height=e.max() * .3, distance=int(SR * .3))[0] / SR


oa, ob = onsets(xa[-n:]), onsets(xb[:n])
off = np.array([np.min(np.abs(ob - t)) for t in oa[1:-1]])
print(f"beat alignment: median {np.median(off) * 1000:.1f} ms, worst {off.max() * 1000:.1f} ms")
assert np.median(off) < .03

# set persistence, and the stem wrapper against a stand-in with the documented demucs-mlx interface
c.post("/api/set", json={"clips": clips, "bpm": 126}, headers=H)
assert len(c.get("/api/set", headers=H).json["clips"]) == len(clips)


class Fake:
    def separate_audio_file(self, p):
        y = decode(p)
        return y.T, {k: y.T / 5 for k in models.STEM_NAMES}


models.installed = lambda m: True
models._loaded["stems"] = Fake()
s = models.stems(a)
assert all(v.shape == a.shape for v in s.values()) and np.abs(sum(s.values()) - a).max() < 1e-3
print("ALL PASSED (including alignment)")
