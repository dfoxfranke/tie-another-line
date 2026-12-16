"""Apply small, smooth EQ corrections across aligned solo takes of the same melody."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import firwin2, oaconvolve, welch

from align import HZ
from compare import audio


def profile(x):
    # Wider than a formant, to avoid trying to change individual vowels.
    f, power = welch(x.mean(axis=1), HZ, nperseg=4096)
    ratios = f[:, None] / np.array([280, 550, 1050, 2100, 4200, 8400])
    bands = np.exp(-0.5 * (np.log2(np.maximum(ratios, 1e-6)) / 0.47) ** 2)
    if power.sum() <= 1e-12:
        raise ValueError("Silent source")
    return 10 * np.log10(np.maximum(power @ bands / power.sum(), 1e-10))


def match_tone(sources, output):
    output.mkdir(parents=True, exist_ok=True)
    spectra = np.array([profile(audio(src, HZ, 2)) for src in sources])
    gains = np.clip(0.8 * (np.median(spectra, axis=0) - spectra), -3, 3)
    rows = []
    for i, (src, db) in enumerate(zip(sources, gains), 1):
        x = audio(src, HZ, 2)
        dest = output / f"solo-{i}.wav"
        if dest.resolve() in [p.resolve() for p in sources]:
            raise ValueError("Use an output folder separate from the sources")
        kernel = firwin2(
            1025,
            [0, 280, 550, 1050, 2100, 4200, 8400, 16000, HZ / 2],
            10 ** (np.r_[db[0], db, 0, 0] / 20),
            fs=HZ,
        )
        y = oaconvolve(x, kernel[:, None], mode="same", axes=0)
        wavfile.write(dest, HZ, y.astype("float32"))
        rows.append(
            dict(source=str(src), file=dest.name, gains_db=db.round(3).tolist())
        )
    (output / "tone.json").write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("sources", type=Path, nargs="+")
    args = parser.parse_args()
    match_tone(args.sources, args.output)
