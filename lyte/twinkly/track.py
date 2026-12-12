"""Twinkly frame delivery with independent health checks and recovery."""

from __future__ import annotations

import math
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, SkipValidation
from reccy.runtime import logging
from tinkly.client import TwinklyClient

from .. import animation
from ..retry import RetryConfig
from . import realtime

LOGGER = logging.get_logger(__name__)

BLACKOUT_TIMEOUT = 3.0
HEALTH_CHECK_INTERVAL = 2.0
HEALTH_CHECK_TIMEOUT = 1.0


class FrameDeadlineReport(BaseModel):
    frame_count: int = 0
    late_frames: int = 0
    missed_deadlines: int = 0
    worst_overrun_ms: float = 0
    recovery_count: int = 0
    recovery_duration_ms: float = 0

    def record_frame(self, elapsed: float, deadline: float) -> None:
        self.frame_count += 1
        overrun = elapsed - deadline
        if overrun <= 0:
            return
        self.late_frames += 1
        self.missed_deadlines += max(1, math.floor(elapsed / deadline))
        self.worst_overrun_ms = max(self.worst_overrun_ms, overrun * 1000)

    def record_recovery(self, duration: float) -> None:
        self.recovery_count += 1
        self.recovery_duration_ms += duration * 1000

    def log_report(self, name: str, fps: float) -> None:
        LOGGER.info(
            f'[report] {name} {fps:g} FPS: {self.frame_count} frames, '
            f'{self.late_frames} late frames, {self.missed_deadlines} missed '
            f'deadlines, worst overrun {self.worst_overrun_ms:.2f} ms, '
            f'{self.recovery_count} recoveries over '
            f'{self.recovery_duration_ms:.2f} ms.'
        )


