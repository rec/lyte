from __future__ import annotations

import base64
import json
import zlib
from collections.abc import Iterable, Iterator
from math import isfinite
from pathlib import Path

from .. import rendering
from ..exports import publish_text
from ..spatial import SpatialView
from .template import HTML_TEMPLATE


def render_animation_html(
    prepared: rendering.PreparedAnimation,
    path: Path,
    duration: float = 10.0,
    led_size: float = 1.0,
    name: str | None = None,
    plane: str = 'xy',
    zoom: float = 1,
    background: str = '#050506',
) -> None:
    if duration <= 0:
        raise ValueError('duration must be greater than zero')
    if led_size <= 0:
        raise ValueError('led_size must be greater than zero')
    view = SpatialView.model_validate(
        {'plane': plane, 'zoom': zoom, 'led_size': led_size, 'background': background}
    )
    payload, frames = preview_frames(prepared, duration)
    publish_text(
        path,
        preview_document(payload, frames, name or prepared.output.layout.name, view),
    )


def preview_document(
    payload: dict[str, object],
    frames: Iterable[memoryview],
    name: str,
    view: SpatialView,
) -> Iterator[str]:
    payload = payload | {
        'name': name,
        'ledSize': view.led_size,
        'plane': view.plane,
        'zoom': view.zoom,
        'background': view.background,
    }
    before, _, after = HTML_TEMPLATE.partition('__LYTE_PREVIEW_DATA__')
    yield before + safe_json(payload)[:-1] + ',"gzip":"'
    # A gzip stream with a 16 KiB history window keeps small exports inexpensive.
    compressor = zlib.compressobj(level=1, wbits=16 + 14, memLevel=6)
    # Only the last base64 block may contain padding.
    remainder = b''
    for frame in frames:
        if block := compressor.compress(frame):
            block = remainder + block
            end = len(block) - len(block) % 3
            yield base64.b64encode(block[:end]).decode('ascii')
            remainder = block[end:]
    yield base64.b64encode(remainder + compressor.flush()).decode('ascii')
    yield '"}' + after


def preview_frames(
    prepared: rendering.PreparedAnimation, duration: float
) -> tuple[dict[str, object], Iterator[memoryview]]:
    if prepared.output.components != ['red', 'green', 'blue']:
        raise ValueError('HTML preview requires red, green, blue components')
    frame_bytes = len(prepared.output.layout.lights) * len(prepared.output.components)
    frame_count = (
        len(prepared.audio.frames)
        if prepared.audio is not None
        else preview_frame_count(prepared.fps, duration, frame_bytes)
    )
    if frame_count > 10000 or frame_count * frame_bytes > 32 * 1024 * 1024:
        raise ValueError('preview exceeds 10000 frames or 32 MiB of frame data')
    payload: dict[str, object] = {
        'coords': [p.position for p in prepared.output.layout.lights],
        'fps': prepared.fps,
        'audio': prepared.audio is not None,
    }
    return payload, (
        memoryview(prepared.byte_frame()).cast('B') for _ in range(frame_count)
    )


def attach_preview_audio(prepared: rendering.PreparedAnimation, path: Path) -> None:
    frame_bytes = len(prepared.output.layout.lights) * len(prepared.output.components)
    prepared.set_audio(path, min(10000, 32 * 1024 * 1024 // frame_bytes))


def preview_frame_count(fps: float, duration: float, frame_bytes: int) -> int:
    samples = fps * duration
    if not isfinite(samples) or samples <= 0:
        raise ValueError('preview duration and frame rate must be positive and finite')
    count = max(1, round(samples))
    if count > 10000 or count * frame_bytes > 32 * 1024 * 1024:
        raise ValueError(
            'preview exceeds 10000 frames or 32 MiB of frame data; '
            'reduce duration or layout size'
        )
    return count


def safe_json(value: object) -> str:
    return json.dumps(value, separators=(',', ':')).replace('</', '<\\/')
