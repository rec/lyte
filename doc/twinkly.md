# Play a score on one Twinkly

Connect the computer and controller to the same network. Check the device
without changing its current mode.

```sh
lyte diagnostic
```

With several controllers, add `--host` and the target IP address to both
commands. With one controller, let lyte discover it.

## Play for ten seconds

Run this from the [checkout root](start.md). It interrupts the current
display and requests blackout when playback ends.

```sh
lyte animate aurora --library-config examples/library.toml --duration 10
```

Omit `--duration` to play until Ctrl+C. If the controller disconnects,
check its power and network connection. Verify blackout at the device
after stopping.

Use `lyte diagnostic --realtime` only when you intend to interrupt playback.
It flashes red, green and blue and leaves the controller in realtime mode.

To coordinate multiple strings, [configure an installation](guide.md).
