# lyte code review

Reviewed local main at `8f3db73`. Paths below are relative to `lyte/` unless
they start with `README`, `doc/`, `examples/`, `tests/` or `pyproject`.
This is a static review. The examples below are regression cases to try,
not results from operating lights, running the application or measuring speed.

## Fix first

1. **A diagnostic can turn off a running show.** README.md:15 promises a
   read-only inspection. In twinkly/diagnostic.py:124,175-185, cleanup calls
   `turn_off_with_retry` after authentication even when realtime testing is
   disabled. A failed probe can reach the same cleanup. Make ordinary inspection
   leave the mode alone. Check both success and failure with a device already
   playing, and document what an explicit realtime test leaves behind.

2. **One offline Twinkly can freeze every output.** installation.py:480-535
   sends strings in sequence, then Art-Net. twinkly/track.py:156-226 enters
   twinkly/realtime.py:163-203 synchronously on a failed health check or send.
   Each attempt gets a deadline, but the loop starts another attempt forever.
   A stop event can interrupt recovery. A duration limit or a queued blackout
   cannot advance the delivery loop. Make a recovery attempt bounded, schedule
   the next attempt on a later pass and honor the run deadline. Check that a
   healthy string and DMX keep updating while the first string stays offline.

3. **Recovery can repeatedly pick the wrong controller.** In
   twinkly/realtime.py:258-295 discovery returns the first response. The MAC
   comparison at lines 180-200 happens after selecting that host. If B always
   answers before the intended A, even scans containing A can fail forever.
   Filter all candidates by expected identity before choosing. For automatic
   playback in animate/playback.py:53-62, retain the identity learned on first
   connection so reconnection cannot silently move the show to B.

4. **A rejected host can still become the shutdown target.**
   twinkly/realtime.py:174-201 changes the live client's host, MAC and token
   before checking identity. Stop during the retry delay after a mismatch.
   twinkly/track.py:110-119 now requests blackout through a client pointing
   at B while the track still names A. Probe separately and adopt the new
   connection only after verification. Also check the expected MAC in
   `prepare` at lines 81-105 before switching modes. An address can change
   owners between discovery and connection.

5. **A transient render error can permanently stall an animation.**
   rendering.py:94-106,226-250,279-286 records the part's tick before calling
   the renderer and validating its frame. On failure the root tick stays put.
   The next attempt at that tick fails the sequential-tick check. Other parts
   may already have advanced or cached results. installation.py:500-510 keeps
   retrying. Exercise a two-part composition whose second renderer fails once
   after mutating state. Restore consistent state or explicitly restart the
   affected playback before retrying. Moving the tick assignment alone misses
   partially advanced children.

6. **A single frame can consume all memory or never finish.**
   animations/events/expanding_ripples.py:64, animations/events/packet_traffic.py:105
   and animations/simulations/cellular_automaton.py:45 subtract one from
   floating-point credit in a loop. At a credit of `2**54`, subtracting one
   rounds back to the same value. The event loops keep allocating entries and
   the automaton keeps computing. Much smaller values already make a frame
   impractical. Check the derived work per tick before allocating, reject
   excessive work and split credit into an integer count and a remainder.
   Test the bound without entering the original loop.

7. **Exports can destroy an existing file.** preview/document.py:23 and
   twinkly/command.py:62 write directly to the destination. An accidental
   input/output path collision overwrites the input. A failed write can leave
   a truncated file. Reject input aliases and check whether replacement is
   intended. For replacement, reuse reccy's `runtime.files.atomic_output`.
   For create-only publication, see the staged hard link in wled.py:525.
   Atomic replacement alone still overwrites an existing destination.

8. **Applying a reviewed draft can discard another editor's work.**
   Open the same score in two tabs. Review a structure change in A, change
   the parts in B, then apply A. authoring_structure_template.py:202-232
   sends no base revision. authoring_http.py:170-198 reads the latest text
   and authoring_composition.py:10-37 replaces its parts and operation.
   The lock covers one request, not the review interval. Use the existing
   `document_revision` in authoring.py:528 to reject stale applies and show
   a fresh diff. Check that B's working copy survives.

9. **A bad replay line can repeat the preceding delivery.**
   rehearsal.py:105-127 applies the current inputs before advancing.
   control_replay.py:26-43 consumes a bad line but leaves `next_delivery`
   pointing at the delivery already applied. With a good delivery, invalid
   JSON and an end marker, another Step can replay the good inputs and
   advance past the error. Make a read or apply error terminal for that
   replay. Repeated Step requests should preserve the error and change
   neither playback state nor time.

## Timing, concurrency and resource use

10. **Stop can wait an entire frame interval.** installation.py:489 sleeps
    until the next frame even when the run deadline comes first. At 0.01 FPS
    a one-second run can sleep close to 100 seconds. Wait on the stop event
    until the earlier of the next frame and the deadline. Check both explicit
    stop and expiry between frames.

