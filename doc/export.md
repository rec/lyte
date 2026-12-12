# Export a score

Run these commands from the [checkout root](start.md). Use a new output
filename for each preview. For movies, choose a directory without
conflicting MP4 files.

## HTML

```sh
lyte preview grid --library-config examples/library.toml --output grid.html
```

Open the file locally or share it on its own. If a 3D layout looks flat,
try `--plane xz` or `--plane yz`. If the preview exceeds 10,000 frames or
32 MiB of frame data, shorten it with `--duration 5` or reduce the light count.

## MP4

Install ffmpeg and make sure it is on your PATH.

```sh
lyte render aurora --library-config examples/library.toml
```

Open `rendered/aurora.mp4`. Movies use a grid by default. Add
`--projection xy` to use the score's coordinates. Omit the score name to
render the full library. Leave enough disk space for the whole batch.

## Drive the lights with a WAV file

Put an integer PCM file named `song.wav` in the checkout root.

```sh
lyte render spectrum --library-config examples/audio/library.toml --audio song.wav
```

The WAV controls the lights and sets the duration. The movie is silent.
For a mixed batch, only audio-driven scores use the WAV. Other scores
use the requested duration. Live playback does not support audio-driven scores.
