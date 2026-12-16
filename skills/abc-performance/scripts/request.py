"""Build a local, auditable Suno MIDI request. No remote calls or credentials."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from prepare import digest


def words(s):
    return "".join(x for x in re.sub(r"\[[^\]]*\]", "", s).casefold() if x.isalnum())


def build(folder, description, take):
    score = json.loads((folder / "score.json").read_text())
    if digest(folder / "score.mid") != score["midi_sha256"]:
        raise ValueError("score.mid differs from manifest")
    if (folder / "lyrics.txt").is_file():
        text = (folder / "lyrics.txt").read_text().strip()
        if not text or score["mode"] == "instrumental":
            raise ValueError("check lyrics and mode")
        description = description.strip() + "\nSing exactly these words once:\n" + text
    elif score["mode"] == "vocal":
        raise ValueError("supply lyrics for singing")
    req = {
        "description": description.strip(),
        "duration": round(score["seconds"]),
        "duration_guidance": True,
        "duration_strict": True,
        "instrumental": not (folder / "lyrics.txt").exists(),
        "controls": {"style_influence": 0.65, "variety": 0, "weirdness": 0.08},
    }
    fingerprint = hashlib.sha256(
        (score["midi_sha256"] + json.dumps(req, sort_keys=True) + str(take)).encode()
    ).hexdigest()
    req["idempotency_key"] = "abc-" + fingerprint[:40]
    return req


def verify(folder):
    gen = json.loads((folder / "generation.json").read_text())
    expected = words((folder / "lyrics.txt").read_text())
    for i, clip in enumerate(gen["takes"], 1):
        alignment = folder / f"take-{i}.alignment.json"
        status = {
            "take": i,
            "metadata_matches": expected == words(clip["metadata"].get("lyrics") or ""),
        }
        if alignment.exists():
            tokens = json.loads(alignment.read_text())
            status.update(
                alignment_matches=words("".join(x["word"] for x in tokens)) == expected,
                inferred_tokens=sum(not x["success"] for x in tokens),
                line_onsets=[
                    w["start_s"]
                    for j, w in enumerate(tokens)
                    if j == 0 or "\n" in w["word"].rstrip()
                ],
            )
        print(json.dumps(status))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--description")
    p.add_argument("--take", type=int, default=1)
    p.add_argument("--check-lyrics", action="store_true")
    a = p.parse_args()
    if a.check_lyrics:
        verify(a.folder)
    else:
        if not a.description:
            p.error("supply a performance description")
        if any((a.folder / f).exists() for f in ("submission.json", "generation.json")):
            p.error(
                "reuse existing IDs or make a new run directory for a different pass"
            )
        payload = build(a.folder, a.description, a.take)
        path = a.folder / "request.json"
        if path.exists() and json.loads(path.read_text()) != payload:
            p.error("use a separate run directory")
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        print(path, payload["idempotency_key"])
