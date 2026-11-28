"""Library database, crates, AI Mix, vocal-clash rules, quality report and export plugins."""
import io, os, sys, tempfile, time, json
from pathlib import Path
tmp = Path(tempfile.mkdtemp())
os.environ["DROPDECK_HOME"] = str(tmp / "home")
os.environ["DROPDECK_OUTPUT"] = str(tmp / "out")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from dropdeck.core import SR, GOV, write_wav, decode
from dropdeck.server import app, TOKEN
from dropdeck import mixer, models, library, planner, sections, db

assert GOV.mode == "quiet"
GOV.mode = "performance"


def song(bpm, freq, gain, secs=100):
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
    x[: SR * 15] *= .4
    x[-SR * 15:] *= .4
    return np.stack([x, x], 1) * gain


c = app.test_client()
H = {"X-Token": TOKEN}


def wait(r):
    assert r.status_code == 200, r.json
    while True:
        j = next(j for j in c.get("/api/state", headers=H).json["jobs"] if j["id"] == r.json["job"])
        if j["state"] not in ("queued", "running"):
            assert j["state"] == "done", j
            return j.get("result")
        time.sleep(.1)


ids = []
for n, (bpm, f, g) in enumerate(((124, 220, .4), (126, 330, .6), (125, 247, .9), (127, 262, .7))):
    write_wav(tmp / f"{n}.wav", song(bpm, f, g))
    ids.append(library.add(tmp / f"{n}.wav"))
info = library.load()[ids[0]]
assert info["sections"][0]["label"] == "intro" and info["sections"][-1]["label"] == "outro", info["sections"]
assert info["sections"][0]["vocals"] is None  # no stem model here: unknown, never guessed

# unchanged files are not analysed again
real = models.beats
models.beats = lambda *a: (_ for _ in ()).throw(AssertionError("re-analysed"))
assert library.add(tmp / "0.wav") == ids[0]
models.beats = real

# crates, notes, favorites, cues, section edits
st = c.get("/api/state", headers=H).json
assert {"90s Dance", "Freestyle", "Eurodance", "MTV Mixes", "Favorites", "Summer Mixes"} <= {x["name"] for x in st["crates"]}
c.post("/api/crates", json={"name": "Mine"}, headers=H)
cid = [x for x in db.crates() if x["name"] == "Mine"][0]["id"]
c.post(f"/api/crates/{cid}/{ids[0]}", json={"member": True}, headers=H)
c.post(f"/api/track/{ids[0]}", headers=H, json={"notes": "opener", "favorites": [[1, 9]], "cues": [4],
                                                "section": {"index": 0, "label": "drums"}})
t = library.load()[ids[0]]
assert (t["notes"], t["favorites"], t["cues"], t["sections"][0]["label"]) == ("opener", [[1, 9]], [4], "drums")
assert [x for x in db.crates() if x["id"] == cid][0]["tracks"] == [ids[0]]
assert st["stats"]["cpu"] is not None

# Camelot rules
assert [planner.key_score("8A", b)[0] for b in ("8A", "8B", "9A", "7A", "10A", "2B")] == [100, 90, 88, 88, 65, 30]
assert planner.key_score("12A", "1A")[0] == 88

# AI Mix without a stem model: vocals unknown, so nothing that could layer voices is chosen
r = wait(c.post("/api/aimix", headers=H, json={"clips": [{"track": i} for i in ids]}))
print([(x["style"], x["scores"]["overall"]) for x in r["transitions"]], r["seconds"])
assert sorted(x["track"] for x in r["clips"]) == sorted(ids)
assert all(x["style"] not in mixer.OVERLAPS_VOCALS for x in r["transitions"]), r["transitions"]
res = wait(c.post("/api/render", headers=H, json={"clips": r["clips"], "bpm": r["bpm"], "format": "mp3"}))
assert res["report"]["scores"]["overall"] > 0
stem = Path(res["file"]).stem
for suffix in (".txt", "-chapters.txt", ".cue"):
    assert (tmp / "out" / (stem + suffix)).exists(), suffix
assert db.history(ids[0])

# with a stem model: vocals on both sides must never be layered unless allowed
models.installed = lambda m: m == "demucs_mlx"
models.stems = lambda x, gov=True: {"drums": x * .2, "bass": x * .2, "other": x * .2, "vocals": x * .4}
for i in ids:
    library.ensure_sections(i)
