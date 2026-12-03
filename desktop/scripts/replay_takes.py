#!/usr/bin/env python3
"""Head-to-head replay of kept takes (Ticked / maintainer mode) through Hebrish's own live path, one
model after another (2026-12-03). The same audio, the same cut points, the same decoding; only the
model changes. Answers "is it the model or the harness" for invented phrases.

Input: a maintainer folder (DATA_DIR/maintainer/<day>/<row>.flac + .json, schema 1). For each take:

- live    : the take's own recorded pieces (json `pieces`: start_s, len_s, pause_s), each decoded as the
            app's worker does (Engine.transcribe_after with the previous piece as context when it was
            cut at a pause, `ref` = the take before the piece, `usual` speech level before the first
            text, VAD on). Takes without a piece log are cut again with engine.live_split in 0.5 s
            ticks at the take's live_insert_s. Raw text per piece, then disfluency.chop with the
            phantom rule off ("raw") and on ("filtered").
- whole   : the take decoded once at Stop (Engine.transcribe, VAD on), insert-as-you-go off.
- speech  : Handy-style, approximated: only the frames the app's voice detection marks as speech, each
            run padded by PAD_S on both sides, concatenated and decoded once; no speech = no decode.
            (Handy itself: Silero 0.3, 450 ms prefill and hangover; here the app's own Silero frames.)

Models: --model NAME=DIR, sherpa-onnx int8 offline transducer dirs (encoder/decoder/joiner.int8.onnx,
tokens.txt). Optional --script: a JSON with `items` [{n, text}] read in order; takes are matched to
items in recording order and scored (WER, words written where the reference is empty).

Output: JSON (--out) with every take, piece and model; print a per-model summary. CPU only. Run it
off the laptop (it decodes every take once per model and mode).

    python3 scripts/replay_takes.py --takes ~/maint --model stock=~/m/stock --model v6.1=~/m/v61 \
        --script script.json --out replay.json
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:                                    # hebrish.audio imports sounddevice; a headless replay host may lack
    import sounddevice                  # noqa: F401  it (or PortAudio), and nothing here records
except (ImportError, OSError):
    import types
    sys.modules["sounddevice"] = types.ModuleType("sounddevice")
from hebrish import disfluency, engine as E          # noqa: E402

SR = E.SAMPLE_RATE
TICK = 0.5
PAD_S = 0.45


def read_audio(p: Path) -> np.ndarray:
    import soundfile as sf
    x, sr = sf.read(str(p), dtype="float32", always_2d=False)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != SR:
        raise SystemExit(f"{p}: {sr} Hz, expected {SR}")
    return x


def takes(folder: Path):
    for j in sorted(folder.rglob("*.json")):
        meta = json.loads(j.read_text())
        a = j.with_name(meta.get("audio") or (j.stem + ".flac"))
        if not a.exists():
            a = next((j.with_suffix(s) for s in (".flac", ".wav") if j.with_suffix(s).exists()), None)
        if a:
            yield j.stem, meta, a


def pieces_of(meta, x, recut=False):
    """[(samples, pause_s)] as the app cut them; re-cut with live_split (this checkout's rules) when
    there is no log or with --recut."""
    log = [] if recut else (meta.get("pieces") or [])
    if log:
        out = []
        for i, p in enumerate(log):
            a = int(round(p["start_s"] * SR))
            b = len(x) if i == len(log) - 1 else int(round((p["start_s"] + p["len_s"]) * SR))
            out.append((x[a:b], p.get("pause_s")))
        return out, "logged"
    interval = (meta.get("decode") or {}).get("live_insert_s") or 6
    out, buf, pos, step = [], np.zeros(0, np.float32), 0, int(TICK * SR)
    while pos < len(x):
        buf = np.concatenate([buf, x[pos:pos + step]])
        pos += step
        cut = E.live_split(buf, interval, first=not out)
        if cut:
            out.append((buf[:cut[0]], cut[1]))
            buf = buf[cut[0]:]
    out.append((buf, None))
    return out, "recut"


def before(heard, n):
    out, have = [], 0
    for p in reversed(heard[:-1]):
        out.append(p)
        have += len(p)
        if have >= n:
            break
    return np.concatenate(out[::-1])[-n:] if out else None


def live(eng, pieces, usual):
    rows, parts, ctx, heard = [], [], None, []
    for samples, pause in pieces:
        heard.append(samples)
        ref = before(heard, E.REF_S * SR)
        t0 = time.monotonic()
        raw, stop = eng.transcribe_after(samples, ctx, vad=True, ref=ref, usual=None if parts else usual)
        took = time.monotonic() - t0
        if raw:
            usual = E.usual_update(usual, samples)
        disfluency.PHANTOMS = False
        kept = disfluency.chop(raw, parts[-1] if parts else "")
        disfluency.PHANTOMS = True
        filt = disfluency.chop(raw, parts[-1] if parts else "")
        if kept:
            parts.append(kept)
        rows.append({"len_s": round(len(samples) / SR, 2), "pause_s": pause, "context": ctx is not None,
                     "speech_s": round(E.speech_s(samples, ref), 2), "raw": raw, "kept": kept,
                     "filtered": filt, "decode_s": round(took, 2)})
        ctx = samples if pause else None
    return rows


def speech_only(x):
    sp = E._speech_frames(x)
    if not sp.any():
        return None
    keep = np.zeros(len(sp), bool)
    pad = int(PAD_S * SR / E.FRAME)
    for i in np.flatnonzero(sp):
        keep[max(0, i - pad): i + pad + 1] = True
    idx = np.repeat(keep, E.FRAME)[: len(x)]
    return x[: len(idx)][idx]


def norm(t):
    return re.sub(r"[^\w' ]+", " ", t.lower()).split()


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def phantoms(text):
    return [m.group(0).strip() for m in disfluency._PHANTOM.finditer(text)] + \
        (["I'm sorry."] if re.match(r"\s*I['’]m sorry\.", text) else [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--takes", type=Path, required=True)
    ap.add_argument("--model", action="append", required=True, help="NAME=DIR")
    ap.add_argument("--script", type=Path)
    ap.add_argument("--since", help="only takes whose folder day >= YYYY-MM-DD")
    ap.add_argument("--usual", type=float, help="usual speech level (levels.json) for the mic")
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--recut", action="store_true", help="ignore the logged cuts; cut again with this checkout's live_split")
    ap.add_argument("--first-cut-speech", type=float, help="override engine.FIRST_CUT_SPEECH_S (0 = the rule before 1.054)")
    a = ap.parse_args()

    if a.first_cut_speech is not None:
        E.FIRST_CUT_SPEECH_S = a.first_cut_speech
    tk = [t for t in takes(a.takes.expanduser()) if not a.since or t[2].parent.name >= a.since]
    script = json.loads(a.script.read_text())["items"] if a.script else []
    audio = {tid: read_audio(p) for tid, _, p in tk}
    cuts = {tid: pieces_of(meta, audio[tid], a.recut) for tid, meta, _ in tk}
    result = {"made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pad_s": PAD_S, "recut": a.recut,
              "first_cut_speech_s": E.FIRST_CUT_SPEECH_S, "takes": []}
    for i, (tid, meta, p) in enumerate(tk):
        item = script[i] if i < len(script) else None
        result["takes"].append({"id": tid, "audio": str(p), "seconds": round(len(audio[tid]) / SR, 2),
                                "cuts": cuts[tid][1], "app_text": meta.get("text"),
                                "app_decode": meta.get("decode"), "ref": item and item["text"],
                                "item": item and item.get("n"), "probe": item and item.get("probe"),
                                "models": {}})
    for spec in a.model:
        name, d = spec.split("=", 1)
        eng = E.Engine()
        eng.load(Path(d).expanduser(), a.threads)
        print(f"{name}: loaded {d}", flush=True)
        for t in result["takes"]:
            x = audio[t["id"]]
            rows = live(eng, cuts[t["id"]][0], a.usual)
            sp = speech_only(x)
            out = {"live_pieces": rows,
                   "live_raw": " ".join(r["kept"] for r in rows if r["kept"]),
                   "live_filtered": " ".join(r["filtered"] for r in rows if r["filtered"]),
                   "whole": eng.transcribe(x, vad=True, record=False),
                   "speech": "" if sp is None or len(sp) < SR // 4 else eng.transcribe(sp, vad=False, record=False)}
            out["phantoms"] = {k: phantoms(out[k]) for k in ("live_raw", "whole", "speech")}
            if t["ref"] is not None:
                out["score"] = {}
                for k in ("live_raw", "live_filtered", "whole", "speech"):
                    e, n = wer(t["ref"], out[k])
                    out["score"][k] = {"errors": e, "ref_words": n,
                                       "invented_words": len(norm(out[k])) if n == 0 else None}
            t["models"][name] = out
        eng.unload()
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=1))

    print(f"\n{len(result['takes'])} takes -> {a.out}")
    for spec in a.model:
        name = spec.split("=", 1)[0]
        line = [name.ljust(10)]
        for k in ("live_raw", "whole", "speech"):
            ph = sum(len(t["models"][name]["phantoms"][k]) for t in result["takes"])
            sc = [t["models"][name].get("score", {}).get(k) for t in result["takes"]]
            sc = [s for s in sc if s]
            e, n = sum(s["errors"] for s in sc), sum(s["ref_words"] for s in sc)
            inv = sum(s["invented_words"] or 0 for s in sc)
            line.append(f"{k}: phantoms {ph}" + (f", WER {e / n:.1%}, words on silent takes {inv}" if n else ""))
        print(" | ".join(line))


if __name__ == "__main__":
    main()
