# DropDeck 2 — quiet AI megamix workstation for Apple Silicon

## V2
- **AI Mix:** tick songs, press AI Mix, review order, transitions and scores, then **Create mix**. Your own picks are never moved.
- **Vocal clash prevention:** transition regions are checked with the stem model; layering voices needs **Allow vocal overlap**.
- **Crates, notes, favorites, cues, history** in a local SQLite library. Unchanged files are not re-analysed.
- **Modes:** Quiet (default), Balanced, Performance, with heat, CPU, GPU and memory readings.
- **Playlists:** save ticked songs in order, press **Auto-mix & play**. **Loop** blends the last song back into the first.
- **Long sessions:** the whole playlist is mixed once (resting between steps in Quiet mode), then simply played from
  disk. Playing it again unchanged does no mixing. The Mac is kept from idle-sleeping only while it plays; closing the
  lid still sleeps it. The 3 most recent playlist mixes are kept (about 600 MB per hour).
- Exports a tracklist, YouTube chapters and a cue sheet. `dropdeck/plugins.py` is where new export plugins go.

**Honest limits:** ordering, styles and scores are rules working on the analysis. Section names (verse, chorus and so
on) are estimates from loudness and short stem excerpts: check and correct them. Scores do not come from listening to
the finished mix. Cover art, video and music-generation plugins are not built.

## Install
Use `DropDeck.dmg` from the GitHub build, drag DropDeck to Applications, then click **Download models** once.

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
One job at a time; stems are separated only for the blend sections; **Quiet** mode rests twice as long as it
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
