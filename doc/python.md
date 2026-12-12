# Render frames in Python

[Set up lyte](start.md) and run Python from the checkout root.
Prepare a score once, then request one frame at a time.

```python
from pathlib import Path
from lyte.show import LightProgramSpec, prepare_animation

score = LightProgramSpec(selector="aurora")
player = prepare_animation(score, Path("examples/library.toml"))
frame = player.byte_frame()
print(frame.shape, player.fps)
```

Aurora gives you 250 rows of red, green and blue values from 0 to 255.
Each call advances by one frame. For real-time playback, request frames
at the score's rate. To start over, prepare the score again.

Use `render()` instead of `byte_frame()` when you need floating-point values.
For example, to inspect the first light of the next frame, run

```python
print(player.render()[0])
```
