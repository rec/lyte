# lyte review resolutions

The [original review](https://github.com/rec/lyte/blob/f57e3c4/plan/issues.md)
describes the failure cases at `8f3db73`. The numbers below match that review.

## Output safety and playback

1. Ordinary Twinkly inspection leaves the current mode alone on success and
   failure. Only an explicit realtime test requests cleanup after streaming.
2. Each track runs health checks and bounded recovery attempts on its own
   worker. Pending attempts skip that output while other strings, Art-Net,
   commands and the run clock continue. Later frames schedule retries.
3. Recovery checks discovered candidates against the MAC learned at startup
   or supplied by the installation. Each candidate gets a share of the deadline.
4. Startup checks identity before mode changes. Recovery uses a separate
   client until preparation succeeds. Shutdown rechecks the known MAC before
   sending an off command. If verification fails, check the lights manually.
5. A render failure resets part state, cached frames and ticks. Installation
   playback restarts the affected animation and its bindings together.
6. Ripples, packets and cellular automata split credit into whole work and
   remainder. They reject more than 4,096 active events or generations per
   tick. Packet drawing visits only the visible interval.
7. HTML previews, Twinkly layout exports and WLED imports stage complete
   text and publish by hard link. Existing paths, including input aliases,
   are refused. The destination filesystem must support hard links.
8. Structure review returns a document revision. Apply checks it under the
   editor lock and rejects stale drafts. Review again to see the updated diff.
9. Replay consumes each delivery once. A failed step preserves the error
   and prevents further playback or clock changes in that session.

## Timing, concurrency and resource use

10. Installation waits end on stop, the next frame or the run deadline,
    whichever comes first.
11. MIDI input counts raw polls before channel filtering. Playback errors
    no longer disconnect a working port.
12. The service captures ordered inputs with the frame under the control
    lock. Journal writes, flushes and status publication run outside it.
    A stalled flush can still delay frame delivery.
13. Recording stops with an error above 4,096 pending inputs. Only inputs
    consumed by a delivery enter the journal. Overflow leaves it unsealed.
14. Status readers see copies of completed output and timing updates,
    including a final snapshot after parallel shutdown.
15. The authoring server reads bounded requests before locking the editor
    and sends responses after releasing it.
16. Console input waits at most 30 ms for the rest of an Escape sequence,
    handles EOF and restores the terminal when leaving the input context.
17. Windows console handling uses `msvcrt`. Unix terminal imports are local
    to the Unix path. Timed ffmpeg writes use a worker on all platforms.
18. Movie audio analysis checks the 250,000-frame limit before collecting
    features. A thumbnail reads only its first window.
19. Undo counts the UTF-8 bytes of both document versions. A single edit
    above 32 MiB fails before changing the working copy.

## Results and edge cases

20. Mixed batches attach WAV data only to reactive entries. All encodes
    must succeed before publication starts. Each movie publishes separately,
    so a filesystem error during publication can leave earlier movies in place.
21. Effective controls are validated after default inheritance. An explicit
    empty list still disables inherited controls.
22. WLED parsing and hashing use the same bytes from one read.
23. Chase and wipe wrap over the inclusive segment. Wipe fills a bounded
    slice, including the final LED when a step reaches the end.
24. Searchlight heads and tails stay inside their selected segment, including
    a segment containing one LED.
25. Pulse uses a strict percentage comparison. Pulse and Larson scanner
    scale before rounding so tails longer than 256 LEDs still fade.
26. Hamiltonian advances the color phase for skipped pixels before refilling
    the cache. A regression compares a large jump with single steps.
27. RGB conversion requires exactly three channels. Generic light frames
    retain their own component counts.

## Algorithms, names and organization

28. Device assignment checks distinct hosts, matches overlapping selectors
    with augmenting paths and excludes chosen edges to detect ambiguity.
29. Prepared effects are reused until their description changes. A static
    score builds its renderer once across three test frames.
30. Unrelated MIDI and unchanged parameters skip recomposition. Input
    recording and intentional note retriggers retain their order.
31. The installation model defines accepted keys. uFor owns effect
    validation and palette defaults. Redundant helpers and tables are gone.
32. Tick and RGB names specify their units. The panel distinguishes pixel
    frames from Art-Net universes sent.
33. Production diagnostics live in `output_diagnostics.py`, terminal input
    in `terminal.py` and undo history in `authoring_history.py`.

## Documentation

34. The [README](../README.md) covers Git SSH access, environment setup
    and using the example installation alongside its library.
35. The [guide](../doc/guide.md) lists replay checks and explains why an
    omitted intermediate delivery can go undetected.
36. The guide distinguishes local browser traffic from device traffic.
    [Testing instructions](../doc/testing.md) are separate from operator
    instructions. The README no longer points users at a dated handover.

## Verification limits

The tests use simulated devices and failures. They cannot establish physical
blackout, native Windows console behavior, or every thread interleaving.
The review covered Python code, excluding internals of native dependencies.

## Additional work beyond the prompt

None.
