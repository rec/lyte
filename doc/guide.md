# Configure an installation

An installation file names your outputs and the looks you can select.
For one Twinkly, save this as `examples/my-show.toml` so it sits beside
`examples/library.toml`.

```toml
library_config = "library.toml"
initial_animation = "wash"

[twinkly]
front = {}

[animations.wash]
selector = "aurora"
outputs = { light = "front" }
```

[Rehearse](rehearsal.md) before connecting devices.

```sh
lyte rehearse examples/my-show.toml --string-counts front 250
```

## Match the strings

An empty Twinkly selector matches any remaining controller. If several
matches are possible, use a name from `lyte diagnostic`, for example
`front = { device_name = "Garden" }`. Leave IP addresses and LED counts
out of Twinkly selectors.

For WLED, use a hostname or IPv4 address and the actual pixel count.

```toml
[wled.back]
host = "wled.local"
led_count = 60
```

Bind every string in every look. After adding `back`, change the output
above to `outputs = { light = "front + back" }` for one continuous strip,
or use `"front * back"` to show the same animation on both.

## Trigger a look from MIDI

Add `activation = "note"` under `[animations.wash]` and append this
table to the file. Hold a note on channel 1 to play the look.

```toml
[midi]
channel = 1
```

## Schedule a sunset show

Start with `examples/installation-sunset.toml`.
Set your latitude, longitude and time zone. Scheduling requires a pixel-only
installation. Rehearsal ignores the schedule.

## Add DMX fixtures

Use `examples/installation-laser.toml` as a patch example. Set the Art-Net
host, fixture profile, universe and first channel to match your equipment.
Universe 1 maps to Art-Net universe 0 by default. Give lyte exclusive use
of each universe it sends. Unpatched channels are zero.

Set defaults and blackout values for each fixture. Include every fixture
in every look. An empty table uses its defaults.

```toml
[animations.wash.fixtures]
laser = {}
```

Keep the pixel selector and outputs for mixed looks. Omit both for DMX-only
looks. Check the patch in rehearsal before [running live](live.md).
