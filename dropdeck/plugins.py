"""Export plugins. A plugin is a function(mix_path, marks) -> path written, registered with @plugin."""
from pathlib import Path

EXPORT = {}


def plugin(name):
    def register(fn):
        EXPORT[name] = fn
        return fn
    return register


def stamp(sec):
    h, rem = divmod(int(sec), 3600)
    return f"{h}:{rem // 60:02d}:{rem % 60:02d}"


@plugin("tracklist")
def tracklist(mix: Path, marks):
    out = mix.with_suffix(".txt")
    out.write_text("".join(f"{stamp(s)}  {t}  [{u}]\n" for s, t, u in marks), encoding="utf-8")
    return out


@plugin("youtube_chapters")
def chapters(mix: Path, marks):
    out = mix.with_name(mix.stem + "-chapters.txt")
    out.write_text("".join(f"{stamp(s)} {t}\n" for s, t, _ in marks), encoding="utf-8")
    return out


@plugin("cue_sheet")
def cue(mix: Path, marks):
    kind = "MP3" if mix.suffix == ".mp3" else "WAVE"
    lines = [f'FILE "{mix.name}" {kind}']
    for i, (s, title, _) in enumerate(marks[:99], 1):
        frames = int(round(s * 75))
        safe = title.replace('"', "'")
        lines += [f"  TRACK {i:02d} AUDIO", f'    TITLE "{safe}"',
                  f"    INDEX 01 {frames // 4500:02d}:{frames // 75 % 60:02d}:{frames % 75:02d}"]
    out = mix.with_suffix(".cue")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def run_exports(mix, marks):
    done = []
    for name, fn in EXPORT.items():
        try:
            done.append(fn(mix, marks).name)
        except Exception as e:  # a plugin must never lose a finished mix
            done.append(f"{name} failed: {e}")
    return done