11. **The MIDI budget counts only accepted messages.** installation.py:623-650
    wraps `input_messages` in `islice`. midi.py:53 filters channels inside
    the generator. A busy ignored channel can keep polling without yielding
    a single message or returning to rendering. Count raw polls before
    filtering. Also narrow the port error handler. A `ValueError` from
    playback currently closes a working port and resets MIDI state.

12. **Slow storage blocks operator commands.** installation.py:382-396,589-619
    holds the control lock through playback, journal writes and status
    publication. control_recording.py:69-93 flushes every delivery. A stalled
    flush can delay stop and blackout even when the disk never reports an
    error. Capture the ordered data under the lock and keep blocking writes
    outside it. Check control latency with a deliberately stalled writer.
    This is lock contention. No circular lock dependency was established.

13. **Recording can grow without a delivery.** control_recording.py:54-95
    appends accepted inputs to an unbounded list until the next delivery.
    During stalled startup or recovery, repeated control requests accumulate
    in memory. Closing writes an end marker without those inputs. Bound pending
    capture and surface overflow through the existing recording error path.
    Distinguish accepted commands from inputs actually consumed by a frame.

14. **Status can mix two different moments.** installation.py:398-448
    collects mutable output status and timing while sends at lines 510-535
    and parallel closes at lines 560-581 change them outside the control
    lock. An RPC reader can see a new state with old counts or error details.
    Publish a stable copy after each coherent update. Keep device I/O outside
    the snapshot lock.

15. **A slow browser upload can monopolize the editor.**
    authoring_http.py:89-130,277-305 takes the session lock before reading
    the request body and holds it through error responses. A partial POST makes
    other edits return busy and GET wait. Parse the bounded body before
    locking and send the completed response after releasing the lock.
    Retain the revision check from issue 8 inside the lock.

16. **Polling for a key can block playback.** fps_test.py:565-599 checks
    readiness for one byte, then does a blocking two-byte read after Escape.
    A lone Escape stalls the loop. A split arrow sequence can be misread.
    Buffer incomplete sequences with a short deadline and handle EOF. Share
    terminal setup and restoration between the two input context managers.

17. **Windows cannot import the CLI.** cli.py:13 imports fps_test.py, which
    imports Unix-only `termios` and `tty` at module scope. Even help and
    offline commands are affected. Isolate terminal handling and check
    `lyte --help` on Windows. Separately, render.py:298 uses `select` on
    ffmpeg's stdin pipe. Windows supports sockets there, so movie rendering
    needs a pipe-compatible write path as well.

18. **Audio analysis bypasses the movie limit.** render.py:200-238 checks
    the 250,000-frame ceiling after `set_audio` has analyzed and retained
    the whole WAV. Pass the ceiling to the existing `max_frames` argument
    in rendering.py:87 and make the error in audio_input.py:33-69 describe
    the caller's limit. authoring.py:179-190 also analyzes an entire track
    for a thumbnail. Read only the required feature window there.

19. **Undo history counts characters as bytes.** authoring.py:446-464
    uses string length for a byte budget and keeps at least one entry even
    when oversized. Compare equal-length ASCII and multibyte drafts. Define
    whether the limit covers encoded documents or resident memory, count
    accordingly and tell the editor when an edit cannot be kept for undo.

## Incorrect results and edge cases

20. **Mixed libraries cannot be rendered in one batch.** render.py:158-207
    selects every animation by default. Without audio, reactive entries fail.
    With audio, rendering.py:87-92 rejects ordinary entries. Earlier movies
    may already exist, blocking a rerun. Check requirements before publishing
    any movie and attach audio only where required, as authoring.py:156 does.
    Check mixed libraries in both orders.

21. **Inherited controls bypass duplicate detection.**
    installation_config.py:104-125 validates explicit control targets.
    Lines 154-177 insert defaults using `model_copy(update=...)` after that
    check. Duplicate default mappings can silently overwrite each other in
    installation_playback.py:335. Validate the effective controls with the
    same rule for inherited and explicit lists. Preserve an explicit empty
    list as an override.

22. **WLED metadata can describe different bytes from the imported data.**
    wled.py:229-248 parses JSON and separately reads the file to hash it.
    Replace the file between reads and the digest can identify another
    version. Read once, hash those bytes and parse the same buffer.

23. **Chase and wipe skip the last LED.** animations/validators.py:60-65
    wraps at the inclusive end. With four LEDs and width and step one,
    animations/events/color_chase.py:28-40 lights 0, 1, 2, 0. Large steps
    can leave the position outside the span indefinitely. Use
    `(position + step) % (end - start + 1)` for the relative offset.
    Check animations/patterns/color_wipe.py:30-43, a nonzero start, a
    one-light span and steps longer than the span.

24. **Searchlights can illuminate adjacent segments.**
    animations/events/searchlights.py:33-76 starts all heads at offset one
    even for a one-light span. Tails are clipped to the device instead of
    the configured segment. Keep heads and tails within the inclusive span.
    Check that a single selected LED in the middle never lights its neighbors.

