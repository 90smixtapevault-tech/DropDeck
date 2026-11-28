"""Local web server. Binds to 127.0.0.1 only and requires a per-launch token."""
import json, queue, secrets, shutil, subprocess, tempfile, threading, time, uuid
from pathlib import Path
from flask import Flask, request, jsonify, send_file, send_from_directory, abort
from .core import HOME, OUTPUT, GOV, IS_MAC, Cancelled, thermal_state
from . import library, mixer, models, importers, planner, stats, db, sections, playback

TOKEN = secrets.token_urlsafe(24)
STATIC = Path(__file__).parent / "static"
app = Flask(__name__, static_folder=None)
jobs, work = {}, queue.Queue()


def worker():
    """A single worker: heavy tasks never run side by side."""
    while True:
        jid, fn = work.get()
        job = jobs[jid]
        if job["state"] != "queued":
            continue
        GOV.cancel.clear()
        job["state"] = "running"

        def progress(f, msg):
            job.update(progress=f, message=msg)
        try:
            job["result"] = fn(progress)
            job.update(state="done", progress=1)
        except Cancelled:
            job.update(state="cancelled", message="Stopped")
        except Exception as e:
            job.update(state="error", message=str(e))


threading.Thread(target=worker, daemon=True).start()


def submit(label, fn):
    jid = uuid.uuid4().hex[:12]
    jobs[jid] = {"id": jid, "label": label, "state": "queued", "progress": 0, "message": "Waiting"}
    work.put((jid, fn))
    return jsonify(job=jid)


@app.before_request
def guard():
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.path.startswith("/api/"):
        given = request.headers.get("X-Token") or request.args.get("token", "")
        if not secrets.compare_digest(given.encode(), TOKEN.encode()):
            abort(403)


@app.errorhandler(ValueError)
def bad(e):
    return jsonify(error=str(e)), 400


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.get("/static/<path:name>")
def static_file(name):
    return send_from_directory(STATIC, name)


@app.get("/api/state")
def state():
    rev = db.revision
    same = request.args.get("rev") == str(rev)
    return jsonify(rev=rev, tracks=None if same else list(library.load().values()),
                   crates=None if same else db.crates(), playlists=None if same else db.playlists(), jobs=list(jobs.values())[-12:],
                   models=models.status(), stats=stats.read(), mode=GOV.mode, note=GOV.note, output=str(OUTPUT))


@app.post("/api/mode")
def mode():
    m = request.json.get("mode")
    if m not in GOV.MODES:
        raise ValueError("unknown mode")
    GOV.mode = m
    return jsonify(ok=True)


@app.post("/api/models")
def get_models():
    return submit("Models", lambda p: models.download_all(p))


@app.post("/api/cancel")
def cancel():
    for j in jobs.values():
        if j["state"] == "queued":
            j.update(state="cancelled", message="Stopped")
    GOV.cancel.set()
    return jsonify(ok=True)


def ingest(items, progress):
    skipped = []
    for i, (path, title) in enumerate(items):
        GOV.check()
        progress(i / len(items), f"Analysing {i + 1}/{len(items)}: {title or Path(path).stem}")
        try:
            library.add(path, title)
        except Cancelled:
            raise
        except Exception as e:
            skipped.append(f"{Path(path).name}: {e}")
    progress(1, f"Added {len(items) - len(skipped)}" + (f"; skipped {len(skipped)} - {skipped[0]}" if skipped else ""))
    return {"skipped": skipped}


@app.post("/api/upload")
def upload():
    dest = Path(tempfile.mkdtemp(dir=HOME / "incoming"))
    items = []
    for i, f in enumerate(request.files.getlist("files")):
        name = Path(f.filename or "track").name
        path = dest / f"{i:04d}{Path(name).suffix.lower()}"
        f.save(path)
        items.append((path, Path(name).stem))
    if not items:
        raise ValueError("No files received")

    def job(p):
        try:
            return ingest(items, p)
        finally:
            shutil.rmtree(dest, ignore_errors=True)
    return submit("Upload", job)


