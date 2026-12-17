# Claude Ear

Claude can't hear. This lets it check how your video sounds before you publish it.

<img src="docs/demo.gif" width="100%" alt="Claude Ear checks a short video: it finds that the voice said fourteen dollars where the script says forty, and that the music is too loud">

It's a [Claude Code](https://claude.com/claude-code) skill with three tools:

- **Check** a video or voiceover: wrong or missing words, music that's too loud, dead air, clipping and slow cuts.
- **Pick music** from your own folder: describe a mood, and get the tracks that fit and the second to start from.
- **Mix** the music under the voice, quiet enough to understand every word.

Everything runs on your computer. There are no API keys, and your files aren't uploaded.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and [ffmpeg](https://ffmpeg.org/download.html). Then, in Claude Code:

```
/plugin marketplace add binay-py/claude-ear
/plugin install video-ear@binay-py
```

The first check downloads a speech model (about 150 MB). The first time you index music, it downloads a music model (about 600 MB) and PyTorch.

## Usage

Ask Claude:

- *"Check the sound of final.mp4. The script is in script.txt."*
- *"Is the music too loud in this video?"*
- *"Pick something playful from ~/Music and put it under voice.mp4."*

<img src="docs/mix.gif" width="100%" alt="Claude picks a track for a video, mixes it 15 dB under the voice, and checks the result">

The tools also work without Claude:

```bash
git clone https://github.com/binay-py/claude-ear && cd claude-ear
uv run scripts/check.py final.mp4 --script script.txt
uv run scripts/music.py index ~/Music
uv run scripts/music.py pick "playful, curious, light" ~/Music --dur 40
uv run scripts/mix.py voice.mp4 ~/Music/track.mp3 --start 12.5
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

## How quiet should music be?

We put six different tracks under the same voice and let speech recognition write down what it heard:

| Music under the voice | Tracks where a word was misheard |
|---|---|
| 9 dB | 3 of 6 |
| 12 dB | 3 of 6 |
| 15 dB | 0 of 6 |
| 18 dB | 0 of 6 |

So `mix.py` uses 15 dB. It's a small test with one voice, so treat it as a starting point: in a real 44-second video with another voice, the quick speech model still misheard one word of 140 at 15 dB, while the more accurate `small.en` got them all.

## Limits

- It measures; it doesn't hear. It can't tell whether a voice sounds warm, a joke lands or a melody is annoying.
- The transcript can be wrong, mostly with names. `--model small.en` is slower and more accurate. For other languages, use `--model small`.
- The music level is measured between words. Sound effects there count too, and music that gets quieter while someone speaks is quieter under the words than the number says.
- `mix.py` needs the voice without music. It can't remove music that is already in a video.
- Tempo is often wrong for slow music without drums.
- It can't reliably tell whether a track has singing. Listen before you use one.

## Test

`uv run tests/run.py` builds clips with known problems and checks that each one is found. It runs on Linux, macOS and Windows. The voice in the test clip was made with [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M).

## License

[MIT](LICENSE). An independent project, not made by Anthropic.