25. **Pulse probability and long fades have boundary errors.**
    animations/events/pulse.py:34 compares a draw from 0 through 99 with
    `<= chance`. Zero still fires one time in a hundred and 99 always fires.
    Use a strict comparison for percentages. Line 40 and
    animations/events/larson_scanner.py:40 use `256 // tail`, which is zero
    above 256. Compute the scale from each distance before rounding. Check
    a tail of 300 on a device large enough to retain it.

26. **Fast Hamiltonian playback loses color phase.**
    animations/patterns/hamiltonian.py:105-125 advances the cache offset for
    skipped pixels without advancing the color counter. Compare a jump
    longer than the cache with the same distance traveled one pixel per
    tick. Advance the counter by the skipped distance before refilling.

27. **RGB validation accepts the wrong number of channels.**
    animation.py:140 and animations/validators.py:37 check component ranges
    without enforcing three values. A short sequence can fail later with
    `IndexError` and a fourth component can be ignored. Validate arity at
    the RGB boundary and keep generic multichannel frame checks separate.

## Algorithms, duplication and naming

28. **An impossible device assignment can overrun startup.**
    installation.py:152-185 stops after two solutions but explores every
    permutation when none exists. With ten wildcard selectors and nine
    devices that includes 362,880 complete nine-device assignments. Reject
    insufficient distinct candidates early. For overlapping candidate sets,
    find a bipartite matching and check uniqueness by excluding each chosen
    edge in turn. Preserve separate errors for ambiguity and no solution.

29. **Unchanged effects are rebuilt every tick.** rendering.py:164-189
    prepares a renderer, then lines 232-240 call `build_effect` again.
    animate/build.py:64 serializes and validates a model each time. Reuse
    the prepared instance for unchanged descriptions. Compare static and
    modulated scores for equal frames and measure build calls before and
    after. Do not cache solely by effect name.

30. **Unrelated MIDI traffic can trigger expensive work.**
    installation_playback.py:158-184,330 and rendering.py:116 reapply
    controls and rebuild composition data even when a message changes no
    mapped value. Compare a clock-only stream with silence. Skip unchanged
    parameter updates while preserving recording order and intentional
    note retriggers.

31. **Several rules have competing owners.** installation_config.py:240
    repeats allowed fields already declared by the strict model. Derive
    the accepted keys from that model if custom diagnostics are needed.
    Compare palette checks in animations/validators.py and
    animations/numerical.py before keeping both. The former's
    `validate_start`, `validate_step` and `validate_palette`, and
    `SEARCHLIGHT_COLORS` in animations/events/searchlights.py have no
    in-tree consumers. Check public use before removing them.

32. **Names hide units and responsibilities.** rendering.py:351 calls an
    already rate-scaled tick value `seconds`. In
    animations/patterns/hamiltonian.py, `to_float_rgb` keeps the byte range
    while animation.py's `float_color_from_rgb` normalizes to 0 through 1.
    Name the units explicitly. installation_dmx.py:172 counts universes
    sent whereas pixel outputs count frames. Label those units separately
    in panel_template.py so a two-universe show does not appear twice as fast.

33. **File boundaries make unrelated changes overlap.** fps_test.py looks
    like a test module but contains production terminal handling and multiple
    device diagnostics. Move terminal handling behind the platform boundary
    in issue 17 and name the command module for diagnostics. In authoring.py
    separate document history from rendering work when addressing issues
    18 and 19. Keep the corresponding browser behavior with the existing
    focused templates instead of growing authoring_template.py further.

## User documentation

34. **The copied installation example loses its library.** README.md:121
    copies examples/installation.toml to the root. Its `library_config` is
    `library.toml`, resolved relative to the copied file by
    installation_config.py:215. A clean checkout has no root library.toml.
    Run the example in place or show the corrected path in the copy.
    Include setup before the first command, including the Git SSH access
    needed by the tinkly source in pyproject.toml:55.

35. **The guide promises more corruption detection than replay provides.**
    doc/guide.md:270-290 says missing or damaged data is rejected. Delete
    one complete intermediate delivery while preserving timestamp order
    and the end marker. control_replay.py:26-43 accepts the file. Describe
    the checks actually performed. If detecting missing deliveries is a
    requirement, track that separately as a recording-format change.

36. **Separate operator instructions from project history.** README.md:171
    points users to a dated doc/handover.md as current state. Remove that
    pointer from the usage path and move internal verification notes from
    doc/guide.md:640-655 to contributor material. At doc/guide.md:582
    distinguish no device traffic from no networking. rehearsal_http.py
    serves a local browser connection. Keep the guide focused on what to
    run, what changes on the lights and how to recover from failures.

## Review limits

The concrete memory risks above are unbounded allocation, retained data and
indexing errors. I found no direct evidence of a dangling native pointer,
use-after-free or out-of-bounds native write in the Python paths reviewed.
This review did not inspect native dependency internals or establish that
all thread interleavings are safe.

## Additional work beyond the prompt

None.
