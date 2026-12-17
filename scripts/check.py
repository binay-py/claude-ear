# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["numpy>=1.26", "pillow>=10", "faster-whisper>=1.1"]
# ///
"""claude-ear check: measure how a video or audio file sounds and is cut, for a model that cannot hear or watch.

    uv run check.py <file> [--script lines.txt] [--out DIR] [--model base.en] [--scene 0.28] [--strict]

Writes into DIR (default: <file name>-ear, next to the file):
    report.md   warnings, sound, cuts, and what is said with times
    sheet.jpg   one frame from the middle of every shot (video only)
    data.json   every number behind the report

Needs ffmpeg and ffprobe on PATH. Everything runs on this computer; the speech model is downloaded once.
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

os.environ.setdefault("HF_HUB_VERBOSITY", "error")
SR = 16000
HOP = 0.05          # seconds per loudness step
SILENT_DB = -48     # below this nothing is audible
TOO_CLOSE_DB = 10   # music nearer to the voice than this gets a warning; at 15 no word was lost in our tests


def run(cmd, text=True):
    kw = dict(text=True, encoding="utf8", errors="replace") if text else {}
    return subprocess.run([str(c) for c in cmd], capture_output=True, stdin=subprocess.DEVNULL, **kw)


def need_ffmpeg():
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found. Install ffmpeg: https://ffmpeg.org/download.html")


def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,width,height,avg_frame_rate:stream_disposition=attached_pic", "-of", "json", path])
    try:
        j = json.loads(r.stdout)
        seconds = float(j["format"]["duration"])
    except (ValueError, KeyError):
        sys.exit(f"cannot read {path}: {r.stderr.strip() or 'not a video or audio file'}")
    # cover art in an mp3 is stored as a picture stream; it is not a video
    v = next((s for s in j["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    info = {"seconds": round(seconds, 2), "has_video": bool(v), "has_audio": any(s["codec_type"] == "audio" for s in j["streams"])}
    if v:
        num, den = v["avg_frame_rate"].split("/")
        info.update(width=v["width"], height=v["height"], fps=round(float(num) / (float(den) or 1), 2))
    return info


def stamp(t):
    t = round(t, 1)
    return f"{int(t // 60)}:{t % 60:04.1f}"


# ------------------------------------------------------------------ sound
def load_audio(path):
    r = run(["ffmpeg", "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", SR, "-f", "f32le", "-"], text=False)
    return np.frombuffer(r.stdout, dtype=np.float32)


def loudness(path):
    """Loudness the way YouTube and TikTok measure it (EBU R128), and the true peak."""
    err = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"]).stderr
    tail = err[err.rfind("Summary:"):]
    get = lambda pat: (lambda m: float(m.group(1)) if m else None)(re.search(pat, tail))
    return get(r"I:\s+(-?[\d.]+) LUFS"), get(r"Peak:\s+(-?[\d.]+) dBFS")


def db(x):
    return 20 * np.log10(np.maximum(x, 1e-6))


def envelope(a):
    n = int(HOP * SR)
    return db(np.sqrt((a[: len(a) // n * n].reshape(-1, n) ** 2).mean(axis=1)))


def runs(mask, shortest):
    out, start = [], None
    for i, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = i
        if not m and start is not None:
            if (i - start) * HOP >= shortest:
                out.append((round(start * HOP, 2), round(i * HOP, 2)))
            start = None
    return out


def pitch(a, spoken, lo=70, hi=420, most=1500):
    """Median voice pitch: autocorrelation over the louder frames inside spoken words."""
    n = int(0.04 * SR)
    at = [i for s, e in spoken for i in range(int(s * SR), min(int(e * SR), len(a)) - n, n // 2)]
    at = at[:: max(1, len(at) // most)]
    if not at:
        return None
    level = np.array([np.sqrt((a[i: i + n] ** 2).mean()) for i in at])
    vals = []
    for i in np.array(at)[level >= np.percentile(level, 50)]:
        x = a[i: i + n] - a[i: i + n].mean()
        c = np.correlate(x, x, "full")[n - 1:]
        lag = SR // hi + int(np.argmax(c[SR // hi: SR // lo]))
        if c[0] > 0 and c[lag] / c[0] > 0.45:
            vals.append(SR / lag)
    return round(float(np.median(vals))) if len(vals) > 20 else None


def impacts(env):
    """Sudden jumps in loudness: hits, stings, crashes."""
    out = []
    for i in range(3, len(env)):
        jump = env[i] - env[i - 3: i].max()
        if jump > 9 and env[i] > -24 and (not out or i * HOP - out[-1] > 0.4):
            out.append(round(i * HOP, 2))
    return out


def believable(start, end, count, seconds):
    """Whisper can invent words at the very end of a file. Nobody says three words at over 16 a second."""
    return start < seconds and not (count >= 3 and (end - start) / count < 0.06)


def transcribe(audio, model):
    from faster_whisper import WhisperModel
    seconds = len(audio) / SR
    # a file that stops right after the last word makes Whisper repeat itself on some processors; a second of silence prevents it
    padded = np.concatenate([audio, np.zeros(SR, np.float32)])
    segments, info = WhisperModel(model, device="cpu", compute_type="int8").transcribe(padded, word_timestamps=True, beam_size=5)
    lines, words = [], []
    for s in segments:
        if not believable(s.start, s.end, len(s.words or []), seconds):
            continue
        lines.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
        words += [{"t": round(float(w.start), 2), "end": round(min(float(w.end), seconds), 2), "word": w.word.strip()} for w in s.words or []]
    return lines, words, info.language


# ------------------------------------------------------------------ script against speech
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
MONEY = {"$": "dollars", "\u20ac": "euros", "\u00a3": "pounds"}
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()


def spell(n):
    if n < 20:
        return [ONES[n]]
    if n < 100:
        return [TENS[n // 10]] + ([ONES[n % 10]] if n % 10 else [])
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            return spell(n // size) + [name] + (spell(n % size) if n % size else [])


def tokens(text):
    """Words without case or punctuation, with whole numbers spelled out, so '$40' and 'forty dollars' match."""
    out = []
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower().replace("%", " percent "))
    text = re.sub(r"([$\u20ac\u00a3])\s?(\d+)(?![\d.])", lambda m: f"{m[2]} {MONEY[m[1]]}", text)
    for w in re.split(r"[\s\-\u2010-\u2015/]+", text):
        w = "".join(c for c in w if unicodedata.category(c)[0] not in "PSZC")
        if w:
            out += spell(int(w)) if w.isascii() and w.isdigit() and len(w) < 13 else [w]
    return out


def compare(script, words):
    want = tokens(script)
    heard = [(tok, w["t"]) for w in words for tok in tokens(w["word"])]
    sm = SequenceMatcher(None, want, [h[0] for h in heard], autojunk=False)
    diffs = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "equal":
            t = heard[min(j1, len(heard) - 1)][1] if heard else 0.0
            diffs.append({"t": t, "script": " ".join(want[i1:i2]), "heard": " ".join(h[0] for h in heard[j1:j2])})
    return round(sm.ratio(), 3), diffs


# ------------------------------------------------------------------ picture
def cuts(path, threshold):
    err = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vf", f"select='gt(scene,{threshold})',showinfo", "-an", "-f", "null", "-"]).stderr
    return sorted({round(float(m), 2) for m in re.findall(r"pts_time:([0-9.]+)", err)})


def frames(path, shots, limit=48):
    """One picture from the middle of every shot (evenly thinned out when there are many)."""
    from PIL import Image
    pick = shots if len(shots) <= limit else [shots[int(i * len(shots) / limit)] for i in range(limit)]

    def grab(shot):
        r = run(["ffmpeg", "-loglevel", "error", "-ss", (shot[0] + shot[1]) / 2, "-i", path, "-frames:v", "1",
                 "-vf", "scale=-2:360", "-f", "image2pipe", "-c:v", "png", "-"], text=False)
        return (Image.open(io.BytesIO(r.stdout)).convert("RGB"), *shot) if r.stdout else None
    with ThreadPoolExecutor(4) as ex:
        return [c for c in ex.map(grab, pick) if c]


def sheet(cells, path):
    from PIL import Image, ImageDraw
    w, h = cells[0][0].size
    per_row = min(len(cells), 8 if h > w else 4)
    rows = -(-len(cells) // per_row)
    out = Image.new("RGB", (per_row * (w + 4), rows * (h + 26)), "#111")
    d = ImageDraw.Draw(out)
    for i, (im, a, b) in enumerate(cells):
        x, y = i % per_row * (w + 4), i // per_row * (h + 26)
        out.paste(im, (x, y))
        d.text((x + 4, y + h + 5), f"{stamp(a)}  {b - a:.1f}s", fill="#fff")
    out.save(path, quality=85)


# ------------------------------------------------------------------ report
def look(path, info, found_cuts, work, data, warn):
    c = [t for t in found_cuts if 0.15 < t < info["seconds"] - 0.15]
    edges = [0.0] + c + [info["seconds"]]
    shots = list(zip(edges, edges[1:]))
    lens = [b - a for a, b in shots]
    data.update(cuts=c, shot_seconds=[round(x, 2) for x in lens])
    out = ["## Picture", f"- {len(shots)} shots: average {np.mean(lens):.1f} s, shortest {min(lens):.1f} s, longest {max(lens):.1f} s",
           f"- first cut at {stamp(c[0])}" if c else "- no cuts found"]
    cells = frames(path, shots)
    if cells:
        bright = [round(float(np.asarray(im.convert("L")).mean())) for im, _, _ in cells]
        data["shot_brightness"] = bright
        out += [f"- brightness (0-255): darkest shot {min(bright)}, brightest {max(bright)}, average {np.mean(bright):.0f}",
                "- one frame per shot: `sheet.jpg`"]
        sheet(cells, work / "sheet.jpg")
        dark = sum(b < 45 for b in bright)
        if dark > len(bright) * 0.4:
            warn.append(f"{dark} of {len(bright)} shots are very dark")
    if len(shots) > 1 and lens[0] > 3:
        warn.append(f"the opening shot holds {lens[0]:.1f} s before the first cut")
    return out + [""]


def listen(a, info, audio, loud, script, data, warn):
    lufs, peak = loud
    env = envelope(audio)
    silences, hits = runs(env < SILENT_DB, 0.25), impacts(env)
    lines, words, lang = transcribe(audio, a.model)
    data.update(lufs=lufs, true_peak_db=peak, silences=silences, impacts=hits, language=lang, lines=lines, words=words)
    show = lambda v, unit: "not measurable" if v is None else f"{v:.1f} {unit}"
    out = ["## Sound", f"- loudness {show(lufs, 'LUFS')} (YouTube plays at -14), true peak {show(peak, 'dB')}"]
    if words:
        spoken = [(w["t"], w["end"]) for w in words]
        hits = [h for h in hits if not any(s - 0.15 < h < e for s, e in spoken)]     # a stressed syllable is not a sound effect
        data["impacts"] = hits
        first, last = words[0]["t"], words[-1]["end"]
        rate = len(words) / max(last - first, 0.1)
        gaps = [(x["end"], y["t"]) for x, y in zip(words, words[1:]) if y["t"] - x["end"] > 0.45]
        # level while someone speaks, against whatever plays between the words
        voice = np.zeros(len(env), bool)
        for s, e in spoken:
            voice[int(s / HOP): int(e / HOP) + 1] = True
        inside = np.zeros(len(env), bool)
        inside[int(first / HOP): int(last / HOP) + 1] = True
        over = float(np.median(env[voice]))
        rest = env[inside & ~voice]
        under = float(np.median(rest)) if len(rest) >= 5 else None
        f0 = pitch(audio, spoken)
        data.update(words_per_second=round(rate, 2), pauses=[(round(x, 2), round(y, 2)) for x, y in gaps], voice_db=round(over, 1),
                    between_words_db=None if under is None else round(under, 1), voice_pitch_hz=f0)
        out += [f"- speech: {len(words)} words, {rate:.1f} a second, first word at {stamp(first)}"]
        if under is None:
            out += ["- no gaps between words, so the music level could not be measured"]
        elif under < SILENT_DB:
            out += ["- nothing audible plays between the words"]
        else:
            out += [f"- what plays between the words sits {over - under:.1f} dB under the voice"]
            if over - under < TOO_CLOSE_DB:
                warn.append(f"between words, music and effects are only {over - under:.1f} dB under the voice (aim for about 15): words may be hard to hear")
        if f0:
            out += [f"- voice pitch about {f0} Hz"]
        if gaps:
            g = max(gaps, key=lambda g: g[1] - g[0])
            out += [f"- pauses over 0.45 s: {len(gaps)}, longest {g[1] - g[0]:.1f} s at {stamp(g[0])}"]
        if first > 1:
            warn.append(f"nothing is said until {stamp(first)}")
    else:
        out += ["- no speech found"]
    out += [f"- silences of 0.25 s or more: {', '.join(f'{stamp(s)}-{stamp(e)}' for s, e in silences) or 'none'}",
            f"- sudden hits{' between words' if words else ''}: {', '.join(map(stamp, hits)) or 'none'}", ""]
    for s, e in silences:
        if e - s >= 1 and s > 0 and e < info["seconds"] - 0.3:
            warn.append(f"dead air: {e - s:.1f} s of silence at {stamp(s)}")
    if peak is not None and peak > -0.5:
        warn.append(f"the loudest moment reaches {peak:.1f} dB and may crackle")
    if lufs is not None and lufs < -20:
        warn.append(f"quiet: {lufs:.0f} LUFS, about {-14 - lufs:.0f} dB under what YouTube plays at")

    if script is not None:
        match, diffs = compare(script, words)
        data.update(script_match=match, script_differences=diffs)
        out += ["## Script against what was heard", f"- match {match:.0%}"]
        out += [f"- {stamp(d['t'])}  " + (f"script \"{d['script']}\", heard \"{d['heard']}\"" if d["script"] and d["heard"] else
                f"not heard: \"{d['script']}\"" if d["script"] else f"not in the script: \"{d['heard']}\"") for d in diffs[:40]]
        out += [f"- and {len(diffs) - 40} more in data.json"] if len(diffs) > 40 else []
        out += [""]
        if diffs:
            warn.append(f"{len(diffs)} place{'s' if len(diffs) > 1 else ''} where the voice does not match the script")
    if lines:
        out += ["## What is said", ""] + [f"- {stamp(l['start'])}  {l['text']}" for l in lines] + [""]
    return out


def main():
    ap = argparse.ArgumentParser(description="Measure how a video or audio file sounds and is cut.")
    ap.add_argument("file")
    ap.add_argument("--out", help="folder for the report (default: <file name>-ear next to the file)")
    ap.add_argument("--script", help="text file with the lines that should be spoken")
    ap.add_argument("--model", default="base.en", help="Whisper model: base.en (quick), small.en (better), small (other languages)")
    ap.add_argument("--scene", type=float, default=0.28, help="cut sensitivity: lower finds more cuts")
    ap.add_argument("--strict", action="store_true", help="exit with code 1 when there are warnings")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf8", errors="replace")
    need_ffmpeg()
    path = Path(a.file).resolve()
    if not path.is_file():
        sys.exit(f"no such file: {path}")
    script = Path(a.script).read_text(encoding="utf8") if a.script else None
    info = probe(path)
    work = Path(a.out) if a.out else path.with_name(path.stem + "-ear")
    work.mkdir(parents=True, exist_ok=True)

    data, warn, body = {"file": path.name, **info}, [], []
    with ThreadPoolExecutor(3) as ex:       # ffmpeg does these three passes at the same time
        found = ex.submit(cuts, path, a.scene) if info["has_video"] else None
        audio = ex.submit(load_audio, path) if info["has_audio"] else None
        loud = ex.submit(loudness, path) if info["has_audio"] else None
    if info["has_audio"] and len(audio.result()) > SR // 2:
        body += listen(a, info, audio.result(), loud.result(), script, data, warn)
    else:
        body += ["## Sound", "- no sound to measure", ""]
        warn.append("the file has no sound")
    if info["has_video"]:
        body += look(path, info, found.result(), work, data, warn)

    size = f", {info['width']}x{info['height']}, {info['fps']:g} fps" if info["has_video"] else ""
    head = [f"# {path.name}", "", f"{stamp(info['seconds'])} long{size}", "", "## Warnings"] + ([f"- {w}" for w in warn] or ["- none"]) + [""]
    note = "_Measured, not heard. The words are a machine transcript and can be wrong; these numbers cannot say whether a voice or a song sounds good._"
    data["warnings"] = warn
    report = "\n".join(head + body + [note, ""])
    (work / "report.md").write_text(report, encoding="utf8")
    (work / "data.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf8")
    print(report)
    print(f"saved in {work}")
    return 1 if a.strict and warn else 0


if __name__ == "__main__":
    sys.exit(main())
