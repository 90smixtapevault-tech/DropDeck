"""Playlists: plan and render once while resting often, then just play the file (almost no load).
Also keeps the Mac from idle-sleeping while music is playing."""
import hashlib, json, os, subprocess
from . import db, library, mixer, planner
from .core import HOME, IS_MAC

FOLDER = HOME / "playback"
FOLDER.mkdir(parents=True, exist_ok=True)
KEEP = 3          # rendered playlists kept on disk (about 600 MB per hour each)
VERSION = 1       # bump when rendering changes, so old files are not reused
_awake = None


def build(playlist_id, loop=False, reorder=False, allow_overlap=False, progress=lambda f, m: None):
    pl = next((p for p in db.playlists() if p["id"] == playlist_id), None)
    if not pl or len(pl["tracks"]) < 2:
        raise ValueError("A playlist needs at least two songs")
    lib = library.load()
    # anything that would change the sound is part of the key
    key = hashlib.sha1(json.dumps([VERSION, loop, reorder, allow_overlap,
                                   [(t, lib[t].get("sections")) for t in pl["tracks"]]]).encode()).hexdigest()
    hit = db.get("play:" + key)
    if hit and (FOLDER / hit["file"]).exists():
        os.utime(FOLDER / hit["file"])
        progress(1, "Playlist mix ready (reused)")
        return dict(hit, reused=True)
    plan = planner.ai_mix([{"track": t} for t in pl["tracks"]], keep_order=not reorder, allow_overlap=allow_overlap,
                          loop=loop, progress=lambda f, m: progress(f * .3, m))
    out, marks = mixer.export(plan["clips"], plan["bpm"], "play", lambda f, m: progress(.3 + f * .7, m),
                              loop=loop, folder=FOLDER)
    lib = library.load()   # sections may have been filled in while planning
    key = hashlib.sha1(json.dumps([VERSION, loop, reorder, allow_overlap,
                                   [(t, lib[t].get("sections")) for t in pl["tracks"]]]).encode()).hexdigest()
    result = {"file": out.name, "loop": loop, "tracklist": [[mixer.stamp(s), t, u] for s, t, u in marks],
              "report": {"scores": plan["scores"], "tips": plan["tips"]}}
    db.put("play:" + key, result)
    prune()
    progress(1, "Playlist mix ready")
    return result


def prune():
    files = sorted(FOLDER.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[KEEP:]:
        for f in FOLDER.glob(old.stem + "*"):
            f.unlink(missing_ok=True)


def awake(on):
    """caffeinate -i stops idle sleep (the screen may still turn off); -w ends it if the app quits."""
    global _awake
    if _awake and (not on or _awake.poll() is not None):
        _awake.terminate()
        _awake.wait()
        _awake = None
    if on and not _awake and IS_MAC:
        _awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
    return _awake is not None
