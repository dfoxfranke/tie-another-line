"""Render a score-timed stack of local recordings with optional overlaps."""

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
from align import HZ, stretch
from compare import audio
from scipy.signal import butter, sosfilt


def level(x):
    x = x[: len(x) // 4800 * 4800]
    power = np.mean(x.reshape(-1, 4800, 2) ** 2, axis=(1, 2))
    keep = power > max(1.0e-10, power.max() * 0.003)
    if not keep.any():
        raise ValueError("silent input")
    return 10 * np.log10(power[keep].mean())


def master(config):
    data = json.loads(config.read_text())
    duration = data["seconds"]
    size = round(HZ * duration)
    total = np.zeros((size, 2), np.float32)
    for source in data["layers"]:
        f = config.parent / source["file"]
        y = audio(f, HZ, 2).copy()
        y = sosfilt(
            butter(
                2, source.get("highpass", 38), fs=HZ, btype="highpass", output="sos"
            ),
            y,
            axis=0,
        )
        scale = source.get("scale", 1)
        if abs(scale - 1) > 0.025:
            raise ValueError("check tempo manually")
        if scale != 1:
            y = stretch(y, scale)
        offset = round(HZ * source.get("at", 0))
        left = max(0, offset)
        right = min(size, offset + len(y))
        if right <= left:
            raise ValueError("layer outside timeline")
        y = y[left - offset : right - offset].copy()
        y *= 10 ** ((source["active_db"] - level(y)) / 20.0)
        t = np.arange(left, right) / HZ
        for key in ["in", "out"]:
            if key in source:
                a, b = source[key]
                if not 0 <= a < b <= duration:
                    raise ValueError("fade must be within the master")
                val = np.clip((t - a) / (b - a), 0, 1)
                y *= np.sin(np.pi * 0.5 * (val if key == "in" else 1 - val))[:, None]
        total[left:right] += y
    # A common mastering gain keeps comparisons honest. Catch only isolated peaks.
    vol = data.get("gain_db", 0)
    out = config.with_suffix(".wav")
    fx = f"volume={vol}dB,alimiter=limit=0.79:attack=5:release=85:level=0:latency=1,afade=t=out:st={duration - 0.13}:d=0.13"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            str(HZ),
            "-ac",
            "2",
            "-i",
            "pipe:0",
            "-af",
            fx,
            "-c:a",
            "pcm_s24le",
            str(out),
        ],
        input=total.astype("<f4").tobytes(),
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(out),
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "1",
            "-metadata",
            "title=" + data.get("title", config.stem),
            str(config.with_suffix(".mp3")),
        ],
        check=True,
    )
    print(out, duration, "s, active dB before gain", round(float(level(total)), 1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config", type=Path, nargs="+")
    for path in ap.parse_args().config:
        master(path)