class TwinklyTrack(BaseModel):
    client: TwinklyClient
    retry: RetryConfig
    host: str
    configured_host: str | None
    discovery_timeout: float | None
    device: animation.Device
    logical_led_count: int | None = None
    planned_led_count: int | None = None
    expected_mac: str | None = None
    stop_event: SkipValidation[threading.Event] | None = None
    on_connection_state: (
        SkipValidation[Callable[[realtime.PlaybackConnectionState], None]] | None
    ) = None
    on_device_connected: SkipValidation[Callable[[str, str | None], None]] | None = None
    on_health_check: SkipValidation[Callable[[], None]] | None = None
    on_frame_sent: SkipValidation[Callable[[], None]] | None = None
    on_output_failure: SkipValidation[Callable[[str], None]] | None = None
    last_health_check: float | None = None
    connection: realtime.PlaybackConnection = Field(
        default_factory=realtime.PlaybackConnection
    )

    _worker: ThreadPoolExecutor = PrivateAttr(
        default_factory=lambda: ThreadPoolExecutor(max_workers=1)
    )
    _probe: Future[bool] | None = PrivateAttr(default=None)
    _recovery: Future[tuple[str, int] | None] | None = PrivateAttr(default=None)
    _next_retry: float = PrivateAttr(default=0)
    _cancel: threading.Event = PrivateAttr(default_factory=threading.Event)
    _verified: bool = PrivateAttr(default=False)

    def prepare(self, deadline: float | None = None) -> bool:
        self._set_connection_state(realtime.PlaybackConnectionState.CONNECTING)
        led_count = realtime.read_led_count(
            self.client,
            self.retry,
            self.planned_led_count,
            self.host,
            deadline,
            self.stop_event,
        )
        if led_count is None:
            return False
        if self.expected_mac is not None and self.client.mac != self.expected_mac:
            LOGGER.error(
                f'[failed] {self.host} does not match expected MAC {self.expected_mac}'
            )
            return False
        self.expected_mac = self.client.mac
        self._verified = True
        self.device = animation.Device(led_count=led_count)
        self._warn_if_scaling()
        if not realtime.prepare_device(
            self.client,
            self.retry,
            self.host,
            deadline=deadline,
            stop_event=self.stop_event,
        ):
            return False
        self.connection.resume_streaming()
        self._notify_connection_state()
        self._notify_device_connected()
        self._notify_health_check()
        return True

    def close(self) -> None:
        self._cancel.set()
        self._worker.shutdown(wait=True, cancel_futures=True)
        if not self._verified:
            return
        deadline = time.monotonic() + BLACKOUT_TIMEOUT
        self.connection.finish_blackout(
            realtime.turn_off_streaming_device(
                self.client, self.retry, self.client.host, deadline
            )
        )
        self._notify_connection_state()

    def stream_frames(
        self,
        name: str,
        fps: float,
        duration: float | None,
        render_frame: Callable[[], NDArray[np.uint8]],
        before_frame: Callable[[], None] | None = None,
    ) -> None:
        frame_delay = 1 / fps
        stop_at = None if duration is None else time.monotonic() + duration
        report = FrameDeadlineReport()
        recovery_started: float | None = None
        LOGGER.info(f'[output] Streaming {name} frames at {fps:g} FPS')
        with socket.socket(
            socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP
        ) as output:
            try:
                while stop_at is None or time.monotonic() < stop_at:
                    if self.stop_event is not None and self.stop_event.is_set():
                        return
                    started_at = time.monotonic()
                    if self._check_health(started_at):
                        if recovery_started is not None:
                            report.record_recovery(started_at - recovery_started)
                            recovery_started = None
                        if before_frame is not None:
                            before_frame()
                        frame = self._device_frame(render_frame())
                        if not self._send_frame(name, frame, output):
                            recovery_started = started_at
                        elapsed = time.monotonic() - started_at
                        report.record_frame(elapsed, frame_delay)
                    else:
                        if recovery_started is None:
                            recovery_started = started_at
                        elapsed = 0.0
                    remaining = frame_delay - elapsed
                    if stop_at is not None:
                        remaining = min(remaining, stop_at - started_at - elapsed)
                    if remaining > 0:
                        if self.stop_event is None:
                            time.sleep(remaining)
                        elif self.stop_event.wait(remaining):
                            return
            finally:
                report.log_report(name, fps)

    def send_frame(
        self,
        name: str,
        frame: NDArray[np.uint8],
        output: socket.socket,
    ) -> bool:
        if not self._check_health(time.monotonic()):
            return False
        return self._send_frame(name, self._device_frame(frame), output)

    def _check_health(self, started_at: float) -> bool:
        if self.connection.state == realtime.PlaybackConnectionState.RECOVERING:
            if self._recovery is None:
                if started_at >= self._next_retry:
                    self._start_recovery()
                return False
            if not self._recovery.done():
                return False
            future, self._recovery = self._recovery, None
            if (result := future.result()) is None:
                self._next_retry = started_at + self.retry.delay
                return False
            self.host, led_count = result
            self.device = animation.Device(led_count=led_count)
            self._warn_if_scaling()
            self.connection.resume_streaming()
            self._notify_connection_state()
            self._notify_device_connected()
            self._notify_health_check()
            self.last_health_check = started_at
        if self._probe is not None and self._probe.done():
            probe, self._probe = self._probe, None
            if not probe.result():
                message = f'HTTP health probe to {self.host} failed'
                LOGGER.error(f'[network] {message}; recovering output.')
                self._notify_output_failure(message)
                self._start_recovery()
                return False
            self._notify_health_check()
        if self.last_health_check is None:
            self.last_health_check = started_at
        elif (
            self._probe is None
            and started_at - self.last_health_check >= HEALTH_CHECK_INTERVAL
        ):
            self.last_health_check = started_at
            self._probe = self._worker.submit(
                realtime.probe_streaming_device,
                TwinklyClient(
                    host=self.host, mac=self.expected_mac, timeout=self.client.timeout
                ),
                self.retry,
                self.host,
                started_at + HEALTH_CHECK_TIMEOUT,
                self.stop_event or self._cancel,
            )
        return True

    def _send_frame(
        self,
        name: str,
        frame: NDArray[np.uint8],
        output: socket.socket,
    ) -> bool:
        result = realtime.send_realtime_frame(
            self.client, self.retry, self.host, frame, output
        )
        if result.status is realtime.FrameSendStatus.SENT:
            self._notify_frame_sent()
            return True
        message = result.error or result.status
        LOGGER.error(
            f'[network] {name} frame send to {self.host} failed: '
            f'{message}; recovering output.'
        )
        self._notify_output_failure(
            f'{name} frame send to {self.host} failed: {message}'
        )
        self._start_recovery()
        return False

    def _start_recovery(self) -> None:
        if self._probe is not None:
            self._probe.cancel()
            self._probe = None
        if self.connection.state != realtime.PlaybackConnectionState.RECOVERING:
            self.connection.begin_recovery()
            self._notify_connection_state()
        self._recovery = self._worker.submit(
            realtime.recover_streaming_device,
            self.client,
            self.retry,
            self.configured_host or (self.host if self.expected_mac is None else None),
            self.discovery_timeout,
            self.planned_led_count,
            self.expected_mac,
            self.stop_event or self._cancel,
        )

    def _device_frame(self, frame: NDArray[np.uint8]) -> NDArray[np.uint8]:
        return animation.validate_byte_rgb_frame(
            self.device, animation.scale_byte_rgb_frame(frame, self.device.led_count)
        )

    def _warn_if_scaling(self) -> None:
        if (
            self.logical_led_count is not None
            and self.logical_led_count != self.device.led_count
        ):
            LOGGER.warning(
                f'[warn] {self.host}: score has {self.logical_led_count} LEDs, '
                f'but device has {self.device.led_count}; scaling output.'
            )

    def _set_connection_state(self, state: realtime.PlaybackConnectionState) -> None:
        self.connection.set_state(state)
        self._notify_connection_state()

    def _notify_connection_state(self) -> None:
        if self.on_connection_state is not None:
            self.on_connection_state(self.connection.state)

    def _notify_device_connected(self) -> None:
        if self.on_device_connected is not None:
            self.on_device_connected(self.host, self.client.mac)

    def _notify_health_check(self) -> None:
        if self.on_health_check is not None:
            self.on_health_check()

    def _notify_frame_sent(self) -> None:
        if self.on_frame_sent is not None:
            self.on_frame_sent()

    def _notify_output_failure(self, message: str) -> None:
        if self.on_output_failure is not None:
            self.on_output_failure(message)

    model_config = ConfigDict(arbitrary_types_allowed=True)
