from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path
from typing import TypedDict

import pytest
from ufor import light_animation
from ufor.interface import LightBinding, Output
from ufor.library import Entry, Library
from ufor.lights import LightType, rings
from ufor.time import Rate, Timebase

from lyte import rendering, show
from lyte.preview import document


def test_preview_round_trips_multiple_compression_blocks(tmp_path: Path) -> None:
    spec = show.LightProgramSpec(selector='aurora')
    library = Path('examples/library.toml')
    path = tmp_path / 'aurora.html'
    document.render_animation_html(
        show.prepare_animation(spec, library), path, duration=5
    )
    reference = show.prepare_animation(spec, library)
    data = preview_data(path.read_text())
    assert len(data['frames']) == 100
    for frame in data['frames']:
        assert base64.b64decode(frame) == reference.byte_frame().tobytes()
    assert path.stat().st_size < sum(len(f) for f in data['frames'])


def test_preview_preserves_existing_destination(tmp_path: Path) -> None:
    path = tmp_path / 'input.toml'
    path.write_text('original')
    prepared = show.prepare_animation(
        show.LightProgramSpec(selector='aurora'), Path('examples/library.toml')
    )
    with pytest.raises(FileExistsError):
        document.render_animation_html(prepared, path, duration=0.1)
    assert path.read_text() == 'original'


class PreviewData(TypedDict):
    name: str
    coords: list[list[float]]
    frames: list[str]
    audio: bool
    plane: str
    zoom: float
    ledSize: float
    background: str


def preview_data(value: str) -> PreviewData:
    start = value.index('const data = ') + len('const data = ')
    end = value.index(';\nconst canvas', start)
    data = json.loads(value[start:end])
    pixels = gzip.decompress(base64.b64decode(data.pop('gzip'), validate=True))
    stride = 3 * len(data['coords'])
    assert len(pixels) % stride == 0
    data['frames'] = [
        base64.b64encode(pixels[i : i + stride]).decode('ascii')
        for i in range(0, len(pixels), stride)
    ]
    return data


def test_animation_document_uses_authored_ring_coordinates(tmp_path: Path) -> None:
    layout = rings([4, 8], [1.0, 2.0])
    value = light_animation.AnimationScore(
        name='rings',
        title='Rings',
        timebases=[Timebase(name='frames', rate=Rate(numerator=2))],
        outputs=[
            Output(
                name='light',
                stream=LightType(
                    timebase='frames',
                    components=['red', 'green', 'blue'],
                    layout=layout,
                ),
                binding=LightBinding(),
            )
        ],
        body=light_animation.Animation(
            operation=light_animation.Fill(values=[1 / 255, 2 / 255, 3 / 255])
        ),
    )
    library = Library(
        [Entry(library='test', address='/rings.toml', name='rings', score=value)]
    )
    prepared = rendering.PreparedAnimation(
        library, library.composition('rings'), 'light'
    )

    path = tmp_path / 'rings.html'
    document.render_animation_html(
        prepared, path, duration=1, led_size=2.5, name='Concentric rings'
    )
    data = preview_data(path.read_text())

    assert data['name'] == 'Concentric rings'
    assert data['coords'] == [light.position for light in layout.lights]
    assert data['ledSize'] == 2.5
    frames = data['frames']
    assert isinstance(frames, list)
    assert len(frames) == 2
    assert base64.b64decode(frames[0]) == bytes([1, 2, 3] * 12)


def test_preview_retains_native_dimensions_for_selectable_projection(
    tmp_path: Path,
) -> None:
    prepared = show.prepare_animation(
        show.LightProgramSpec(selector='examples:/ripple.toml'),
        Path('examples/library.toml'),
    )

    path = tmp_path / 'ripple.html'
    document.render_animation_html(prepared, path, duration=0.05)
    data = preview_data(path.read_text())

    assert data['coords'][0] == [0.0]
    assert data['coords'][-1] == [124.0]


def test_preview_size_limit_rejects_work_before_rendering() -> None:
    prepared = show.prepare_animation(
        show.LightProgramSpec(selector='examples:/ripple.toml'),
        Path('examples/library.toml'),
    )
    with pytest.raises(ValueError, match='preview exceeds'):
        document.preview_frames(prepared, 100000)
    assert prepared.tick == 0


@pytest.mark.parametrize(
    ('frames', 'frame_bytes'), [(10001, 1), (1, 32 * 1024 * 1024 + 1)]
)
def test_preview_workload_limits(frames: int, frame_bytes: int) -> None:
    with pytest.raises(ValueError, match='preview exceeds'):
        document.preview_frame_count(1, frames, frame_bytes)
