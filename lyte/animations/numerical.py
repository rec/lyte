from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from ..animation import float_color_from_rgb

MAX_EFFECT_WORK = 4096


def tick_work(credit: float, active: int = 0) -> tuple[int, float]:
    if not 0 <= credit < MAX_EFFECT_WORK + 1:
        raise ValueError(
            f'effect exceeds {MAX_EFFECT_WORK} events or generations per tick'
        )
    count = int(credit)
    if active + count > MAX_EFFECT_WORK:
        raise ValueError(f'effect exceeds {MAX_EFFECT_WORK} active events')
    return count, credit - count


def palette_array(palette: Sequence[Sequence[int]]) -> NDArray[np.float32]:
    return np.array([float_color_from_rgb(c) for c in palette], dtype=np.float32)


def map_palette(
    values: NDArray[np.float32],
    palette: Sequence[Sequence[int]],
    cyclic: bool = False,
) -> NDArray[np.float32]:
    colors = palette_array(palette)
    if len(colors) == 1:
        return np.ascontiguousarray(np.clip(values, 0, 1)[:, None] * colors[0])
    if cyclic:
        scaled = np.mod(values, len(colors))
        lower = np.floor(scaled).astype(np.intp)
        upper = (lower + 1) % len(colors)
        fraction = scaled - lower
    else:
        scaled = np.clip(values, 0, 1) * (len(colors) - 1)
        lower = np.floor(scaled).astype(np.intp)
        upper = np.minimum(lower + 1, len(colors) - 1)
        fraction = scaled - lower
    frame = colors[lower] * (1 - fraction[:, None])
    frame += colors[upper] * fraction[:, None]
    return np.ascontiguousarray(np.clip(frame, 0, 1).astype(np.float32))


def laplacian(
    values: NDArray[np.float32], boundary_mode: Literal['bounded', 'ring']
) -> NDArray[np.float32]:
    left = np.roll(values, 1)
    right = np.roll(values, -1)
    if boundary_mode == 'bounded':
        left[0] = values[0]
        right[-1] = values[-1]
    return left + right - 2 * values


def packet_direction(
    direction: Literal['forward', 'reverse', 'both'], generator: random.Random
) -> int:
    if direction == 'forward':
        return 1
    if direction == 'reverse':
        return -1
    return generator.choice((-1, 1))
