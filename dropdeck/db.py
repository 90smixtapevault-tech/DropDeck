"""SQLite store: tracks, user notes/cues/favorites, crates, transition history, cached results."""
import json, sqlite3, threading, time
from contextlib import contextmanager
from .core import HOME

DEFAULT_CRATES = ["90s Dance", "Freestyle", "Eurodance", "MTV Mixes", "Favorites", "Summer Mixes"]
LOCK = threading.RLock()
revision = 1  # bumps whenever tracks or crates change, so the window only reloads then
SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks(id TEXT PRIMARY KEY, data TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
  favorites TEXT NOT NULL DEFAULT '[]', cues TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INTEGER, mtime REAL, track TEXT);
CREATE TABLE IF NOT EXISTS crates(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS crate_tracks(crate INTEGER, track TEXT, PRIMARY KEY(crate, track));
CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, a TEXT, b TEXT, style TEXT, bars INTEGER, score REAL, at REAL);
CREATE TABLE IF NOT EXISTS playlists(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, tracks TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
"""


@contextmanager
def connect():
    with LOCK:
        con = sqlite3.connect(HOME / "library.db")
        try:
            with con:
                yield con
            if con.total_changes:
                global revision
                revision += 1
        finally:
            con.close()


def init():
    with connect() as c:
        fresh = not c.execute("SELECT 1 FROM sqlite_master WHERE name='tracks'").fetchone()
        c.executescript(SCHEMA)
        if fresh:
            c.executemany("INSERT OR IGNORE INTO crates(name) VALUES(?)", [(n,) for n in DEFAULT_CRATES])
            old = HOME / "library.json"  # carry over a version 1 library
            if old.exists():
                for tid, info in json.loads(old.read_text()).items():
                    c.execute("INSERT OR IGNORE INTO tracks(id,data) VALUES(?,?)", (tid, json.dumps(info)))


def tracks():
    with connect() as c:
        rows = c.execute("SELECT id,data,notes,favorites,cues FROM tracks ORDER BY rowid").fetchall()
    return {i: dict(json.loads(d), notes=n, favorites=json.loads(f), cues=json.loads(q)) for i, d, n, f, q in rows}


def save_track(info):
    data = {k: v for k, v in info.items() if k not in ("notes", "favorites", "cues")}
    with connect() as c:
        c.execute("INSERT INTO tracks(id,data) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                  (info["id"], json.dumps(data)))


def annotate(tid, notes=None, favorites=None, cues=None):
    with connect() as c:
        for col, val in (("notes", None if notes is None else str(notes)[:4000]),
                         ("favorites", None if favorites is None else json.dumps(favorites)),
                         ("cues", None if cues is None else json.dumps(cues))):
            if val is not None:
                c.execute(f"UPDATE tracks SET {col}=? WHERE id=?", (val, tid))


def delete_track(tid):
    with connect() as c:
        c.execute("DELETE FROM tracks WHERE id=?", (tid,))
        c.execute("DELETE FROM crate_tracks WHERE track=?", (tid,))
        c.execute("DELETE FROM files WHERE track=?", (tid,))


def known_file(path, size, mtime):
    with connect() as c:
        r = c.execute("SELECT f.track FROM files f JOIN tracks t ON t.id=f.track WHERE path=? AND size=? AND mtime=?",
                      (path, size, mtime)).fetchone()
    return r[0] if r else None


def remember_file(path, size, mtime, tid):
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)", (path, size, mtime, tid))


def crates():
    with connect() as c:
        out = [{"id": i, "name": n, "tracks": []} for i, n in c.execute("SELECT id,name FROM crates ORDER BY id")]
        by = {x["id"]: x for x in out}
        for crate, track in c.execute("SELECT crate,track FROM crate_tracks ORDER BY rowid"):
            if crate in by:
                by[crate]["tracks"].append(track)
    return out


def add_crate(name):
    name = str(name).strip()[:60]
    if not name:
        raise ValueError("Give the crate a name")
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO crates(name) VALUES(?)", (name,))


def delete_crate(cid):
    with connect() as c:
        c.execute("DELETE FROM crates WHERE id=?", (cid,))
        c.execute("DELETE FROM crate_tracks WHERE crate=?", (cid,))


def crate_set(cid, tid, member):
    with connect() as c:
        if member:
            c.execute("INSERT OR IGNORE INTO crate_tracks VALUES(?,?)", (cid, tid))
        else:
            c.execute("DELETE FROM crate_tracks WHERE crate=? AND track=?", (cid, tid))


def playlists():
    with connect() as c:
        have = {r[0] for r in c.execute("SELECT id FROM tracks")}
        rows = c.execute("SELECT id,name,tracks FROM playlists ORDER BY id").fetchall()
    return [{"id": i, "name": n, "tracks": [t for t in json.loads(x) if t in have]} for i, n, x in rows]


def save_playlist(name, tracks):
    name = str(name).strip()[:60]
    if not name:
        raise ValueError("Give the playlist a name")
    if not isinstance(tracks, list) or not all(isinstance(t, str) for t in tracks):
        raise ValueError("Bad playlist")
    with connect() as c:
        c.execute("INSERT INTO playlists(name,tracks) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET tracks=excluded.tracks",
                  (name, json.dumps(tracks[:500])))
        return c.execute("SELECT id FROM playlists WHERE name=?", (name,)).fetchone()[0]


def delete_playlist(pid):
    with connect() as c:
        c.execute("DELETE FROM playlists WHERE id=?", (pid,))


def log_transition(a, b, style, bars, score):
    with connect() as c:
        c.execute("INSERT INTO history(a,b,style,bars,score,at) VALUES(?,?,?,?,?,?)", (a, b, style, bars, score, time.time()))


def history(tid):
    with connect() as c:
        rows = c.execute("SELECT a,b,style,bars,score,at FROM history WHERE a=? OR b=? ORDER BY id DESC LIMIT 20",
                         (tid, tid)).fetchall()
    return [dict(zip(("a", "b", "style", "bars", "score", "at"), r)) for r in rows]


def get(key, default=None):
    with connect() as c:
        r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def put(key, value):
    global revision
    with LOCK:
        before = revision
        with connect() as c:
            c.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (key, json.dumps(value)))
        revision = before


init()
