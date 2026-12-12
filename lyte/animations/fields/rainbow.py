from __future__ import annotations

from typing import ClassVar

import numpy as np
from numpy.typing import NDArray
from ufor import effects

from ...animation import Animation, Device, Family, State, float_color_from_rgb
from .. import validators
from ..colors import wheel_color


class RainbowState(State):
    position: int = 0


class RainbowRenderer(effects.RainbowSettings, Animation[RainbowState]):
    family: ClassVar[str] = Family.FIELDS

    def initial_state(self, device: Device) -> RainbowState:
        validators.validate_span(
            device.led_count,
            self.start,
            validators.resolve_end(device.led_count, self.end),
        )
        return RainbowState()


class Rainbow(effects.Rainbow, RainbowRenderer):
    def render(self, device: Device, state: RainbowState) -> NDArray[np.float32]:
        frame = np.zeros((device.led_count, 3), dtype=np.float32)
        for i in range(validators.span_size(device.led_count, self.start, self.end)):
            frame[self.start + i] = float_color_from_rgb(
                wheel_color((i + state.position) % 255)
            )
        validators.advance_rainbow(state, self.step)
        return frame
