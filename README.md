# DropDeck 0.1 — local DJ mixes on Apple Silicon

## Install
1. Unzip.
2. Open Terminal, type `bash ` (with a space), drag `Install.command` into the window, press Return.
   Needs Python 3.11-3.13 (python.org installer is fine) and internet.
3. Open DropDeck from your home Applications folder and click **Download models** once.

## Use
1. Add music: drop files, add a folder, paste a share link, or load a Music library XML
   (Music app > File > Library > Export Library).
2. Click a track, drag over the part you like (or use a suggestion), **Add pick to set**.
   The same song can be picked more than once.
3. Choose each transition (or type an instruction and click **Apply**), **Preview blend**, then **Create mix**.

Mixes and tracklists are saved in `~/Music/DropDeck Mixes`.

## What is AI and what is not
- Stems: demucs-mlx (htdemucs). Beats and downbeats: beat_this. Instructions: a small Qwen model via mlx-lm.
  The instruction model only sets style and blend length for each transition.
- "Auto" style, suggested spots and key detection are ordinary rules, not AI.
- If a model is missing, a basic fallback is used and the status bar / track title says so.

## Heat
One job at a time; stems are separated only for the blend sections; **Cool** mode rests 1.5x as long as it
works and pauses when macOS reports warmth. It cannot control the fans directly. Long mixes are streamed to
disk, so length does not increase memory use.

## Limits
- Keep **Snap to bars** on, or beatmatched blends can start off the beat.
- A blend is at most 45% of the shorter pick, so short picks get shorter blends than you chose.
- Drive / Dropbox links must be shared as "Anyone with the link". For private files, add the synced folder
  (usually under ~/Library/CloudStorage). Very large Drive folders may be refused by Google.
- Apple Music streaming downloads and old .m4p files are copy-protected and cannot be used.
- One set BPM per mix. Songs more than 12% away (after half/double time) keep their speed and get an echo-out.
- Songs with drifting tempo (live drummers) can slide out of time on long blends: use 4 or 8 bars.
- Only mix music you have the right to use; sharing mixes may need permission.

## Troubleshooting
Log: `~/Library/Application Support/DropDeck/dropdeck.log`

## Building the app on GitHub (no Mac command line)
`.github/workflows/mac-app.yml` builds DropDeck.app on an Apple Silicon runner, tests it and saves `DropDeck.dmg`
as a run artifact. It has not been run yet. The app is not notarized (that needs a paid Apple Developer account),
so on first launch macOS blocks it: System Settings > Privacy & Security > Open Anyway.
Fan and heat behaviour can only be checked on a real Mac.
