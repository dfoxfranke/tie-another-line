---
name: abc-performance
description: Render an existing ABC music score as a natural performance using Suno MIDI and local audio checks. Use for score-faithful instrumental or sung auditions, isolating a written vocal melody, comparing takes, keeping the same singer across repeated sections, or assembling overlapping sections. Also supports offline preparation and checking of existing WAVs.
---

# ABC performance

Treat the edited ABC as authoritative. Keep the notation intact while evaluating interpretation. A new generation can sound different even with the same parameters. Preserve downloaded masters and reproducible local edits.

## Choose the experiment

- Read the score, voice order, text, pickup placement, section boundaries and desired sound. For a new score test a representative passage of roughly 30–50 seconds that includes a difficult entry, a rest and a transition if present. For sections use identical instrumental overlap, typically four bars. Keep long recordings on the same bar grid.
- Prefer direct multitrack MIDI for the ensemble. In trials WAV covers filled rests and reharmonized bridges. For sung material whose pitches matter, use a separate **melody-only MIDI** with the same origin and duration. Ask for one unaccompanied singer. A single combined submission can put the correct words several bars away from the written notes even when its overall tempo and harmony match.
- Reuse existing clip IDs and files for the same run. Decide whether the user wants a paid rendition or only local preparation. Use Suno's current skill and tools for account, uploads, pricing, authorization and waiting. Respect spending limits, standing approvals and tool-specific confirmation requirements. Don't batch the two passes without authorization. Report rights rejections without assuming a cause. Check both outcomes because one take can succeed. If the user requested a retry, limit it to one unchanged attempt with a new key after a definitive error. Do not alter the score to defeat a check. Continue independent work if it persists.

## Local preparation

Set `S` to the absolute `scripts` directory beside this file. Use Python 3.13 with `python3 -m venv <venv>` and `<venv>/bin/python -m pip install -r "$S/requirements.txt"` in a reusable writable environment. Below, `python` means its interpreter. Check for abc2midi and FFmpeg with rubberband and libmp3lame. Only the local reference needs libfluidsynth and a SoundFont.

The helper expects one expanded tune with a constant time signature and tempo, explicit GM programs for pitched instruments, one MIDI channel per part, and full bars from time zero. Check ABC warnings, repeats, anacruses, percussion, automatic chord accompaniment and transposing clefs before relying on track order. For an incomplete opening bar, pad all voices with matching rests in a working copy. Split at meter or tempo changes. Use 1-based inclusive bars. For an instrumental score without a vocal track, omit `--voice` and use the default ensemble mode. Adapt this example:

```bash
python "$S/prepare.py" score.abc run/band --bars 1:46 --names 'Alto,Fiddle,Guitar,Cello' --voice 1 --mode instrumental
python "$S/prepare.py" score.abc run/solo --bars 1:46 --names 'Alto,Fiddle,Guitar,Cello' --voice 1 --mode vocal --lyrics section.txt --trim-vocal 0.5
python "$S/reference.py" run/band/score.mid run/band/reference.wav /path/to/font.sf2
```

Check score.json for track programs, note counts and duration. Trim only a following pickup actually present in the range. The example excludes the final eighth from the singer, in quarter-note units. Preserve the pickup at the start. Prepare section.txt with the correct unsyllabified words and section labels, excluding following stanzas. An optional `--performance file.mid` uses an existing expressive rendering after checking meter, tempo, attack timing and pitches. Omit it when editing articulations, velocities or note lengths since these differences escape the check.

## Make and archive the takes

1. Run `python "$S/request.py" run/band --description "…"` and similarly for a vocal pass. Specify each track in order, real instrument timbres, feel, meter and beat unit, room, any exclusions and the need to preserve stops and avoid added bars. For the solo specify unaccompanied, dry, voice character, exact pitch range, no harmonies or instruments, and measured entry times. The helper appends the lyrics. Inspect request.json. For a genuinely new pair use a fresh output folder and distinct `--take` number.
2. Use one connected Suno MCP provider throughout. Check account usage. Start a MIDI upload, POST its returned multipart fields verbatim first, then the file as field `file`, then complete the upload. Pass the resulting `midi_upload_id` with request.json to audio-create. Keep temporary upload credentials and expiring URLs out of records. The tested MIDI endpoint required **simple mode** with `description` including any exact words, no separate `style` or `lyrics`, integer seconds, no audio influence. Leave model unset unless requested. The tested starting controls are 0.65 style, 0.08 weirdness, 0 variety.
3. Save the exact request, reusable idempotency key and response IDs to submission.json immediately. Reuse the same key after ambiguous failure. Call audio-wait on both IDs together until complete or error. Offer both song URLs. Save generation.json with request, charged credits, and a `takes` array in response order containing each id, url, title and returned metadata including lyrics and model. Use audio-listen as a secondary opinion. It has misidentified instruments and invented backing over nearly silent passages.
4. For songs with words, save the completed audio-lyrics-alignment words array as take-1.alignment.json and so on. Run `python "$S/request.py" run/solo --check-lyrics`. Compare line onsets against the MIDI. A forced alignment can reproduce the text even for a misplaced or cut-off line. Check first and last words.
5. Request WAV downloads individually using audio-download without confirm first. When a credit is required, obtain the required approval before confirming. On processing wait via audio-download again. Back off on rate limits and stop after bounded retries. Save originals as take-1.wav etc. Keep a ledger of unlocked clips and check actual usage deltas. Never regenerate to fix a failed download.

