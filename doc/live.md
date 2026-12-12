# Run a live installation

[Rehearse](rehearsal.md) first. Check that the output names, addresses
and blackout values match the equipment. The commands below control real lights.

## Run in the foreground

For the [single-string example](guide.md), try a ten-second run.

```sh
lyte installation run examples/my-show.toml --duration 10
```

Omit `--duration` to keep playing. Add `--record-input show.jsonl` to record
controls for [offline replay](rehearsal.md). Use a new filename.

## Control the show

While the installation is running, open a second terminal in the same
[environment](start.md).

```sh
lyte panel
```

Choose a look and a fade duration. Zero cuts immediately. Master level,
fades and tests affect pixels only. DMX changes immediately on selection.

**Blackout** affects pixels and fixtures. Select a look to resume.
**Stop installation** ends playback and requests blackout. Check the
lights directly, especially if a connection failed. WLED and Art-Net
send counts cannot confirm delivery.

If the panel disconnects, wait for fresh status before repeating a command.
If scheduled pixels stay dark, check the schedule level. It also affects
pixel tests.

See [pixel control requests and replies](service.md) for the level scales
and the response to a test during blackout.

## Start as a service

Stop the foreground run first. On a host with service support, install
the configuration once.

```sh
lyte installation install examples/my-show.toml
lyte installation start
lyte installation status
```

Use `lyte installation stop` to stop the service. After changing the file,
use `lyte installation restart`.