@app.get("/api/set")
def get_set():
    saved = db.get("set")
    if saved is None:
        try:  # version 1 kept the set in a file
            saved = json.loads((HOME / "set.json").read_text())
        except (OSError, ValueError):
            saved = {"clips": [], "bpm": ""}
    return jsonify(saved)


@app.post("/api/set")
def save_set():
    d = request.json
    db.put("set", {"clips": d.get("clips", []), "bpm": d.get("bpm") or ""})
    return jsonify(ok=True)


@app.post("/api/crates")
def new_crate():
    db.add_crate(request.json.get("name", ""))
    return jsonify(ok=True)


@app.delete("/api/crates/<int:cid>")
def drop_crate(cid):
    db.delete_crate(cid)
    return jsonify(ok=True)


@app.post("/api/crates/<int:cid>/<tid>")
def crate_member(cid, tid):
    db.crate_set(cid, tid, bool(request.json.get("member", True)))
    return jsonify(ok=True)


@app.post("/api/playlists")
def save_playlist():
    d = request.json
    return jsonify(id=db.save_playlist(d.get("name", ""), d.get("tracks", [])))


@app.delete("/api/playlists/<int:pid>")
def drop_playlist(pid):
    db.delete_playlist(pid)
    return jsonify(ok=True)


@app.post("/api/playlists/<int:pid>/play")
def play_playlist(pid):
    d = request.json
    return submit("Playlist", lambda p: playback.build(
        pid, bool(d.get("loop")), bool(d.get("reorder")), bool(d.get("allow_overlap")), p))


@app.get("/api/playback/<name>")
def playback_file(name):
    return send_from_directory(playback.FOLDER, name, conditional=True)


@app.post("/api/awake")
def awake():
    return jsonify(awake=playback.awake(bool(request.json.get("on"))))


@app.post("/api/track/<tid>")
def annotate(tid):
    info = library.load().get(tid)
    if not info:
        abort(404)
    d = request.json
    spans = d.get("favorites")
    if spans is not None:
        spans = [[float(a), float(b)] for a, b in spans][:50]
    cues = d.get("cues")
    if cues is not None:
        cues = sorted(float(c) for c in cues)[:64]
    db.annotate(tid, d.get("notes"), spans, cues)
    if d.get("section") is not None:  # the user corrects a section label
        i, label = int(d["section"]["index"]), d["section"]["label"]
        if label not in sections.LABELS or not 0 <= i < len(info.get("sections", [])):
            raise ValueError("Unknown section")
        info["sections"][i]["label"] = label
        db.save_track(info)
    return jsonify(ok=True)


@app.get("/api/history/<tid>")
def history(tid):
    return jsonify(history=db.history(tid))


@app.post("/api/aimix")
def aimix():
    d = request.json
    clips = d.get("clips") or []
    bpm = float(d.get("bpm") or 0)
    if bpm and not 60 <= bpm <= 200:
        raise ValueError("Set BPM must be between 60 and 200")
    if len(clips) < 2:
        raise ValueError("Tick at least two songs (or add two picks)")
    return submit("AI Mix", lambda p: planner.ai_mix(
        clips, bpm, d.get("style", "auto"), bool(d.get("keep_order")), bool(d.get("allow_overlap")),
        max(0.0, min(float(d.get("minutes") or 0), 600)), p, bool(d.get("loop"))))


@app.post("/api/choose-folder")
def choose_folder():
    if not IS_MAC:
        raise ValueError("Type the folder path instead")
    r = subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt "Choose a music folder")'],
                       capture_output=True, text=True)
    return jsonify(path=r.stdout.strip())  # empty when the dialog is cancelled


def prune_incoming(days=7):
    # analysis and stem results are kept; only leftover imports are cleared
    for p in (HOME / "incoming").iterdir():
        if time.time() - p.stat().st_mtime > days * 86400:
            shutil.rmtree(p) if p.is_dir() else p.unlink()


prune_incoming()


@app.post("/api/folder")
def folder():
    files = importers.scan_folder(request.json.get("path", "").strip().strip("'\""))
    if not files:
        raise ValueError("No audio files in that folder")
    return submit("Folder", lambda p: ingest([(f, None) for f in files], p))


