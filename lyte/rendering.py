"""Prepare and render uFor light compositions with lyte's NumPy effects."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from time import perf_counter
from typing import cast

import numpy as np
from numpy.typing import NDArray
from ufor import effects, light_animation
from ufor.base import Model
from ufor.composition import Composition
from ufor.interface import OutputSelection
from ufor.library import Library
from ufor.lights import LightType, Wiring

from . import animation
from .animate.build import RendererCapabilityError, build_effect
from .audio_input import AudioAnalysis
from .metrics import RenderCost
from .reactive_effects import AudioState


class PythonAnimationScore(light_animation.AnimationScore):
    """Explicit runtime contract for a Python-defined uFor animation score."""

    def initial_lyte_state(self, output: LightType) -> animation.State:
        return animation.State()

    def render_lyte_frame(
        self,
        output: LightType,
        state: animation.State,
        tick: int,
        parameters: dict[str, float],
    ) -> NDArray[np.float32]:
        raise NotImplementedError


class PreparedAnimation:
    def __init__(
        self,
        library: Library,
        composition: Composition,
        output_name: str,
        wiring: Wiring | None = None,
    ) -> None:
        self.library = library
        self.composition = composition
        self.output_name = output_name
        output = composition.output('root', output_name)
        if not isinstance(output.stream, LightType):
            raise RendererCapabilityError(
                f'output {output_name!r} is not a light output'
            )
        self.output = output.stream
        self.wiring_indexes = (
            None
            if wiring is None
            else np.asarray(wiring.indexes(self.output.layout), dtype=np.intp)
        )
        self.states: dict[str, animation.State] = {}
        self.renderers: dict[str, animation.Animation | PythonAnimationScore] = {}
        self._static_operations: dict[str, Model] = {}
        self._devices: dict[str, animation.Device] = {}
        self._descriptions: dict[str, effects.Effect] = {}
        self._last_ticks: dict[str, int] = {}
        self._cache: dict[tuple[str, int], NDArray[np.float32]] = {}
        self.audio: AudioAnalysis | None = None
        self.tick = 0
        self._prepare_parts()
        self.timing = RenderCost(
            fps=self.fps, light_count=len(self.output.layout.lights)
        )

    @property
    def rate(self) -> Fraction:
        output = self.composition.output('root', self.output_name)
        return self.composition.rate('root', output.stream.timebase)

    @property
    def fps(self) -> float:
        return float(self.rate)

    @property
    def requires_audio(self) -> bool:
        return any(isinstance(s, AudioState) for s in self.states.values())

    def set_audio(
        self,
        path: Path,
        max_frames: int | None = None,
        *,
        first_frame_only: bool = False,
    ) -> None:
        if self.tick:
            raise ValueError('attach audio before rendering begins')
        if not self.requires_audio:
            raise ValueError('this score does not require audio controls')
        self.audio = AudioAnalysis(
            path, self.rate, max_frames, first_frame_only=first_frame_only
        )

    def render(self) -> NDArray[np.float32]:
        if self.requires_audio:
            if self.audio is None:
                raise ValueError('this score requires --audio with a PCM WAV file')
            if self.tick >= len(self.audio.frames):
                raise ValueError('audio has reached EOF')
            for state in self.states.values():
                if isinstance(state, AudioState):
                    state.features = self.audio.frames[self.tick]
        started = perf_counter()
        try:
            frame = self._render_part('root', self.output_name, self.tick)
        except (OSError, RuntimeError, ValueError):
            self._cache.clear()
            self._last_ticks.clear()
            self.tick = 0
            self._prepare_parts()
            raise
        self.tick += 1
        self._cache.clear()
        self.timing.record(perf_counter() - started)
        return frame

    def byte_frame(self, wired: bool = False) -> NDArray[np.uint8]:
        frame = self.render()
        if wired and self.wiring_indexes is not None:
            frame = np.ascontiguousarray(frame[self.wiring_indexes])
        return animation.byte_light_frame_from_float(frame)

    def set_parameters(self, values: dict[str, float]) -> None:
        current = self.composition.parts['root'].parameters
        if all(current.get(k) == v for k, v in values.items()):
            return
        updated = Composition(
            self.composition.root,
            self.composition.scores,
            current | values,
        )
        if updated.parts.keys() != self.composition.parts.keys() or any(
            updated.parts[p].score != self.composition.parts[p].score
            for p in updated.parts
        ):
            raise RendererCapabilityError(
                'parameter update changed the prepared score structure'
            )
        output = updated.output('root', self.output_name)
        if output.stream != self.output:
            raise RendererCapabilityError(
                'parameter update changed the prepared light output'
            )
        static_operations = self._static_operations.copy()
        for path, part in updated.parts.items():
            score = updated.scores[part.score].score
            previous_part = self.composition.parts[path]
            previous_score = self.composition.scores[previous_part.score].score
            if not isinstance(score, light_animation.AnimationScore) or not isinstance(
                previous_score, light_animation.AnimationScore
            ):
                continue
            if isinstance(self.renderers.get(path), PythonAnimationScore):
                continue
            current_operation = self._static_operations.get(path)
            if current_operation is None:
                current_operation = light_animation.operation_at(
                    previous_score.body,
                    Fraction(0),
                    self._local_parameters(previous_score, previous_part.parameters),
                )
            next_operation = light_animation.operation_at(
                score.body,
                Fraction(0),
                self._local_parameters(score, part.parameters),
            )
            if (
                isinstance(current_operation, effects.Effect)
                and current_operation != next_operation
            ):
                raise RendererCapabilityError(
                    f'{path}: live built-in effect parameters are construction-only'
                )
            if path in static_operations:
                static_operations[path] = next_operation
        self.composition = updated
        self._static_operations = static_operations

    def _prepare_parts(self) -> None:
        for path, part in self.composition.parts.items():
            score = self.composition.scores[part.score].score
            if not isinstance(score, light_animation.AnimationScore):
                raise RendererCapabilityError(f'{path}: score is not an animation')
            custom = self._python_score(part.score, score)
            operation = light_animation.operation_at(
                score.body, Fraction(0), self._local_parameters(score, part.parameters)
            )
            if not score.body.controls and custom is None:
                self._static_operations[path] = operation
            if custom is not None:
                renderer: animation.Animation | PythonAnimationScore = custom
            elif isinstance(operation, effects.Effect):
                renderer = build_effect(cast(effects.EffectValue, operation))
                self._descriptions[path] = operation
            else:
                continue
            output = score.outputs[0].stream
            assert isinstance(output, LightType)
            if isinstance(renderer, PythonAnimationScore):
                state = renderer.initial_lyte_state(output)
            else:
                device = animation.Device(led_count=len(output.layout.lights))
                self._devices[path] = device
                state = renderer.initial_state(device)
            state.fps = float(self.composition.rate(path, output.timebase))
            self.renderers[path] = renderer
            self.states[path] = state

    def _python_score(
        self, identity: str, score: light_animation.AnimationScore
    ) -> PythonAnimationScore | None:
        entry = self.library.entries[identity]
        origin = self.library.entries[entry.content_origin or identity]
        score_type = origin.python_class
        if score_type is None:
            return None
        if not issubclass(score_type, PythonAnimationScore):
            raise RendererCapabilityError(
                f'{identity}: Python animation must subclass PythonAnimationScore'
            )
        if score_type.render_lyte_frame is PythonAnimationScore.render_lyte_frame:
            raise RendererCapabilityError(
                f'{identity}: Python animation does not implement render_lyte_frame'
            )
        return score_type.model_validate(score.model_dump())

    def _render_part(
        self, path: str, output_name: str, tick: int
    ) -> NDArray[np.float32]:
        key = path, tick
        if key in self._cache:
            return self._cache[key]
        part = self.composition.parts[path]
        score = self.composition.scores[part.score].score
        if not isinstance(score, light_animation.AnimationScore):
            raise RendererCapabilityError(f'{path}: score is not an animation')
        output = self.composition.output(path, output_name)
        stream = cast(LightType, output.stream)
        operation = self._static_operations.get(path)
        if operation is None:
            operation = light_animation.operation_at(
                score.body,
                Fraction(tick) / self.composition.rate(path, stream.timebase),
                self._local_parameters(score, part.parameters),
            )
        renderer = self.renderers.get(path)
        if isinstance(renderer, PythonAnimationScore):
            self._require_next_tick(path, tick)
            frame = renderer.render_lyte_frame(
                stream, self.states[path], tick, part.parameters
            )
        elif isinstance(operation, effects.Effect):
            description = cast(effects.EffectValue, operation)
            if renderer is None:
                raise RendererCapabilityError(
                    f'{path}: no renderer prepared for {description.effect!r}'
                )
            if self._descriptions[path] != description:
                renderer = build_effect(description)
                self.renderers[path] = renderer
                self._descriptions[path] = description
            self._require_next_tick(path, tick)
            frame = renderer.render(self._devices[path], self.states[path])
        else:
            rate = self.composition.rate(path, stream.timebase)
            at = Fraction(tick) / rate
            frames = self._source_frames(path, operation, tick, rate, at)
            frame = compose_frame(operation, stream, frames, at)
        result = animation.validate_float_light_frame(
            len(stream.layout.lights), len(stream.components), frame
        )
        self._cache[key] = result
        return result

    def _source_frames(
        self,
        path: str,
        operation: object,
        tick: int,
        rate: Fraction,
        at: Fraction,
    ) -> dict[OutputSelection, NDArray[np.float32]]:
        if isinstance(operation, light_animation.Cues):
            selections = [
                (source, exact_tick(local * rate))
                for source, local, _ in light_animation.cue_weights(operation, at)
            ]
        else:
            selections = [
                (source, tick) for source in light_animation.sources(operation)
            ]
        part = self.composition.parts[path]
        return {
            source: self._render_part(
                part.children[source.part], source.output, child_tick
            )
            for source, child_tick in selections
        }

    def _require_next_tick(self, path: str, tick: int) -> None:
        previous = self._last_ticks.get(path)
        if previous is not None and tick != previous + 1:
            raise ValueError(
                f'{path}: stateful rendering requires sequential logical ticks'
            )
        self._last_ticks[path] = tick

    @staticmethod
    def _local_parameters(
        score: light_animation.AnimationScore, parameters: dict[str, float]
    ) -> dict[str, float]:
        return {
            export.binding.parameter: parameters[export.name]
            for export in score.parameters
            if export.binding.name == 'animation'
        }


def compose_frame(
    operation: object,
    output: LightType,
    frames: dict[OutputSelection, NDArray[np.float32]],
    at: Fraction = Fraction(0),
) -> NDArray[np.float32]:
    count = len(output.layout.lights)
    components = len(output.components)
    if isinstance(operation, light_animation.Fill):
        frame = np.tile(np.asarray(operation.values, dtype=np.float32), (count, 1))
    elif isinstance(operation, light_animation.Reverse):
        frame = np.ascontiguousarray(frames[operation.source][::-1])
    elif isinstance(operation, light_animation.Gain):
        frame = frames[operation.source] * np.float32(operation.amount)
    elif isinstance(operation, light_animation.ComponentMap):
        frame = (
            frames[operation.source] @ np.asarray(operation.matrix, dtype=np.float32).T
        )
    elif isinstance(operation, light_animation.Place):
        frame = np.zeros((count, components), dtype=np.float32)
        indexes = {light.name: i for i, light in enumerate(output.layout.lights)}
        for placement in operation.placements:
            frame[[indexes[n] for n in placement.lights]] = frames[placement.source]
    elif isinstance(operation, light_animation.Mix):
        frame = np.zeros((count, components), dtype=np.float32)
        for source in operation.sources:
            frame += frames[source.source] * np.float32(source.weight)
        np.clip(frame, 0, 1, out=frame)
    elif isinstance(operation, light_animation.Crossfade):
        progress = np.float32(operation.fade.progress(at))
        frame = (
            frames[operation.outgoing] * (np.float32(1) - progress)
            + frames[operation.incoming] * progress
        )
    elif isinstance(operation, light_animation.Cues):
        frame = np.zeros((count, components), dtype=np.float32)
        for selection, _, weight in light_animation.cue_weights(operation, at):
            frame += frames[selection] * np.float32(weight)
    else:
        raise RendererCapabilityError(
            f'lyte cannot compose operation {type(operation).__name__}'
        )
    return np.ascontiguousarray(frame, dtype=np.float32)


def exact_tick(ticks: Fraction) -> int:
    if ticks.denominator != 1:
        raise ValueError(f'{ticks} is not an exact logical tick')
    return ticks.numerator
