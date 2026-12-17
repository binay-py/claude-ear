# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["numpy>=1.26", "pillow>=10", "faster-whisper>=1.1"]
# ///
"""Build clips with known problems, run check.py and mix.py on them, and see that the results are right.

    uv run tests/run.py

speech.mp3 says "fourteen" and "coldest" where script.txt says "forty" and "warmest".
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import check  # noqa: E402

SPEECH, SCRIPT = HERE / "speech.mp3", HERE / "script.txt"
failed = 0


def ok(name, passed, detail=""):
    global failed
    failed += not passed
    print(f"{'ok  ' if passed else 'FAIL'} {name}" + ("" if passed else f"\n     {detail}"), flush=True)


def ffmpeg(*args):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr


def examine(path, *args):
    out = path.with_name(path.stem + "-out")
    r = subprocess.run([sys.executable, str(HERE.parent / "scripts/check.py"), str(path), "--out", str(out), *map(str, args)],
                       capture_output=True, text=True, encoding="utf8")
    data = out / "data.json"
    return r, json.loads(data.read_text(encoding="utf8")) if data.exists() else {}, out


# ---- words, without any model
same = lambda a, b: check.tokens(a) == check.tokens(b)
ok("numbers, money and percent match their words", same("$40, 1,500 and 7%", "forty dollars one thousand five hundred and seven percent"),
   check.tokens("$40, 1,500 and 7%"))
ok("case, punctuation and dashes do not matter", same("Don’t stop \u2014 well-known!", "don't stop well known"))
ok("other scripts keep their vowel signs", check.tokens("नमस्ते, दुनिया।") == ["नमस्ते", "दुनिया"], check.tokens("नमस्ते, दुनिया।"))
ok("times roll over to the next minute", check.stamp(59.97) == "1:00.0", check.stamp(59.97))
ok("nine words in a quarter of a second are not believed", not check.believable(12.0, 12.26, 9, 12.38))
ok("nothing is believed after the end of the file", not check.believable(12.5, 13.0, 1, 12.38))
ok("fast speech and single words are kept", check.believable(1, 2, 8, 12.38) and check.believable(6.7, 6.75, 1, 12.38))

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)

    # ---- a clean voice recording: only the two wrong words
    r, d, out = examine(SPEECH, "--script", SCRIPT, "--out", tmp / "clean")
    d = json.loads((tmp / "clean/data.json").read_text(encoding="utf8"))
    diffs = [(x["script"], x["heard"]) for x in d["script_differences"]]
    ok("finds the two wrong words and nothing else", diffs == [("forty", "fourteen"), ("warmest", "coldest")], diffs)
    ok("says when the wrong word is spoken", 10 < d["script_differences"][1]["t"] < 12, d["script_differences"])
    ok("audio without a picture works", r.returncode == 0 and not d["has_video"] and "Picture" not in r.stdout, r.stderr)
    ok("a clean voice gets no sound warning", len(d["warnings"]) == 1, d["warnings"])

    # ---- a video with planted problems: three shots, late start, loud music, dead air
    bad = tmp / "bad.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=360x640:r=25:d=5", "-f", "lavfi", "-i", "color=blue:s=360x640:r=25:d=6",
           "-f", "lavfi", "-i", "color=white:s=360x640:r=25:d=7", "-i", SPEECH, "-f", "lavfi", "-i", "anoisesrc=c=pink:r=48000:a=0.4:d=14.4",
           "-filter_complex", "[0][1][2]concat=n=3[v];[3]aresample=48000,adelay=2000:all=1[s];[s][4]amix=normalize=0:duration=longest,apad=whole_dur=18,"
           "volume=0:enable='between(t,14.4,16.5)'[a]", "-map", "[v]", "-map", "[a]", "-t", "18", bad)
    r, d, out = examine(bad, "--strict")
    w = " | ".join(d["warnings"])
    ok("finds both cuts at the right time", [round(c) for c in d["cuts"]] == [5, 11], d["cuts"])
    ok("music too loud", "between words, music and effects are only" in w, w)
    ok("late first word", "nothing is said until" in w, w)
    ok("slow opening shot", "opening shot holds 5.0 s" in w, w)
    ok("picture sheet is written", (out / "sheet.jpg").stat().st_size > 1000)
    ok("--strict fails on warnings", r.returncode == 1, r.returncode)

    # ---- a gap in the middle, and a level that clips
    gap = tmp / "gap.wav"
    ffmpeg("-i", SPEECH, "-i", SPEECH, "-filter_complex", "[0]apad=pad_dur=2[x];[x][1]concat=n=2:v=0:a=1,volume=20dB", gap)
    r, d, _ = examine(gap)
    w = " | ".join(d["warnings"])
    ok("dead air in the middle", "dead air: 2" in w, w)
    ok("clipping", "may crackle" in w, w)

    # ---- music level against known mixes
    sp = check.load_audio(SPEECH)
    words = check.transcribe(sp, "base.en")[1]
    env = check.envelope(sp)
    voiced = check.np.zeros(len(env), bool)
    for x in words:
        voiced[int(x["t"] / check.HOP): int(x["end"] / check.HOP) + 1] = True
    level = float(check.np.median(env[voiced]))
    for want in (4, 10, 16):
        mix = tmp / f"mix{want}.wav"
        noise = check.np.random.default_rng(1).normal(size=len(sp)).astype("f4") * 10 ** ((level - want) / 20)
        raw = tmp / "mix.raw"
        raw.write_bytes((sp + noise).astype("<f4").tobytes())
        ffmpeg("-f", "f32le", "-ar", check.SR, "-ac", "1", "-i", raw, "-c:a", "pcm_f32le", mix)
        _, d, _ = examine(mix)
        got = d["voice_db"] - d["between_words_db"]
        ok(f"noise {want} dB under the voice is measured within 3 dB", abs(got - want) < 3, f"got {got:.1f}")

    # ---- a bang in a pause is a hit, the words around it are not
    bang = tmp / "bang.wav"
    ffmpeg("-i", SPEECH, "-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.8:d=0.2", "-filter_complex", "[1]adelay=9300:all=1[b];[0]aresample=48000[s];[s][b]amix=normalize=0", bang)
    _, d, _ = examine(bang)
    ok("finds the bang and does not list words as hits", len(d["impacts"]) == 1 and abs(d["impacts"][0] - 9.3) < 0.15, d["impacts"])

    # ---- mix.py: music under a voice
    def mix(*args):
        return subprocess.run([sys.executable, str(HERE.parent / "scripts/mix.py"), *map(str, args)], capture_output=True, text=True, encoding="utf8")
    song = tmp / "song.wav"
    ffmpeg("-f", "lavfi", "-i", "aevalsrc='0.3*sin(2*PI*220*t)*(0.6+0.4*sin(2*PI*2*t))+0.2*sin(2*PI*330*t)':s=44100:d=5", song)
    film = tmp / "film.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=360x640:r=25:d=6", "-f", "lavfi", "-i", "color=blue:s=360x640:r=25:d=6.36", "-i", SPEECH,
           "-filter_complex", "[0][1]concat=n=2[v]", "-map", "[v]", "-map", "2:a", film)
    r = mix(film, song, "--start", 1)
    done = tmp / "film-mixed.mp4"
    ok("mix writes a video", r.returncode == 0 and done.exists(), r.stderr)
    _, d, _ = examine(done, "--script", SCRIPT)
    ok("the picture is kept", d["width"] == 360 and [round(c) for c in d["cuts"]] == [6], d["cuts"])
    ok("the result is at -14 LUFS without clipping", abs(d["lufs"] + 14) < 1 and d["true_peak_db"] < -1, (d["lufs"], d["true_peak_db"]))
    under = d["voice_db"] - d["between_words_db"]
    ok("the music is 15 dB under the voice, also after it looped", 12 < under < 19, f"{under:.1f}")
    ok("no word is lost under the music", len(d["script_differences"]) == 2, d["script_differences"])
    before = done.read_bytes()
    r = mix(film, song)
    ok("mix does not replace a file by itself", r.returncode == 1 and "already exists" in r.stderr and done.read_bytes() == before, r.stderr)
    r = mix(film, song, "--out", film, "--force")
    ok("mix never overwrites its input", r.returncode == 1 and "would replace" in r.stderr, r.stderr)
    r = mix(film, song, "--start", 99)
    ok("a start after the end of the music is explained", r.returncode == 1 and "--start must be inside" in r.stderr, r.stderr)
    ok("no leftovers", not list(tmp.glob("*.part.wav")))

    # ---- nothing to hear, nothing to read
    mute = tmp / "mute.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x180:d=2", mute)
    r, d, _ = examine(mute)
    ok("a video without sound is reported, not a crash", r.returncode == 0 and "the file has no sound" in d.get("warnings", []), r.stderr)
    tone = tmp / "tone.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=d=3", tone)
    r, d, _ = examine(tone, "--script", SCRIPT)
    ok("sound without speech works", r.returncode == 0, r.stderr)
    (tmp / "x.mp4").write_text("not a video")
    r, d, _ = examine(tmp / "x.mp4")
    ok("a broken file gives a clear message", r.returncode == 1 and "cannot read" in r.stderr and "Traceback" not in r.stderr, r.stderr)

print("\nall passed" if not failed else f"\n{failed} failed")
sys.exit(bool(failed))
