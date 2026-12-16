"""Compare rendered audio with effective note times, including leading MIDI rests."""

import argparse
import json
import subprocess
from pathlib import Path

import mido
import numpy as np
from prepare import events, timing
from scipy.ndimage import gaussian_filter1d, maximum_filter1d

SR = 12000
FPS = 50


def audio(path, rate=SR, channels=1):
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-ac",
            str(channels),
            "-ar",
            str(rate),
            "-f",
            "f32le",
            "-",
        ]
    )
    return np.frombuffer(data, "<f4").reshape(-1, channels).squeeze()


def read_score(path):
    m = mido.MidiFile(path)
    n, d, tempo = timing(m)
    step = tempo / 1e6 / m.ticks_per_beat
    bar = tempo / 1e6 * n * 4 / d
    notes = []
    for i, track in enumerate(m.tracks):
        held = {}
        for t, x in events(track):
            if x.type == "note_on" and x.velocity:
                held.setdefault(x.note, []).append((t, x.velocity))
            elif x.type in ["note_off", "note_on"]:
                on, velocity = held[x.note].pop(0)
                notes.append((on * step, t * step, x.note, velocity, i))
        if any(held.values()):
            raise ValueError("hanging note")
    return sorted(notes), bar, m.length


def spectrum(y):
    # Semitone peaks, with sub-bin interpolation and mild harmonic suppression.
    w = 1536
    n = 4096
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(y, w // 2), w)[
        :: SR // FPS
    ]
    mids = np.arange(30, 98)
    result = []
    for k in range(0, len(frames), 500):
        x = frames[k : k + 500]
        spec = np.abs(np.fft.rfft(x * np.hanning(w), n))
        peaks = (spec == maximum_filter1d(spec, 3, axis=1)) & (
            spec > spec.max(axis=1, keepdims=True) * 0.045
        )
        a, b = np.where(peaks[:, 1:-1])
        b += 1
        l, center, r = [spec[a, b + j] for j in [-1, 0, 1]]
        hz = (b + 0.5 * (r - l) / np.maximum(2 * center - r - l, 1e-12)) * SR / n
        p = 69 + 12 * np.log2(hz / 440) - mids[0]
        out = np.zeros((len(x), len(mids)))
        for j in (0, 1):
            ix = np.floor(p).astype(int) + j
            mask = (ix >= 0) & (ix < len(mids))
            np.add.at(
                out,
                (a[mask], ix[mask]),
                (center[mask] ** 0.76) * (1 - np.abs(ix[mask] - p[mask])),
            )
        for h, ratio in [(12, 0.38), (19, 0.35), (24, 0.16)]:
            out[:, h:] = np.maximum(out[:, h:] - ratio * out[:, :-h], 0)
        result.append(out)
    return np.vstack(result), np.sqrt((frames**2).mean(axis=1))


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-10)


def chroma(x):
    z = np.zeros((len(x), 12))
    for j in range(x.shape[1]):
        z[:, (j + 30) % 12] += x[:, j]
    return unit(z)


