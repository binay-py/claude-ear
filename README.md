# Claude Ear

Claude can't hear. This lets it check how your video sounds before you publish it.

<img src="docs/demo.gif" width="100%" alt="Claude Ear checks a short video: it finds that the voice said fourteen dollars where the script says forty, and that the music is too loud">

It's a [Claude Code](https://claude.com/claude-code) skill with two tools:

- **Check** a video or voiceover: wrong or missing words, music that's too loud, dead air, clipping, loudness and slow cuts, each with its time.
- **Pick music** from your own folder: describe a mood, and get the tracks that fit and the second to start from.

Everything runs on your computer. There are no API keys, and your files aren't uploaded.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and [ffmpeg](https://ffmpeg.org/download.html). Then:

```bash
git clone https://github.com/binay-py/claude-ear ~/.claude/skills/claude-ear
```

The first check downloads a speech model (about 150 MB). The first time you index music, it downloads a music model (about 600 MB) and PyTorch.

## Use

Ask Claude:

- *"Check the sound of final.mp4. The script is in script.txt."*
- *"Is the music too loud in this video?"*
- *"Pick background music for this from ~/Music. Something playful."*

Both tools also work without Claude:

```bash
uv run scripts/check.py final.mp4 --script script.txt
uv run scripts/music.py index ~/Music
uv run scripts/music.py pick "upbeat playful funk, light" ~/Music --dur 40
```

Add `--strict` to `check.py` to get exit code 1 when there are warnings.

## What it checks

| | How |
|---|---|
| Words against your script | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) writes down what it hears, and every difference is listed with its time. "$40" and "forty dollars" count as the same. |
| Music against the voice | The level while someone speaks, compared with the gaps between words |
| Loudness and peaks | ffmpeg's EBU R128 meter, the standard YouTube's loudness is compared with |
| Dead air, late starts, sudden hits | The loudness curve |
| Cuts and shot lengths | ffmpeg scene detection, plus a picture with one frame per shot |
| Which music fits | [CLAP](https://huggingface.co/laion/clap-htsat-unfused), a model that matches sound with words, and [librosa](https://librosa.org) for tempo and beats |

## Limits

- It measures; it doesn't hear. It can't tell whether a voice sounds warm, a joke lands or a melody is annoying.
- The transcript can be wrong, mostly with names. `--model small.en` is slower and more accurate. For other languages, use `--model small`.
- Sound effects between words count as music in the level check.
- Tempo is often wrong for slow music without drums.
- Tested on Linux. macOS and Windows should work but haven't been tried yet.

## Test

`uv run tests/run.py` builds clips with known problems and checks that each one is found. The voice in the test clip was made with [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M).

## License

[MIT](LICENSE). An independent project, not made by Anthropic.
