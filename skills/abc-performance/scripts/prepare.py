"""Compile one expanded, constant-meter ABC tune and export a range of complete bars."""

import argparse
import collections
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

import mido


def events(track):
    tick = 0
    for msg in track:
        tick += msg.time
        yield tick, msg


def attacks(track):
    return [(t, x.note) for t, x in events(track) if x.type == "note_on" and x.velocity]


def voices(midi):
    return [t for t in midi.tracks if attacks(t)]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compile_abc(path):
    if len(re.findall(r"^X:", path.read_text(), re.MULTILINE)) != 1:
        raise ValueError("Supply a single tune with an X: header")
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "score.mid"
        proc = subprocess.run(
            ["abc2midi", str(path.resolve()), "-o", str(out)],
            check=False,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if proc.returncode or re.search(r"(?im)^\s*(error|warning)", proc.stdout):
            raise ValueError(proc.stdout)
        return mido.MidiFile(out), proc.stdout.splitlines()[0]


def timing(m):
    meters, tempos = set(), set()
    for track in m.tracks:
        for t, x in events(track):
            if x.type == "time_signature":
                meters.add((x.numerator, x.denominator))
            if x.type == "set_tempo":
                tempos.add(x.tempo)
    if len(meters) != 1 or len(tempos) != 1:
        raise ValueError("Require one explicit meter and tempo, split at changes")
    n, d = meters.pop()
    return n, d, tempos.pop()


def verify_performance(raw, perf):
    if timing(raw) != timing(perf) or len(voices(raw)) != len(voices(perf)):
        raise ValueError("Performance meter, tempo or tracks differ")
    for a, b in zip(voices(raw), voices(perf)):

        def by_pitch(t):
            return sorted((p, tick) for tick, p in attacks(t))

        left, right = by_pitch(a), by_pitch(b)
        if len(left) != len(right) or any(
            p != q or abs(t / raw.ticks_per_beat - u / perf.ticks_per_beat) > 0.03
            for (p, t), (q, u) in zip(left, right)
        ):
            raise ValueError(
                "Performance differs from compiled ABC. Rebuild or omit --performance."
            )


def add_track(m, items, end, name):
    track = m.add_track(name)
    prev = 0
    for t, evt in sorted(items, key=lambda pair: pair[0]):
        if not 0 <= t <= end:
            raise ValueError("Event outside excerpt")
        track.append(evt.copy(time=t - prev))
        prev = t
    track.append(mido.MetaMessage("end_of_track", time=end - prev))


def slice_voice(track, start, stop, chan, sung, raw):
    # Carry sounding notes and controllers across a cut. Retain rests after a cutoff.
    state, items, held = {}, [], collections.defaultdict(list)
    for t, x in events(track):
        if x.is_meta:
            continue
        t -= int(raw and t > 0)  # abc2midi inserts a one-tick setup lead
        if t >= stop:
            break
        x = x.copy(channel=chan) if hasattr(x, "channel") else x
        if x.type in ("note_on", "note_off"):
            if x.type == "note_on" and x.velocity:
                held[x.note].append((t, x))
            else:
                if not held[x.note]:
                    raise ValueError(f"Unmatched note off at {t}")
                at, on = held[x.note].pop(0)
                if t > start:
                    items.extend([(max(0, at - start), on), (t - start, x)])
        elif x.type in ("control_change", "program_change", "pitchwheel"):
            if x.type == "program_change" and sung:
                continue
            if t <= start:
                state[x.type, getattr(x, "control", None)] = x
            else:
                items.append((t - start, x))
    for pending in held.values():
        for at, on in pending:
            items.extend(
                [
                    (max(0, at - start), on),
                    (
                        stop - start,
                        mido.Message("note_off", channel=chan, note=on.note),
                    ),
                ]
            )
    if sung:
        state["voice"] = mido.Message("program_change", channel=chan, program=53)
    elif not any(x.type == "program_change" for x in state.values()):
        raise ValueError("Specify a %%MIDI program for each instrument")
    return [(0, x) for x in state.values()] + items


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("abc", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument(
        "--bars", required=True, help="first:last, inclusive, from start of file"
    )
    ap.add_argument(
        "--names", required=True, help="comma-separated names in sounding track order"
    )
    ap.add_argument(
        "--performance",
        type=Path,
        help="optional checked expressive MIDI, omit after editing ABC",
    )
    ap.add_argument("--voice", type=int, help="1-based singing track")
    ap.add_argument(
        "--mode", choices=["ensemble", "vocal", "instrumental"], default="ensemble"
    )
    ap.add_argument(
        "--trim-vocal",
        type=float,
        default=0,
        help="exclude this many final quarter beats from singer",
    )
    ap.add_argument("--lyrics", type=Path)
    a = ap.parse_args()
    if a.output.exists():
        ap.error("output exists, inspect or reuse it before creating another take")
    raw, version = compile_abc(a.abc)
    m = raw
    if a.performance:
        m = mido.MidiFile(a.performance)
        verify_performance(raw, m)
    n, d, tempo = timing(m)
    first, last = map(int, a.bars.split(":"))
    ppq = m.ticks_per_beat
    size = round(ppq * 4 * n / d)
    start, end = (first - 1) * size, last * size
    cutoff = end - round(a.trim_vocal * ppq)
    if (
        not 0
        <= start
        < cutoff
        <= end
        <= max(sum(x.time for x in t) for t in m.tracks) + 1
    ):
        ap.error("invalid bars or vocal cutoff")
    names = a.names.split(",")
    tracks = voices(m)
    if len(names) != len(tracks) or len(names) > 15:
        ap.error("need one name per sounding track (max 15)")
    if a.voice is not None and not 1 <= a.voice <= len(names):
        ap.error("invalid voice")
    if a.mode != "ensemble" and not a.voice:
        ap.error("specify --voice for part extraction")
    result = mido.MidiFile(type=1, ticks_per_beat=ppq)
    controls = {}
    for tr in m.tracks:
        for t, x in events(tr):
            if x.type in ("time_signature", "set_tempo", "key_signature") and t < end:
                if x.type == "key_signature" and t >= cutoff:
                    continue
                controls[max(0, t - start), x.type] = x
    add_track(
        result, [(t, x) for (t, _), x in controls.items()], end - start, "Conductor"
    )
    for i, track in enumerate(tracks, 1):
        sung = i == a.voice
        if (sung and a.mode == "instrumental") or (not sung and a.mode == "vocal"):
            continue
        ch = len(result.tracks) - 1
        items = slice_voice(
            track, start, cutoff if sung else end, ch + (ch >= 9), sung, m is raw
        )
        add_track(result, items, end - start, names[i - 1])
    if not any(attacks(t) for t in result.tracks):
        ap.error("no sounding notes selected")
    if a.lyrics and a.mode == "instrumental":
        ap.error("omit lyrics for an instrumental")
    out = a.output
    out.mkdir(parents=True, exist_ok=False)
    path = out / "score.mid"
    result.save(path)
    if path.stat().st_size >= 256000:
        ap.error("MIDI too large, shorten the excerpt")
    if a.lyrics and a.mode != "instrumental":
        (out / "lyrics.txt").write_text(a.lyrics.read_text())
    meta = {
        "source": a.abc.name,
        "abc_sha256": digest(a.abc),
        "converter": version,
        "performance_sha256": digest(a.performance) if a.performance else None,
        "midi_sha256": digest(path),
        "lyrics_sha256": digest(a.lyrics) if a.lyrics else None,
        "bars": [first, last],
        "mode": a.mode,
        "meter": [n, d],
        "tempo_us_quarter": tempo,
        "seconds": result.length,
        "trim_vocal_quarters": a.trim_vocal,
        "tracks": [
            {
                "name": t.name,
                "notes": len(attacks(t)),
                "programs": [x.program for x in t if x.type == "program_change"],
            }
            for t in result.tracks[1:]
        ],
    }
    (out / "score.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