def match(midi, wav, first, links):
    notes, bar, dur = read_score(midi)
    y = audio(wav)
    spec, amp = spectrum(y)
    obs = chroma(spec)
    target = np.zeros((round(dur * FPS), spec.shape[1]))
    env = np.zeros(len(target))
    for a, b, p, v, i in notes:
        if not 30 <= p < 98:
            raise ValueError("pitch outside analysis range, MIDI 30–97")
        sl = slice(round(a * FPS), max(round(a * FPS) + 1, round(b * FPS)))
        target[sl, p - 30] += v
        env[sl] += v**2
    ref = chroma(target)
    active = env > 0
    idx = np.where(active)[0][::3]

    def align(offset, ratio):
        pos = np.rint(idx * ratio + offset).astype(int)
        ok = (pos >= 0) & (pos < len(obs))
        return np.sum(obs[pos[ok]] * ref[idx[ok]]) / len(idx)

    _, off, rate = max(
        (align(i, r), i, r)
        for i in range(-25, 26, 2)
        for r in np.arange(0.98, 1.021, 0.002)
    )
    _, off, rate = max(
        (align(i, r), i, r)
        for i in range(off - 3, off + 4)
        for r in np.arange(rate - 0.002, rate + 0.0021, 0.00025)
    )
    pos = np.rint(np.arange(len(ref)) * rate + off).astype(int)
    ok = (pos >= 0) & (pos < len(obs))
    pos = pos.clip(0, len(obs) - 1)
    sim = (obs[pos] * ref).sum(axis=1) * ok
    env = gaussian_filter1d(np.sqrt(env), 4)
    rms = gaussian_filter1d(amp[pos], 4)
    corr = np.corrcoef(env, rms)[0, 1] if min(np.std(env), np.std(rms)) > 1e-8 else None
    bars = {}
    for b in range(round(dur / bar)):
        sl = slice(round(b * FPS * bar), round((b + 1) * FPS * bar))
        if any(active[sl]):
            bars[first + b] = round(float(sim[sl][active[sl]].mean()), 3)
    report = {
        "wav": wav.name,
        "duration_s": round(len(y) / SR, 3),
        "score_s": round(dur, 3),
        "offset_s": off / FPS,
        "time_scale": round(float(rate), 5),
        "chroma_cosine": round(float(sim[active].mean()), 3),
        "envelope_correlation": round(float(corr), 3) if corr is not None else None,
        "weakest_bars": sorted(bars, key=bars.get)[:5],
    }
    # Report prominent pitch-class evidence to review, never certify absence from a mix.
    checks = []
    for l in links:
        lo, hi, pcs = l.split(":")
        allowed = set(map(int, pcs.split(",")))
        begin, end = (int(lo) - first) * bar, (int(hi) + 1 - first) * bar
        if not 0 <= begin < end <= dur + 0.001:
            raise ValueError("link outside excerpt")
        wrong = [
            (round(a, 3), p, i)
            for a, b, p, v, i in notes
            if a < end - 0.002 and b > begin + 0.002 and p % 12 not in allowed
        ]
        sel = np.arange(round((begin + 0.09) * FPS), round((end - 0.09) * FPS))
        power = obs[pos[sel]]
        strongest = np.argmax(power, axis=1)
        strongest[
            (np.max(power, axis=1) < 0.1)
            | (amp[pos[sel]] < amp.max() * 0.015)
            | (~ok[sel])
        ] = -1
        flags = {
            k: round(float(np.mean(strongest == k)), 3)
            for k in range(12)
            if k not in allowed
        }
        checks.append(
            {
                "bars": [int(lo), int(hi)],
                "midi_exceptions": wrong,
                "outside_set_fraction": flags,
            }
        )
    silent = ~active
    runs = np.where(np.diff(np.r_[False, silent, False]))[0].reshape(-1, 2)
    base = np.percentile(amp[pos[active]], 65)
    report["rests"] = [
        {
            "at": round(a / FPS, 2),
            "duration": round((b - a) / FPS, 2),
            "drop_db": round(
                float(
                    20
                    * np.log10(
                        (base + 1.0e-9) / (np.median(amp[pos[a + 5 : b - 2]]) + 1.0e-9)
                    )
                ),
                1,
            ),
        }
        for a, b in runs
        if b - a >= FPS * 0.35 and ok[b - 1]
    ]
    report["links"] = checks
    report["bars"] = bars
    return report


def pitch_report(midi, wav, first, track, offset):
    import parselmouth

    notes, bar, _duration = read_score(midi)
    y = audio(wav)
    pitch = parselmouth.Sound(y.astype(float), SR).to_pitch_ac(
        time_step=0.005, pitch_floor=85, pitch_ceiling=850
    )
    freq = pitch.selected_array["frequency"]
    times = pitch.xs() - offset
    f0 = 69 + 12 * np.log2(np.maximum(freq, 1) / 440)
    rows = []
    for a, b, p, v, i in notes:
        if i != track:
            continue
        window = (times >= a + 0.23 * (b - a)) & (times < b - 0.1 * (b - a))
        voiced = f0[window & (freq > 0)]
        med = (
            round(float(np.median(voiced)), 2)
            if len(voiced) >= max(3, window.sum() * 0.32)
            else None
        )
        rows.append(
            {
                "bar": int(a / bar + 0.0001) + first,
                "at": round(a, 3),
                "written": p,
                "median": med,
                "flag": "unclear"
                if med is None
                else "check"
                if abs(med - p) > 1
                else "near",
            }
        )
    if not rows:
        raise ValueError("empty voice track")
    return {
        k: sum(r["flag"] == k for r in rows) for k in ["near", "unclear", "check"]
    } | {"offset_s": offset, "notes": rows}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("midi", type=Path)
    ap.add_argument("files", type=Path, nargs="+")
    ap.add_argument("--first", type=int, default=1)
    ap.add_argument(
        "--link",
        action="append",
        default=[],
        help="first:last:allowed_pitch_classes_from_C",
    )
    ap.add_argument(
        "--vocal", type=int, help="monophonic audio only, supply MIDI track index"
    )
    ap.add_argument("--offset", type=float, default=0)
    a = ap.parse_args()
    for f in a.files:
        data = (
            pitch_report(a.midi, f, a.first, a.vocal, a.offset)
            if a.vocal
            else match(a.midi, f, a.first, a.link)
        )
        out = f.with_suffix(".pitch.json" if a.vocal else ".compare.json")
        out.write_text(json.dumps(data, indent=2) + "\n")
        print(f.name, {k: v for k, v in data.items() if k not in ["notes", "bars"]})
