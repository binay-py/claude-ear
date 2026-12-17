---
name: claude-ear
description: Check how a video or audio file sounds and is cut when you cannot hear or watch it - transcript with word times, wrong or missing words against the script, music level against the voice, loudness, dead air, clipping, cuts and one frame per shot - and choose background music from a folder by mood. Use before showing the user a video or voiceover you made, for "listen to this", "check the sound", "is the music too loud", "how is this video made", or "pick music for this video".
---

# claude-ear

You cannot hear. Never guess how something sounds from file names, settings or still frames: run these tools and report what they measured.

Needs [uv](https://docs.astral.sh/uv/) and ffmpeg. `uv run` installs everything else by itself the first time.

## Check a video or audio file

```bash
uv run <this-skill-dir>/scripts/check.py VIDEO [--script lines.txt] [--out DIR] [--model small.en]
```

- `--script`: a text file with the lines that should be spoken. Always pass it for something you made: it finds wrong, missing and extra words, with the time of each.
- `--model`: `base.en` is quick. Use `small.en` if the transcript looks wrong, and `small` for any language other than English.
- `--scene 0.2` finds more cuts between similar shots; `0.4` ignores fast camera moves.

It prints `report.md` and saves it with `data.json` and `sheet.jpg` in `VIDEO-ear/`. **Read `sheet.jpg`**: it shows one frame per shot, which is how you see the video.

What to do with it:
1. Go through the warnings first. Fix what you made, then run it again.
2. A wrong word in a name, a number or the main line matters most. The transcript is a machine's guess, so check an odd word with `--model small.en` before changing anything.
3. *Music and effects N dB under the voice*: aim for 8 or more. It is measured in the gaps between words, so sound effects placed in the gaps count too.
4. Sudden hits should land where something happens in the picture.
5. To compare two versions, run both and compare their `data.json`.

Studying someone else's video: report the first words, the first cut, shot lengths, words a second and where the silences fall. Learn the structure; don't copy the story, characters or sound.

## Choose music

```bash
uv run <this-skill-dir>/scripts/music.py index MUSIC_DIR
uv run <this-skill-dir>/scripts/music.py pick "upbeat playful funk, light" MUSIC_DIR --dur 40
uv run <this-skill-dir>/scripts/music.py describe TRACK
```

1. `index` once per folder; later runs only listen to new files.
2. Write the brief as 2 to 6 words about the **sound**, not the topic of the video: "tense dark pulse", not "bank robbery".
3. `--dur` is how many seconds of music the video needs. Each result says which second to start from, on a beat.
4. Singing, rap and sad, sleepy or aggressive music is marked down, unless the brief asks for it. `--bpm 120` prefers a tempo, `--avoid name,name` leaves out tracks used recently.
5. After mixing, run `check.py` on the result to see that the voice is still clear.

## What to tell the user

- Say what was measured, and that you did not hear it. These tools cannot say whether a voice sounds warm, a joke lands or a melody is annoying. Their ears decide.
- Tempo is often wrong for slow music without drums.
- Check a track's licence before using it; the tools do not.
