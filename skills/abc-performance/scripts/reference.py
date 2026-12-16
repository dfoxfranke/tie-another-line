"""Offline SoundFont reference for the prepared MIDI (no online services)."""

import argparse
import ctypes as c
from ctypes.util import find_library
from pathlib import Path

import mido
import numpy as np
from scipy.io import wavfile


def render(path, output, font):
    fs = c.CDLL(find_library("fluidsynth") or "libfluidsynth.so.3")
    void = c.c_void_p
    number = c.c_int

    def fn(name, ret, *args):
        f = getattr(fs, name)
        f.argtypes = args
        f.restype = ret
        return f

    settings = fn("new_fluid_settings", void)()
    rate = 44100
    fn("fluid_settings_setnum", number, void, c.c_char_p, c.c_double)(
        settings, b"synth.sample-rate", rate
    )
    synth = fn("new_fluid_synth", void, void)(settings)
    try:
        if (
            fn("fluid_synth_sfload", number, void, c.c_char_p, number)(
                synth, bytes(font), 1
            )
            < 0
        ):
            raise ValueError("Cannot load SoundFont")
        write = fn(
            "fluid_synth_write_float",
            number,
            void,
            number,
            void,
            number,
            number,
            void,
            number,
            number,
        )
        mapping = {
            "note_on": ("noteon", ["note", "velocity"]),
            "note_off": ("noteoff", ["note"]),
            "control_change": ("cc", ["control", "value"]),
            "pitchwheel": ("pitch_bend", ["pitch"]),
            "program_change": ("program_change", ["program"]),
        }
        m = mido.MidiFile(path)
        buf = np.zeros((round((m.length + 1) * rate), 2), dtype="float32")
        pos = 0

        def emit(end):
            nonlocal pos
            if end <= pos:
                return
            base = buf.ctypes.data + 8 * pos
            if write(synth, end - pos, base, 0, 2, base, 1, 2):
                raise RuntimeError("synthesis error")
            pos = end

        seconds = 0.0
        for msg in m:
            seconds += msg.time
            if msg.type in mapping:
                emit(round(seconds * rate))
                op, fields = mapping[msg.type]
                if msg.type == "note_on" and msg.velocity == 0:
                    op, fields = mapping["note_off"]
                values = [
                    getattr(msg, k) + (8192 if k == "pitch" else 0) for k in fields
                ]
                fn("fluid_synth_" + op, number, void, number, *[number] * len(fields))(
                    synth, msg.channel, *values
                )
        emit(len(buf))
        wavfile.write(
            output,
            rate,
            (buf * (29000 / max(0.001, np.max(np.abs(buf))))).astype("<i2"),
        )
    finally:
        fn("delete_fluid_synth", None, void)(synth)
        fn("delete_fluid_settings", None, void)(settings)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("midi", "output", "soundfont"):
        p.add_argument(field, type=Path)
    args = p.parse_args()
    render(args.midi, args.output, args.soundfont)
