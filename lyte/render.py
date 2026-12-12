"""Render uFor light animations as MP4 files."""

from __future__ import annotations

import math
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO, Annotated, Literal

import numpy as np
import tyro
from numpy.typing import NDArray
from pydantic import BaseModel, Field, model_validator
from ufor import library_files
from ufor.library import Library
from ufor.light_animation import AnimationScore

from . import animation, show
from .cli_units import Seconds
from .spatial import SpatialView, projected_points

MAX_MOVIE_FRAMES = 250000

_COLORS = {
    'black': (0, 0, 0),
    'blue': (0, 0, 255),
    'cyan': (0, 255, 255),
    'gray': (128, 128, 128),
    'green': (0, 128, 0),
    'magenta': (255, 0, 255),
    'red': (255, 0, 0),
    'white': (255, 255, 255),
    'yellow': (255, 255, 0),
}


class RenderConfig(BaseModel, frozen=True):
    selectors: Annotated[list[str], tyro.conf.Positional] = Field(default_factory=list)
    output: Path = Path('rendered')
    library_config: Path | None = None
    audio: Path | None = None
    light_output: str = 'light'
    duration: Seconds = Field(default=10.0, gt=0)
    diameter: float = Field(default=20.0, gt=0)
    padding: float = Field(default=5.0, ge=0)
    shape: Literal['circle', 'rect'] = 'circle'
    layout: list[int] | None = None
    background_color: str = 'white'
    projection: Literal['grid', 'xy', 'xz', 'yz'] = 'grid'
    width: int = Field(default=960, ge=64)
    height: int = Field(default=540, ge=64)
    led_size: float = Field(default=1, gt=0, allow_inf_nan=False)
    zoom: float = Field(default=1, gt=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def validate_layout(self) -> RenderConfig:
        if self.layout is not None and (
            len(self.layout) != 2 or any(value <= 0 for value in self.layout)
        ):
            raise ValueError('layout must contain positive column and row counts')
        parse_color(self.background_color)
        if self.projection != 'grid' and self.layout is not None:
            raise ValueError('layout columns and rows only apply to grid projection')
        return self


class RenderError(ValueError):
    pass


class FrameRenderer:
    def __init__(
        self,
        led_count: int,
        diameter: float,
        padding: float,
        shape: Literal['circle', 'rect'],
        layout: list[int] | None,
        background_color: str,
        *,
        positions: list[list[float]] | None = None,
        view: SpatialView | None = None,
        width: int = 960,
        height: int = 540,
    ) -> None:
        if led_count <= 0:
            raise ValueError('led_count must be greater than zero')
        if layout is None:
            columns = math.ceil(math.sqrt(led_count))
            rows = math.ceil(led_count / columns)
        else:
            columns, rows = layout
            if columns * rows < led_count:
                raise ValueError('layout does not have enough cells for the animation')
        self.device = animation.Device(led_count=led_count)
        self.columns = columns
        self.rows = rows
        self.diameter = max(1, round(diameter))
        self.padding = max(0, round(padding))
        self.background = np.array(parse_color(background_color), dtype=np.uint8)
        self.cell_size = self.diameter + self.padding
        self.width = _even(columns * self.cell_size + self.padding)
        self.height = _even(rows * self.cell_size + self.padding)
        self.origins: list[tuple[int, int]] | None = None
        if positions is not None:
            view = view or SpatialView()
            self.width, self.height = _even(width), _even(height)
            self.diameter = max(
                1, round(2 * max(3, min(self.width, self.height) / 140) * view.led_size)
            )
            self.origins = [
                (round(p[0] - self.diameter / 2), round(p[1] - self.diameter / 2))
                for p in projected_points(positions, self.width, self.height, view)
            ]
        if self.width * self.height * 3 > 64 * 1024 * 1024:
            raise RenderError('movie frame exceeds 64 MiB; reduce the image size')
        if self.diameter > 1024:
            raise RenderError('light diameter exceeds 1024 pixels')
        self.circle_mask = None
        if shape == 'circle':
            radius = self.diameter / 2
            squared = (np.arange(self.diameter) + 0.5 - radius) ** 2
            self.circle_mask = squared[:, None] + squared <= radius**2

    def render(self, values: NDArray[np.uint8]) -> NDArray[np.uint8]:
        animation.validate_byte_rgb_frame(self.device, values)
        frame = np.empty((self.height, self.width, 3), dtype=np.uint8)
        if self.background[0] == self.background[1] == self.background[2]:
            frame.fill(self.background[0])
        else:
            frame[:] = self.background
        if self.origins is None:
            size = self.cell_size
            # Split into cell views without the trailing padding or even rounding.
            cells = frame[: self.rows * size, : self.columns * size].reshape(
                self.rows, size, self.columns, size, 3
            )
            lights = cells[:, self.padding :, :, self.padding :, :]
            rows, tail = divmod(len(values), self.columns)
            mask = (
                True if self.circle_mask is None else self.circle_mask[:, None, :, None]
            )
            colors = values[: rows * self.columns].reshape(rows, 1, self.columns, 1, 3)
            np.copyto(lights[:rows], colors, where=mask)
            if tail:
                np.copyto(lights[rows, :, :tail], values[-tail:, None, :], where=mask)
            return frame
        for color, (left, top) in zip(values, self.origins, strict=True):
            x0, y0 = max(0, left), max(0, top)
            x1, y1 = (
                min(self.width, left + self.diameter),
                min(self.height, top + self.diameter),
            )
            if x1 <= x0 or y1 <= y0:
                continue
            region = frame[y0:y1, x0:x1]
            if self.circle_mask is not None:
                region[self.circle_mask[y0 - top : y1 - top, x0 - left : x1 - left]] = (
                    color
                )
            else:
                region[:] = color
        return frame


def run_render(config: RenderConfig) -> int:
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        raise RenderError('lyte render requires ffmpeg on PATH')
    library = library_files.read_library(config.library_config)
    show.log_diagnostics(library)
    selectors = config.selectors or list_animation_selectors(library)
    if not selectors:
        raise RenderError('library contains no animation scores')
    destinations: dict[str, str] = {}
    for selector in selectors:
        destination = config.output / f'{safe_name(selector)}.mp4'
        key = destination.name.casefold()
        if key in destinations:
            raise RenderError(
                f'{selector!r} and {destinations[key]!r} '
                f'share destination {destination}'
            )
        if destination.exists():
            raise RenderError(f'output already exists: {destination}')
        destinations[key] = selector
    config.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.lyte-batch-', dir=config.output) as directory:
        staged = config.model_copy(update={'output': Path(directory)})
        movies = [render_animation(s, staged, ffmpeg, library) for s in selectors]
        for movie in movies:
            destination = config.output / movie.name
            try:
                destination.hardlink_to(movie)
            except FileExistsError as error:
                raise RenderError(f'output already exists: {destination}') from error
    return 0


def list_animation_selectors(library: Library) -> list[str]:
    return [
        entry.name or entry.key
        for entry in library.find()
        if isinstance(entry.resolved, AnimationScore)
    ]


def render_animation(
    selector: str, config: RenderConfig, ffmpeg: str, library: Library
) -> Path:
    try:
        prepared = show.prepare_library_animation(
            library,
            show.LightProgramSpec(selector=selector, output=config.light_output),
        )
    except (OSError, ValueError) as error:
        raise RenderError(f'{selector}: {error}') from error
    if prepared.output.components != ['red', 'green', 'blue']:
        raise RenderError(f'{selector}: render requires red, green, blue components')
    if config.audio is not None and prepared.requires_audio:
        prepared.set_audio(config.audio, MAX_MOVIE_FRAMES)
    if prepared.requires_audio and prepared.audio is None:
        raise RenderError('this score requires --audio with a PCM WAV file')
    renderer = FrameRenderer(
        len(prepared.output.layout.lights),
        config.diameter,
        config.padding,
        config.shape,
        config.layout,
        config.background_color,
        positions=(
            [p.position for p in prepared.output.layout.lights]
            if config.projection != 'grid'
            else None
        ),
        view=SpatialView(
            plane=config.projection if config.projection != 'grid' else 'xy',
            zoom=config.zoom,
            led_size=config.led_size,
        ),
        width=config.width,
        height=config.height,
    )
    output = config.output / f'{safe_name(selector)}.mp4'
    if prepared.audio is not None:
        frame_count = len(prepared.audio.frames)
    else:
        requested_frames = prepared.fps * config.duration
        if not math.isfinite(requested_frames):
            raise RenderError('movie duration produces a non-finite frame count')
        frame_count = max(1, round(requested_frames))
    if frame_count > MAX_MOVIE_FRAMES:
        raise RenderError('movie exceeds 250000 frames; render a shorter segment')
    with TemporaryDirectory(prefix='.lyte-render-', dir=config.output) as directory:
        temporary = Path(directory) / 'movie.mp4'
        command = [
            ffmpeg,
            '-n',
            '-f',
            'rawvideo',
            '-pixel_format',
            'rgb24',
            '-video_size',
            f'{renderer.width}x{renderer.height}',
            '-framerate',
            str(prepared.rate),
            '-i',
            '-',
            '-an',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-movflags',
            '+faststart',
            *(['-t', str(float(prepared.audio.duration))] if prepared.audio else []),
            str(temporary),
        ]
        process = subprocess.Popen(command, stdin=subprocess.PIPE)
        input_complete = False
        writer = ThreadPoolExecutor(max_workers=1)
        try:
            if process.stdin is None:
                raise RenderError('ffmpeg did not provide a frame input')
            for _ in range(frame_count):
                frame = memoryview(renderer.render(prepared.byte_frame())).cast('B')
                try:
                    writer.submit(write_encoder_frame, process.stdin, frame).result(
                        timeout=30
                    )
                    del frame
                except TimeoutError as error:
                    raise RenderError('ffmpeg stopped reading frames') from error
            process.stdin.close()
            input_complete = True
        except BrokenPipeError as error:
            raise RenderError(f'{selector}: ffmpeg stopped accepting frames') from error
        finally:
            if not input_complete and process.poll() is None:
                process.kill()
            writer.shutdown()
            try:
                if process.stdin is not None and not process.stdin.closed:
                    try:
                        process.stdin.close()
                    except BrokenPipeError:
                        pass
            finally:
                try:
                    return_code = process.wait(timeout=30)
                except subprocess.TimeoutExpired as error:
                    process.kill()
                    process.wait()
                    raise RenderError(f'{selector}: ffmpeg did not finish') from error
        if return_code != 0:
            raise RenderError(f'{selector}: ffmpeg failed')
        try:
            output.hardlink_to(temporary)
        except FileExistsError as error:
            raise RenderError(f'output already exists: {output}') from error
    return output


def write_encoder_frame(stream: IO[bytes], frame: memoryview) -> None:
    stream.write(frame)
    stream.flush()


def parse_color(value: str) -> tuple[int, int, int]:
    if (name := value.casefold()) in _COLORS:
        return _COLORS[name]
    if value.startswith('#') and len(value) in {4, 7}:
        digits = value[1:]
        if len(digits) == 3:
            digits = ''.join(digit * 2 for digit in digits)
        try:
            return (
                int(digits[0:2], 16),
                int(digits[2:4], 16),
                int(digits[4:6], 16),
            )
        except ValueError as error:
            raise ValueError(f'invalid background color {value!r}') from error
    raise ValueError(f'invalid background color {value!r}')


def safe_name(selector: str) -> str:
    return (
        ''.join(
            character if character.isalnum() else '-' for character in selector
        ).strip('-')
        or 'animation'
    )


def _even(value: int) -> int:
    return value if value % 2 == 0 else value + 1
