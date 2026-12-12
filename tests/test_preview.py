from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from ufor import light_animation
from ufor.interface import LightBinding, Output
from ufor.library import Entry, Library
from ufor.lights import LightType, rings
from ufor.time import Rate, Timebase

from lyte import rendering, show
from lyte.preview import document


def test_preview_preserves_existing_destination(tmp_path: Path) -> None:
    path = tmp_path / 'input.toml'
    path.write_text('original')
    prepared = show.prepare_animation(
        show.LightProgramSpec(selector='aurora'), Path('examples/library.toml')
    )
    with pytest.raises(FileExistsError):
        document.render_animation_html(prepared, path, duration=0.1)
    assert path.read_text() == 'original'


def preview_data(value: str) -> dict[str, object]:
    start = value.index('const data = ') + len('const data = ')
    end = value.index(';\nconst canvas', start)
    return json.loads(value[start:end])


def test_animation_document_uses_authored_ring_coordinates() -> None:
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

    data = preview_data(
        document.animation_document(
            prepared, duration=1, led_size=2.5, name='Concentric rings'
        )
    )

    assert data['name'] == 'Concentric rings'
    assert data['coords'] == [light.position for light in layout.lights]
    assert data['ledSize'] == 2.5
    frames = data['frames']
    assert isinstance(frames, list)
    assert len(frames) == 2
    assert base64.b64decode(frames[0]) == bytes([1, 2, 3] * 12)


def test_preview_retains_native_dimensions_for_selectable_projection() -> None:
    prepared = show.prepare_animation(
        show.LightProgramSpec(selector='examples:/ripple.toml'),
        Path('examples/library.toml'),
    )

    data = preview_data(document.animation_document(prepared, duration=0.05))

    assert data['coords'][0] == [0.0]
    assert data['coords'][-1] == [124.0]


def test_preview_size_limit_rejects_work_before_rendering() -> None:
    prepared = show.prepare_animation(
        show.LightProgramSpec(selector='examples:/ripple.toml'),
        Path('examples/library.toml'),
    )
    with pytest.raises(ValueError, match='preview exceeds'):
        document.encoded_frames(prepared, 100000)
    assert prepared.tick == 0


@pytest.mark.parametrize(
    ('frames', 'frame_bytes'), [(10001, 1), (1, 32 * 1024 * 1024 + 1)]
)
def test_preview_workload_limits(frames: int, frame_bytes: int) -> None:
    with pytest.raises(ValueError, match='preview exceeds'):
        document.preview_frame_count(1, frames, frame_bytes)
