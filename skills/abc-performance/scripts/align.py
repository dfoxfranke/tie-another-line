"""Align a solo vocal to the score using slow, bounded clock corrections between rests."""

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
import parselmouth
from compare import SR, audio, pitch_report, read_score
from scipy.io import wavfile

HZ = 48000


def stretch(x, scale):
    # Input is the performance. A fast performance has scale below one.
    if abs(1 - scale) < 0.0001:
        return x
    fmt = ["-ar", str(HZ), "-ac", str(x.shape[1]), "-f", "f32le"]
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            *fmt,
            "-i",
            "pipe:0",
            "-af",
            f"rubberband=tempo={scale}:pitch=1",
            *fmt,
            "pipe:1",
        ],
        input=x.astype("<f4").tobytes(),
        stdout=subprocess.PIPE,
        check=True,
    )
    return np.frombuffer(proc.stdout, "<f4").reshape(-1, x.shape[1])


def fit(group, f0, times, max_drift=0.02):
    if not 0 < max_drift <= 0.03:
        raise ValueError("Check source timing manually above 3% drift")
    # One line per continuous passage. The singer keeps local timing and pitch.
    a, b = group[0][0], group[-1][1]
    t, p = [], []
    for start, end, n, *_ in group:
        t.extend(
            np.linspace(start + 0.2 * (end - start), end - 0.1 * (end - start), 12)
        )
        p.extend([n] * 12)
    t, p = np.array(t), np.array(p)

    def search(offsets, slopes):
        best = (-1.0, 0.0, 0.0)
        for slope in slopes:
            obs = t[None, :] + offsets[:, None] + (t - a) * slope
            ix = np.rint((obs - times[0]) / (times[1] - times[0])).astype(int)
            err = np.abs(f0[ix.clip(0, len(f0) - 1)] - p)
            match = (
                np.clip(1.45 - err, 0, 1).mean(axis=1)
                - abs(slope) * 0.8
                - np.abs(offsets) * 0.04
            )
            k = match.argmax()
            best = max(best, (float(match[k]), float(offsets[k]), float(slope)))
        return best

    _, lag, drift = search(
        np.arange(-0.40, 0.401, 0.02), np.arange(-max_drift, max_drift + 0.0001, 0.002)
    )
    val, lag, drift = search(
        lag + np.arange(-0.02, 0.0201, 0.005), drift + np.arange(-0.002, 0.0021, 0.0005)
    )
    if val < 0.4 or abs(drift) > max_drift + 0.0001 or abs(lag) > 0.40:
        raise ValueError(
            f"Weak vocal fit at {a:.2f}s ({val:.2f}). Inspect the source or use another take."
        )
    return {
        "start_s": a,
        "end_s": b,
        "offset_s": lag,
        "scale": 1 + drift,
        "fit": round(val, 3),
    }


def align(midi, source, out, first, entries=None, max_drift=0.02):
    notes, _bar, duration = read_score(midi)
    if len({i for *_, i in notes}) != 1:
        raise ValueError("Use a melody-only MIDI")
    phrases = []
    for event in notes:
        if not phrases or event[0] - phrases[-1][-1][1] > 0.90:
            phrases.append([])
        if phrases[-1] and event[0] < phrases[-1][-1][1] - 0.015:
            raise ValueError("Overlapping melody notes")
        phrases[-1].append(event)
    floor = max(60, 440 * 2 ** ((min(e[2] for e in notes) - 69 - 5) / 12))
    ceiling = max(650, 440 * 2 ** ((max(e[2] for e in notes) - 69 + 4) / 12))
    pitch = parselmouth.Sound(audio(source).astype(float), SR).to_pitch_ac(
        time_step=0.005, pitch_floor=floor, pitch_ceiling=ceiling
    )
    f0 = 69 + 12 * np.log2(np.maximum(pitch.selected_array["frequency"], 1) / 440)
    x = audio(source, HZ, 2)
    y = np.zeros((round(duration * HZ), 2), dtype="float32")
    diagnostics = []
    if entries is not None and len(entries) != len(phrases):
        raise ValueError(f"Expected {len(phrases)} recorded phrase entry times")
    for index, group in enumerate(phrases):
        # A cover may shorten an intro or insert silent bars between phrases.
        guess = 0 if entries is None else entries[index] - group[0][0]
        info = fit(group, f0, pitch.xs() - guess, max_drift)
        info["offset_s"] += guess
        a, b, shift, ratio = (
            info["start_s"],
            info["end_s"],
            info["offset_s"],
            info["scale"],
        )
        left = max(0, a - 0.34)
        right = min(duration, b + 0.43)
        i0 = round((a + shift + (left - a) * ratio) * HZ)
        i1 = round((a + shift + (right - a) * ratio) * HZ)
        section = x[max(0, i0) : i1]
        if not len(section) or i1 < 0 or i1 - len(x) > 0.43 * HZ:
            raise ValueError("Missing end of recorded phrase")
        if i0 < 0:
            section = np.pad(section, ((-i0, 0), (0, 0)))
        segment = stretch(section, ratio).copy()
        start = round(left * HZ)
        segment = segment[: min(len(y) - start, round((right - left) * HZ))]
        n = min(round(0.065 * HZ), len(segment) // 3)
        if left > 0:
            segment[:n] *= np.linspace(0, 1, n)[:, None]
        segment[-n:] *= np.linspace(1, 0, n)[:, None]
        y[start : start + len(segment)] += segment
        diagnostics.append(info)
    wavfile.write(out, HZ, y)
    report = pitch_report(midi, out, first, 1, 0)
    report["passages"] = diagnostics
    report["input"] = str(source)
    out.with_suffix(".pitch.json").write_text(json.dumps(report, indent=2) + "\n")
    print(out, {k: v for k, v in report.items() if k != "notes"})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("midi", "source", "output"):
        p.add_argument(field, type=Path)
    p.add_argument("--first", type=int, default=1)
    p.add_argument(
        "--entries",
        nargs="+",
        type=float,
        help="Recorded onset seconds for each phrase separated by >0.90s in MIDI",
    )
    p.add_argument(
        "--max-drift",
        type=float,
        default=0.02,
        help="Maximum fractional rate correction after checking recorded word timings",
    )
    a = p.parse_args()
    align(a.midi, a.source, a.output, a.first, a.entries, a.max_drift)