assert library.load()[ids[1]]["sections"][1]["vocals"] is True
for mode in ("auto", "long", "club", "radio", "megamix"):
    p = planner.ai_mix([{"track": i} for i in ids], mode=mode)
    assert all(x["style"] not in mixer.OVERLAPS_VOCALS and x["scores"]["vocal"] >= 90 for x in p["transitions"]), (mode, p)
p = planner.ai_mix([{"track": i} for i in ids], mode="long", allow_overlap=True)
assert any(x["style"] == "long" and x["scores"]["vocal"] < 50 for x in p["transitions"]) and p["tips"]

# the user's own picks are never moved; keep_order is respected; target length is roughly met
picks = [{"track": ids[2], "start": 20.0, "end": 60.0}, {"track": ids[0], "start": 10.0, "end": 50.0}]
p = planner.ai_mix(picks, keep_order=True)
assert [(x["track"], x["start"], x["end"]) for x in p["clips"]] == [(ids[2], 20.0, 60.0), (ids[0], 10.0, 50.0)]
p = planner.ai_mix([{"track": i} for i in ids], minutes=4)
print("asked 240s, planned", p["seconds"])
assert 170 < p["seconds"] < 310

# every transition style starts as A and ends as B
a, b = song(126, 220, 1, 16), song(126, 330, 1, 16)
for style in mixer.DEFAULT_BARS:
    if style == "cut":
        continue
    out, used = mixer.transition(a, b, style, 126)
    assert used == style and len(out) == len(a) and np.isfinite(out).all(), style
    assert np.abs(out[:1000] - a[:1000]).max() < .08 and np.abs(out[-1000:] - b[-1000:]).max() < .08, style
models.stems = lambda x, gov=True: None
assert mixer.transition(a, b, "stems", 126)[1] == "echo"
s1 = c.get("/api/state", headers=H).json
assert c.get(f"/api/state?rev={s1['rev']}", headers=H).json["tracks"] is None
# playlists: saved in order, auto-mixed, reused, and the loop point is continuous
from dropdeck import playback
models.installed = lambda m: False
pid = c.post("/api/playlists", headers=H, json={"name": "Road", "tracks": ids[:3]}).json["id"]
assert db.playlists()[0]["tracks"] == ids[:3]
first = wait(c.post(f"/api/playlists/{pid}/play", headers=H, json={"loop": True}))
assert [x[1] for x in first["tracklist"]] == [library.load()[i]["title"] for i in ids[:3]]
again = wait(c.post(f"/api/playlists/{pid}/play", headers=H, json={"loop": True}))
assert again["reused"] and again["file"] == first["file"]
assert c.get(f"/api/playback/{first['file']}?token={TOKEN}").status_code == 200
straight = wait(c.post(f"/api/playlists/{pid}/play", headers=H, json={"loop": False}))
assert straight["file"] != first["file"]
x = decode(playback.FOLDER / first["file"])
jump = np.abs(x[0] - x[-1]).max()
usual = np.percentile(np.abs(np.diff(x[:SR * 5], axis=0)), 99.99)
print("loop seam jump", round(float(jump), 4), "normal sample step", round(float(usual), 4))
assert jump <= max(usual * 2, .02)
assert np.abs(x[-SR:]).max() > .05, "a looping mix must not fade out"
# every looping transition style keeps the seam continuous
for style in mixer.DEFAULT_BARS:
    clips = [{"track": i, "start": 20, "end": 60, "style": style, "bars": 4} for i in ids[:2]]
    parts = []
    mixer.render(clips, 125, parts.append, loop=True)
    y = np.concatenate(parts)
    assert np.abs(y[0] - y[-1]).max() <= .1, (style, float(np.abs(y[0] - y[-1]).max()))
# idle-sleep prevention starts only on a Mac, and stops again
assert c.post("/api/awake", headers=H, json={"on": True}).json == {"awake": sys.platform == "darwin"}
assert c.post("/api/awake", headers=H, json={"on": False}).json == {"awake": False}
c.delete(f"/api/playlists/{pid}", headers=H)
assert db.playlists() == []
print("V2 PASSED")
