"""PyInstaller re-signs native libraries, which changes their bytes. mlx-audio-io compares its
extension with the hash in its install RECORD, so record the hash of the re-signed file we ship."""
import base64, hashlib, sys
from pathlib import Path

app = Path(sys.argv[1]).resolve()
libs = {p.resolve() for p in app.rglob("mlx_audio_io/_core*.so")}
records = {p.resolve() for p in app.rglob("mlx_audio_io-*.dist-info/RECORD")}
assert len(libs) == 1 and records, (libs, records)
digest = base64.urlsafe_b64encode(hashlib.sha256(libs.pop().read_bytes()).digest()).decode().rstrip("=")
for record in records:
    lines = record.read_text().splitlines()
    hits = [i for i, line in enumerate(lines) if line.split(",")[0].startswith("mlx_audio_io/_core")
            and line.split(",")[0].endswith(".so")]
    assert len(hits) == 1, hits
    name, _, size = lines[hits[0]].split(",")
    lines[hits[0]] = f"{name},sha256={digest},{size}"
    record.write_text("\n".join(lines) + "\n")
    print("updated", record.relative_to(app))
