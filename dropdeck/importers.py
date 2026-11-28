"""Folder, Music/iTunes library, Google Drive and Dropbox sources."""
import plistlib, re, shutil, tempfile, zipfile
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse, unquote
import requests
from .core import HOME, AUDIO_EXT, GOV

MAX_BYTES = 8 * 1024 ** 3


def scan_folder(folder):
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise ValueError(f"Not a folder: {root}")
    return sorted(p for p in root.rglob("*") if p.suffix.lower() in AUDIO_EXT | {".m4p"}
                  and not p.name.startswith("."))


def read_music_xml(path):
    """Music.app: File > Library > Export Library. Returns playlists of local, playable files."""
    with open(path, "rb") as f:
        lib = plistlib.load(f)
    tracks = {}
    for tid, t in lib.get("Tracks", {}).items():
        url = urlparse(t.get("Location", ""))
        if url.scheme != "file":
            continue  # cloud-only
        p = Path(unquote(url.path))
        if p.suffix.lower() in AUDIO_EXT and not t.get("Protected"):
            name = " - ".join(x for x in (t.get("Artist"), t.get("Name")) if x) or p.stem
            tracks[int(tid)] = {"path": str(p), "title": name}
    playlists = []
    for pl in lib.get("Playlists", []):
        items = [tracks[i["Track ID"]] for i in pl.get("Playlist Items", []) if i.get("Track ID") in tracks]
        if items:
            playlists.append({"name": pl.get("Name", "Untitled"), "tracks": items})
    return playlists


def _host_ok(host, domain):
    return host == domain or host.endswith("." + domain)


def _download(url, dest_dir, fallback):
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        if "text/html" in r.headers.get("content-type", ""):
            raise ValueError("The link returned a web page, not a file. Set sharing to 'Anyone with the link'.")
        cd = r.headers.get("content-disposition", "")
        m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="([^"]+)"', cd)
        name = Path(unquote(m.group(1))).name if m else fallback
        out = dest_dir / name
        size = 0
        with open(out, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                GOV.check()
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("Download is larger than 8 GB")
                f.write(chunk)
    return out


def _unzip_audio(z, dest):
    """Extract only audio files, flattened by name, so archive paths cannot escape dest."""
    total = 0
    with zipfile.ZipFile(z) as zf:
        for i, info in enumerate(zf.infolist()):
            name = Path(info.filename).name
            if info.is_dir() or name.startswith(".") or Path(name).suffix.lower() not in AUDIO_EXT:
                continue
            total += info.file_size
            if total > MAX_BYTES:
                raise ValueError("Archive is larger than 8 GB")
            out = dest / name
            if out.exists():
                out = dest / f"{i}-{name}"
            with zf.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)


def fetch_link(link, dest=None):
    """Public ('anyone with the link') Drive or Dropbox file/folder -> list of local files."""
    u = urlparse(link.strip())
    host = (u.hostname or "").lower()
    if u.scheme != "https":
        raise ValueError("Paste a full https:// link")
    dest = dest or Path(tempfile.mkdtemp(dir=HOME / "incoming"))
    if _host_ok(host, "dropbox.com"):
        q = parse_qs(u.query)
        q["dl"] = ["1"]
        out = _download(urlunparse(u._replace(query=urlencode(q, doseq=True))), dest,
                        Path(unquote(u.path)).name or "dropbox-download")
        if zipfile.is_zipfile(out):
            _unzip_audio(out, dest)
            out.unlink()
    elif _host_ok(host, "drive.google.com") or _host_ok(host, "docs.google.com"):
        if "/folders/" in u.path:
            import gdown
            if not gdown.download_folder(url=link, output=str(dest), quiet=True):
                raise ValueError("Could not read that folder. Is it shared with 'Anyone with the link'?")
        else:
            m = re.search(r"/d/([\w-]+)", u.path)
            fid = m.group(1) if m else parse_qs(u.query).get("id", [None])[0]
            if not fid or not re.fullmatch(r"[\w-]+", fid):
                raise ValueError("Could not find a file id in that link")
            _download(f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t",
                      dest, f"{fid}.mp3")
    else:
        raise ValueError("Only Google Drive and Dropbox links are supported")
    files = scan_folder(dest)
    if not files:
        raise ValueError("No audio files found at that link")
    return files