## Keep one singer through repeated sections

- Verify the solo MIDI attack pitches and relative onsets match before sharing a vocal reference. Render each successive set of words as a separate cover of the **same completed dry solo**. Keep the original as the parent throughout. Pass only that section's exact lyrics. Tested starting settings were audio influence 0.95, style 0.65, weirdness 0.08 and variety 0. Pilot representative lyric changes first. Covers can add accompaniment even with strong exclusions. Suno's lyric replacement can retain a previous ending.
- Wait for completed word timings. Use a fresh take for each refrain. Select candidates with complete text and regular **within-phrase** timing. Preserve every pickup. A shortened intro or extra silent bars can be handled separately. If the raw cover contains backing, check current stem pricing, tell the user the cost, and use the authorized two-part split on promising candidates only. Archive the split ID, selected vocal stem and original word timings. Check for instrumental bleed. An isolated lead is essential for pitch tracking.
- Supply recorded first-word times in seconds to `align.py --entries`, one per MIDI passage separated by a rest longer than 0.90 seconds. The helper fits pitch against the written rhythm within ±0.40 seconds of each guess and 2% rate drift. Inspect the recorded line timings before increasing `--max-drift` (fraction, capped at 0.03). Reject a weak fit or missing words. Use the same score origin for all solos and place the resulting files by the difference in written pickup times.
- Compare the same refrain in sequence with gaps and check the unique lines too. Check words independently of forced alignment, for example with a local unprompted transcription of isolated vocals. Flag ambiguous phonemes and short passing notes for listening. Optional `match_tone.py` applies up to 3 dB of smooth EQ toward the median of similar dry solo recordings. It writes numbered WAVs in input order and records the adjustment. It cannot turn different singers into one singer.

```bash
python "$S/align.py" solo.mid stem.wav aligned-2.wav --entries 0.52 19.996
python "$S/match_tone.py" tone aligned-1.wav aligned-2.wav aligned-3.wav
```

## Verify and assemble

```bash
python "$S/compare.py" run/band/score.mid run/band/take-*.wav --first 1 --link 25:26:9,1,2,4,7
python "$S/compare.py" run/solo/score.mid run/solo/take-*.wav
python "$S/align.py" run/solo/score.mid run/solo/take-1.wav run/solo/aligned.wav --first 1
python "$S/assemble.py" mix.json
```

- Use `--first` for the source bar number. Only use `--link` for actual pitch restrictions. Each specifies inclusive source bars and allowed pitch classes with C=0. Review MIDI exceptions, weak bars, silence, tempo and any persistent outside pitches. A dominant-frame check can miss quiet wrong notes and report overtones. Chroma cosine measures pitch-class overlap, not note accuracy, instrumentation or octave. Analysis covers MIDI 30–97. Check ear and score together before recommending edits.
- Compare rest drops on the raw solo. Reject added backing, shifted lines, invented words or chopped endings. Use align.py only on a monophonic recording. It estimates a bounded offset and linear clock correction for each passage between long rests and stretches the audio without retuning. Check the resulting pitch.json against the recording. It reports median pitches within one semitone, unclear windows and deviations by bar. Inspect the flagged passages, especially short notes and consonants. Reassess the source if alignment fails.
- Use relative audio paths in a mix JSON. Each layer has an active RMS target in dBFS. Start the singer slightly below the band, then adjust by ear. Times are seconds on the output timeline. For audio offset +0.02, start at −0.02. Optional `scale` is recorded seconds per written second. Use opposite `in` and `out` fade pairs at the same absolute times inside an overlap. Inspect the splice for changes in timbre, doubled attacks and key leakage. Never duplicate the overlap.

```json
{"seconds":50.18,"gain_db":1,"layers":[
  {"file":"run/band/take-1.wav","at":-0.02,"active_db":-21},
  {"file":"run/solo/aligned.wav","active_db":-22.5,"highpass":95}
]}
```

Assembly writes a 48 kHz WAV and MP3 beside the JSON. Give the config a new basename to avoid overwriting an original. Compare the master with the combined MIDI, check decoded duration and peaks, and share the best audition first with specific uncertainties. Only scale up after a representative sung test and an adjacent instrumental join work.