@app.post("/api/link")
def link():
    url = request.json.get("url", "")

    def job(p):
        p(0, "Downloading from link")
        dest = Path(tempfile.mkdtemp(dir=HOME / "incoming"))
        try:
            return ingest([(f, None) for f in importers.fetch_link(url, dest)], p)
        finally:
            shutil.rmtree(dest, ignore_errors=True)
    return submit("Link", job)


@app.post("/api/itunes")
def itunes():
    f = request.files.get("library")
    if not f:
        raise ValueError("Choose the exported Library.xml")
    path = HOME / "incoming" / "Library.xml"
    f.save(path)
    try:
        lists = importers.read_music_xml(path)
    except Exception:
        raise ValueError("That is not a Music/iTunes library XML export")
    app.config["PLAYLISTS"] = lists
    return jsonify(playlists=[{"index": i, "name": p["name"], "count": len(p["tracks"])} for i, p in enumerate(lists)])


@app.post("/api/itunes/import")
def itunes_import():
    lists = app.config.get("PLAYLISTS", [])
    i = int(request.json.get("index", -1))
    if not 0 <= i < len(lists):
        raise ValueError("Pick a playlist")
    return submit("Playlist", lambda p: ingest([(t["path"], t["title"]) for t in lists[i]["tracks"]], p))


@app.delete("/api/track/<tid>")
def delete(tid):
    library.remove(tid)
    return jsonify(ok=True)


@app.get("/api/audio/<tid>")
def audio(tid):
    if tid not in library.load():
        abort(404)
    return send_file(library.wav_path(tid), mimetype="audio/wav", conditional=True)


def mix_args():
    d = request.json
    bpm = float(d.get("bpm") or 0)
    clips = d.get("clips") or []
    lib = library.load()
    mixer.validate(clips, lib)
    if not bpm:
        vals = sorted(lib[c["track"]]["bpm"] for c in clips)
        bpm = vals[len(vals) // 2]
    if not 60 <= bpm <= 200:
        raise ValueError("Set BPM must be between 60 and 200")
    return d, clips, bpm


@app.post("/api/preview")
def preview():
    d, clips, bpm = mix_args()
    index = int(d.get("index", 0))
    path = HOME / "cache" / "preview.wav"

    def job(p):
        p(0.1, "Rendering preview")
        used = mixer.preview(clips, index, bpm, path)
        p(1, f"Preview ready ({used})")
        return {"preview": True, "style": used}
    return submit("Preview", job)


@app.get("/api/preview.wav")
def preview_file():
    return send_file(HOME / "cache" / "preview.wav", mimetype="audio/wav", max_age=0)


@app.post("/api/render")
def render():
    d, clips, bpm = mix_args()
    fmt = d.get("format", "mp3")

    def job(p):
        out, marks = mixer.export(clips, bpm, fmt, p)
        report = None
        if len(clips) > 1:
            trans = planner.analyse_set(clips, bpm, [m[2] for m in marks[1:]], p)
            for k, t in enumerate(trans):
                db.log_transition(clips[k]["track"], clips[k + 1]["track"], t["style"], clips[k]["bars"],
                                  t["scores"]["overall"])
            report = planner.summarise(trans)
        p(1, f"Saved {out.name}")
        return {"file": out.name, "tracklist": [[mixer.stamp(s), t, u] for s, t, u in marks], "report": report}
    return submit("Mix", job)


@app.get("/api/mix/<name>")
def mix_file(name):
    return send_from_directory(OUTPUT, name, conditional=True)


@app.post("/api/direct")
def direct():
    d, clips, bpm = mix_args()
    if len(clips) < 2:
        raise ValueError("Add at least two picks first")
    lib = library.load()
    desc = [f"{lib[c['track']]['title'][:60]} ({lib[c['track']]['bpm']} bpm, key {lib[c['track']]['camelot']})"
            for c in clips]
    text = str(d.get("instruction", ""))[:600]

    def job(p):
        p(0.2, "Planning transitions")
        plan, engine = models.direct(text, desc)
        p(1, f"Planned with {engine}")
        return {"plan": plan, "engine": engine}
    return submit("Director", job)
