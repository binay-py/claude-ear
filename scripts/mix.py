# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["numpy>=1.26"]
# ///
"""claude-ear mix: put background music under a voice, quiet enough to understand every word.

    uv run mix.py VIDEO_OR_VOICE MUSIC [--start 12.5] [--under 15] [--lufs -14] [--out FILE] [--force]

The first file must hold the voice without music. The music is set --under dB below the voice, loops if it is
too short, and fades in and out. Then the whole mix is brought to --lufs. The picture is copied untouched.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

from check import SR, envelope, load_audio, loudness, need_ffmpeg, probe, run

PEAK = -2.0     # dB; leaves room for what YouTube's and TikTok's own compression adds


def typical(audio, what):
    """Median loudness of the part that is really sounding, so pauses do not count."""
    env = envelope(audio)
    if not len(env) or env.max() < -60:
        sys.exit(f"the {what} is silent")
    return float(np.median(env[env > np.percentile(env, 95) - 20]))


def main():
    ap = argparse.ArgumentParser(description="Put background music under a voice.")
    ap.add_argument("voice", help="video or audio file with the voice and no music")
    ap.add_argument("music")
    ap.add_argument("--start", type=float, default=0, help="second of the music to start from (music.py pick tells you)")
    ap.add_argument("--under", type=float, default=15, help="how many dB the music sits under the voice")
    ap.add_argument("--lufs", type=float, default=-14, help="loudness of the result")
    ap.add_argument("--out", help="default: <voice file>-mixed next to it")
    ap.add_argument("--force", action="store_true", help="replace --out if it exists")
    a = ap.parse_args()
    need_ffmpeg()
    voice, music = Path(a.voice).resolve(), Path(a.music).resolve()
    for p in (voice, music):
        if not p.is_file():
            sys.exit(f"no such file: {p}")
    info, song = probe(voice), probe(music)
    if not info["has_audio"] or not song["has_audio"]:
        sys.exit(f"no sound in {voice if not info['has_audio'] else music}")
    if not 0 <= a.start < song["seconds"]:
        sys.exit(f"--start must be inside the music, which is {song['seconds']:.1f} s long")
    out = Path(a.out).resolve() if a.out else voice.with_name(f"{voice.stem}-mixed{voice.suffix if info['has_video'] else '.wav'}")
    if out in (voice, music):
        sys.exit("--out would replace one of the two files you gave")
    if out.exists() and not a.force:
        sys.exit(f"{out} already exists. Add --force to replace it")

    length = info["seconds"]
    part = load_audio(music)[int(a.start * SR): int((a.start + length) * SR)]
    gain = typical(load_audio(voice), "voice") - a.under - typical(part, "music from that second on")
    fade = min(1.5, length / 4)
    same = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    graph = (f"[0:a:0]{same},apad=whole_dur={length}[v];"
             f"[1:a:0]{same},atrim=start={a.start},asetpts=N/SR/TB,atrim=duration={length},volume={gain:.2f}dB,"
             f"afade=t=in:d=0.3,afade=t=out:st={length - fade:.3f}:d={fade:.3f}[m];[v][m]amix=normalize=0:duration=first")
    inputs = ["-i", voice, "-stream_loop", "-1", "-i", music]

    tmp = out.with_name(out.stem + ".part.wav")
    try:
        r = run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph + "[a]", "-map", "[a]", "-t", length, "-c:a", "pcm_f32le", tmp])
        level = loudness(tmp)[0] if r.returncode == 0 else None
        if level is None:
            sys.exit(f"mixing failed: {r.stderr.strip() or 'no loudness'}")
        # the limiter works at four times the rate, so it also catches peaks between samples
        finish = (f"volume={a.lufs - level:.2f}dB,aresample=192000,alimiter=limit={10 ** (PEAK / 20):.4f}:level=false:attack=3:release=60,aresample=48000")
        codec = ["-c:a", "pcm_s16le"] if out.suffix.lower() == ".wav" else ["-b:a", "192k"]
        picture = ["-map", "0:v:0", "-c:v", "copy", "-movflags", "+faststart"] if info["has_video"] else []
        r = run(["ffmpeg", "-y", "-loglevel", "error", "-i", voice, "-i", tmp, *picture, "-map", "1:a", "-af", finish, *codec, out])
        if r.returncode:
            out.unlink(missing_ok=True)
            sys.exit(f"writing {out.name} failed: {r.stderr.strip()}")
    finally:
        tmp.unlink(missing_ok=True)
    lufs, peak = loudness(out)
    print(f"saved {out}\nmusic {a.under:g} dB under the voice, from second {a.start:g}; result {lufs:.1f} LUFS, true peak {peak:.1f} dB"
          f"\nnow check it: check.py \"{out.name}\"")


if __name__ == "__main__":
    main()
