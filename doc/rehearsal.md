# Rehearse and replay a show

Rehearsal opens a local browser page without contacting lights or opening
a MIDI port. Run this from the checkout root to simulate two strings.

```sh
lyte rehearse examples/installation.toml --string-counts left 125 right 125
```

Supply one count for each Twinkly string. WLED uses the count in the
[installation file](guide.md). For a DMX-only show, omit the counts.

```sh
lyte rehearse examples/installation-laser.toml
```

Select a look and step one frame at a time. Check the string order,
fixture values and blackout. For MIDI-controlled looks, try a note and
release it. Rehearsal cannot confirm physical addresses or light output.

## Record a run

Choose a new filename. Start recording with the first frame and stop the
rehearsal normally with Ctrl+C to finish the file.

```sh
lyte rehearse examples/installation-wled.toml --string-counts left 125 --record-input show.jsonl
```

## Replay it

Use the same configuration. The recording supplies counts, timing and
controls.

```sh
lyte rehearse examples/installation-wled.toml --replay show.jsonl
```

If the result differs, check for changed scores, seeds or fixture profiles.
A damaged line or missing end marker stops replay. A missing intermediate
delivery may go undetected. Keep the original recording.
