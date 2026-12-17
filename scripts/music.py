# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["numpy>=1.26", "librosa>=0.10", "torch>=2.4", "transformers>=4.45"]
# [tool.uv.sources]
# torch = { index = "pytorch-cpu" }
# [[tool.uv.index]]
# name = "pytorch-cpu"
# url = "https://download.pytorch.org/whl/cpu"
# explicit = true
# ///
"""claude-ear music: choose background music by analysis, for a model that cannot hear.

    uv run music.py index DIR [DIR...]                       listen to every track once (saved in DIR/.claude-ear.json)
    uv run music.py pick "upbeat playful funk, light" DIR    rank the tracks for a video, with the second to start from
           [--dur 40] [--top 5] [--avoid name,name] [--bpm 112] [--json]
    uv run music.py describe FILE                            what one track sounds like

CLAP (laion/clap-htsat-unfused), a model trained on audio paired with text, scores how well ten-second
pieces of a track match words like "playful funk". librosa measures tempo, beat strength and beats.
Everything runs on this computer; the model (about 600 MB) is downloaded once.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("DISABLE_SAFETENSORS_CONVERSION", "1")   # otherwise the model is downloaded twice

MODEL = "laion/clap-htsat-unfused"   # larger_clap_music loads but gave random scores with transformers 5
SR = 48000
WINDOW = 10.0
CACHE = ".claude-ear.json"
TYPES = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus"}
TAGS = {
    "mood": ["energetic", "upbeat", "happy", "playful", "fun", "quirky", "curious", "confident", "groovy", "bouncy", "chill", "relaxed",
             "calm", "dreamy", "sad", "melancholic", "dark", "tense", "suspenseful", "epic", "inspiring", "romantic", "aggressive",
             "sleepy", "boring", "cheesy"],
    "genre": ["funk", "hip hop", "trap", "lo-fi", "jazz", "pop", "electronic", "house", "rock", "acoustic", "orchestral", "corporate",
              "ambient", "reggae", "latin", "country", "piano ballad", "cinematic"],
    "sound": ["singing vocals", "rap vocals", "instrumental with no vocals", "strong drums", "no drums", "slap bass", "electric guitar",
              "piano", "synth", "whistling", "brass", "strings", "claps"],
}
NAMES = sum(TAGS.values(), [])
# unwanted under a narrator, unless the brief asks for it
UNWANTED = ["singing vocals", "rap vocals", "sad", "melancholic", "sleepy", "boring", "aggressive"]
ASKS_FOR = {"singing vocals": ("sing", "vocal", "song"), "rap vocals": ("rap",), "sad": ("sad", "melanchol", "emotional"),
            "melancholic": ("sad", "melanchol", "emotional"), "sleepy": ("sleep", "calm", "lullaby", "ambient"), "boring": (),
            "aggressive": ("aggressive", "angry", "intense", "hard")}
_clap = None


def clap():
    global _clap
    if _clap is None:
        import torch
        from transformers import ClapModel, ClapProcessor
        torch.set_num_threads(max(1, (os.cpu_count() or 2) - 1))
        _clap = ClapModel.from_pretrained(MODEL).eval(), ClapProcessor.from_pretrained(MODEL)
    return _clap


def embed(kind, **inputs):
    import torch
    model, proc = clap()
    with torch.no_grad():
        e = getattr(model, f"get_{kind}_features")(**proc(return_tensors="pt", **inputs))
    e = getattr(e, "pooler_output", e)      # transformers 5 wraps the result
    return (e / e.norm(dim=-1, keepdim=True)).numpy()


def text_emb(texts):
    return embed("text", text=[f"{t} music" if len(t.split()) < 4 else t for t in texts], padding=True)


def load(path):
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True, stdin=subprocess.DEVNULL)
    y = np.frombuffer(r.stdout, dtype=np.float32)
    if len(y) < SR:
        raise ValueError(r.stderr.decode(errors="replace").strip() or "shorter than a second")
    return y


def analyse(path, tags):
    import librosa
    y = load(path)
    dur = len(y) / SR
    low = librosa.resample(y, orig_sr=SR, target_sr=22050)
    onsets = librosa.onset.onset_strength(y=low, sr=22050)
    tempo, beats = librosa.beat.beat_track(onset_envelope=onsets, sr=22050, start_bpm=110)
    starts = [0.0] if dur <= WINDOW + 1 else np.linspace(min(3.0, dur - WINDOW), max(0.0, dur - WINDOW - 3), 4)
    emb = embed("audio", audio=[y[int(s * SR): int((s + WINDOW) * SR)] for s in starts], sampling_rate=SR)
    score = emb.mean(0) @ tags.T
    return {"size": os.path.getsize(path), "dur": round(dur, 1), "bpm": round(float(np.atleast_1d(tempo)[0])),
            "punch": round(float(np.percentile(onsets, 95) / (np.median(onsets) + 1e-6)), 1),
            "beats": [round(float(b), 2) for b in librosa.frames_to_time(beats, sr=22050)],
            "windows": [{"at": round(float(s), 1), "emb": e.round(5).tolist()} for s, e in zip(starts, emb)],
            "tags": {n: round(float(s), 3) for n, s in zip(NAMES, score)}}


def read_cache(d):
    p = Path(d) / CACHE
    return json.loads(p.read_text(encoding="utf8")) if p.exists() else {}


def index(dirs):
    tags = None
    for d in map(Path, dirs):
        if not d.is_dir():
            sys.exit(f"no such folder: {d}")
        files = sorted(f for f in d.iterdir() if f.suffix.lower() in TYPES)
        old = read_cache(d)
        cache = {f.name: old[f.name] for f in files if old.get(f.name, {}).get("size") == f.stat().st_size}
        todo = [f for f in files if f.name not in cache]
        print(f"{d}: {len(files)} tracks, {len(todo)} new", flush=True)
        for i, f in enumerate(todo, 1):
            tags = text_emb(NAMES) if tags is None else tags
            try:
                cache[f.name] = analyse(f, tags)
            except Exception as ex:
                print(f"  skipped {f.name}: {ex}", flush=True)
            if i % 10 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)}", flush=True)
                save(d, cache)
        if set(old) != set(cache):
            save(d, cache)


def save(d, cache):
    tmp = d / (CACHE + ".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf8")
    tmp.replace(d / CACHE)


def pick(brief, dirs, dur, top, avoid, bpm):
    tracks = [(Path(d) / k, v) for d in dirs for k, v in read_cache(d).items()]
    if not tracks:
        sys.exit("nothing indexed there yet. Run first: music.py index " + " ".join(map(str, dirs)))
    wants = [b.strip() for b in brief.split(",") if b.strip()]
    if not wants:
        sys.exit("the brief is empty. Describe the sound, for example: \"upbeat playful funk, light\"")
    unwanted = [t for t in UNWANTED if not any(w in brief.lower() for w in ASKS_FOR[t])]
    want_emb, bad_emb = text_emb(wants), text_emb(unwanted)
    # compare tags with the library's average, so a lean shared by every track cancels out
    table = np.array([[v["tags"][n] for n in NAMES] for _, v in tracks])
    z = (table - table.mean(0)) / (table.std(0) + 1e-3)
    col = {n: i for i, n in enumerate(NAMES)}
    enough = len(tracks) >= 5       # with fewer tracks an average says nothing
    rows = []
    for (path, v), zs in zip(tracks, z):
        if v["dur"] < dur * 0.6 or any(a.lower() in path.name.lower() for a in avoid):
            continue
        best, at, fit = max((3 * float((e @ want_emb.T).mean()) - 2 * max(0.0, float((e @ bad_emb.T).max()) - 0.05),
                             w["at"], float((e @ want_emb.T).mean())) for w in v["windows"] for e in [np.array(w["emb"])])
        vocal = max(zs[col["singing vocals"]], zs[col["rap vocals"]])
        score = best + 0.03 * min(v["punch"], 8) / 8
        if "singing vocals" in unwanted:
            score -= 0.06 * max(0.0, vocal - 0.5)
        if bpm and v["bpm"]:
            score += 0.08 * (1 - min(1, abs(v["bpm"] - bpm) / 40))
        at = max(0.0, min(at, v["dur"] - dur))                         # leave enough music after the start
        at = next((b for b in v["beats"] if b >= at - 0.01 and b + dur <= v["dur"]), at)   # come in on a beat
        order = np.argsort(-zs)
        rows.append({"file": str(path), "score": round(float(score), 3), "start": round(at, 2), "bpm": v["bpm"], "punch": v["punch"],
                     "seconds": v["dur"], "fit": round(fit, 3), "may_have_vocals": enough and bool(vocal > 1) and max(v["tags"]["singing vocals"], v["tags"]["rap vocals"]) > v["tags"]["instrumental with no vocals"],
                     "tags": [NAMES[i] for i in order if NAMES[i] not in TAGS["sound"]][:5] if enough else []})
    return sorted(rows, key=lambda r: -r["score"])[:top]


def main():
    ap = argparse.ArgumentParser(description="Choose background music by analysis.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("index", help="listen to every track in a folder once")
    s.add_argument("dirs", nargs="+")
    s = sub.add_parser("pick", help="rank indexed tracks for a brief")
    s.add_argument("brief", help="sound words, comma separated: \"upbeat playful funk, light\"")
    s.add_argument("dirs", nargs="+")
    s.add_argument("--dur", type=float, default=40, help="seconds of music the video needs")
    s.add_argument("--top", type=int, default=5)
    s.add_argument("--avoid", default="", help="parts of file names to leave out, comma separated")
    s.add_argument("--bpm", type=float, help="prefer tracks near this tempo")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("describe", help="what one track sounds like")
    s.add_argument("file")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf8", errors="replace")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg not found. Install it: https://ffmpeg.org/download.html")

    if a.cmd == "index":
        index(a.dirs)
    elif a.cmd == "pick":
        rows = pick(a.brief, a.dirs, a.dur, a.top, [x.strip() for x in a.avoid.split(",") if x.strip()], a.bpm)
        if a.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False))
        elif not rows:
            print(f"no track is long enough for {a.dur:g} s")
        else:
            for i, r in enumerate(rows, 1):
                print(f"{i}. {Path(r['file']).name}  score {r['score']:.2f}  start at {r['start']:.1f} s  {r['bpm']} bpm"
                      f"{'  (may have vocals, listen first)' if r['may_have_vocals'] else ''}")
                if r["tags"]:
                    print(f"   next to your other tracks, more: {', '.join(r['tags'])}")
    else:
        if not Path(a.file).is_file():
            sys.exit(f"no such file: {a.file}")
        info = analyse(a.file, text_emb(NAMES))
        print(f"{info['dur']:.0f} s, {info['bpm']} bpm, beat strength {info['punch']}")
        for group, names in TAGS.items():
            print(f"{group}: " + ", ".join(f"{n} {info['tags'][n]:.2f}" for n in sorted(names, key=lambda n: -info["tags"][n])[:5]))


if __name__ == "__main__":
    main()
