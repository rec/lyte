"""Offline measurements for python -m tests.resource_usage from the project root."""

import tracemalloc
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import process_time

import numpy as np
from ufor import library_files

from lyte import render, show
from lyte.control_recording import ControlRecorder
from lyte.preview.document import render_animation_html


def measure() -> None:
    library = library_files.read_library(Path('examples/library.toml'))
    for selector in ('grid', 'aurora', 'composition'):
        spec = show.LightProgramSpec(selector=selector)
        timings = []
        for _ in range(5):
            prepared = show.prepare_library_animation(library, spec)
            digest = sha256()
            start = process_time()
            for _ in range(200):
                digest.update(prepared.byte_frame())
            timings.append(process_time() - start)
        print(
            selector,
            '200 frames CPU ms',
            round(1000 * median(timings), 2),
            digest.hexdigest()[:16],
        )

    values = np.arange(750, dtype=np.uint8).reshape(250, 3)
    for shape in ('circle', 'rect'):
        renderer = render.FrameRenderer(250, 20, 5, shape, None, 'white')
        timings = []
        for _ in range(5):
            start = process_time()
            for _ in range(100):
                renderer.render(values)
            timings.append(process_time() - start)
        print(
            shape,
            '100 images CPU ms',
            round(1000 * median(timings), 2),
            sha256(renderer.render(values)).hexdigest()[:16],
        )

    with TemporaryDirectory() as directory:
        recorder = ControlRecorder(Path(directory) / 'deliveries.jsonl')
        try:
            for tick in range(1200):
                recorder.save(
                    recorder.capture(tick / 20, {'left': 125, 'right': 125}, 1)
                )
        finally:
            recorder.close()
        print(
            '1200 deliveries including end marker, bytes', recorder.path.stat().st_size
        )

    for selector in ('grid', 'aurora'):
        prepared = show.prepare_library_animation(
            library, show.LightProgramSpec(selector=selector)
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'preview.html'
            tracemalloc.start()
            try:
                render_animation_html(prepared, path, duration=60)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            print(
                selector,
                '60s preview peak traced bytes',
                peak,
                'HTML bytes',
                path.stat().st_size,
            )


if __name__ == '__main__':
    measure()
