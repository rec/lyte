"""Selectable Twinkly and WLED animation installations."""

from __future__ import annotations

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
import tyro
from numpy.typing import NDArray
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
)
from reccy.errors import ReccyError
from reccy.protocol import ipc, rpc
from reccy.reccy import Reccy, ReccyStatus
from reccy.runtime import logging
from reccy.services import controller
from reccy.services.lyte import LYTE_SERVICE
from tinkly import discovery
from tinkly.client import TwinklyClient
from ufor.library import Library

from . import (
    animation,
    installation_config,
    installation_playback,
    runtime_control,
)
from .cli_units import Seconds
from .control_recording import ControlRecorder
from .installation_dmx import ArtNetOutput, ArtNetStatus
from .metrics import DeliveryTiming, RenderCost
from .midi import MidiInput, input_messages, open_input
from .retry import RetryConfig
from .schedule import ScheduleStatus, SunsetScheduler
from .twinkly import diagnostic, realtime, session, track
from .wled_output import WledDdpOutput

LOGGER = logging.get_logger(__name__)
MAX_MIDI_MESSAGES_PER_FRAME = 128


class Run(BaseModel, frozen=True):
    config: Annotated[Path, tyro.conf.Positional] = Path('installation.toml')
    duration: Seconds | None = None
    record_input: Path | None = None


class Install(BaseModel, frozen=True):
    config: Annotated[Path, tyro.conf.Positional] = Path('installation.toml')


class Uninstall(BaseModel, frozen=True):
    pass


class Start(BaseModel, frozen=True):
    pass


class Stop(BaseModel, frozen=True):
    pass


class Restart(BaseModel, frozen=True):
    pass


class Status(BaseModel, frozen=True):
    pass


class InstallationCommandConfig(BaseModel, frozen=True):
    command: tyro.conf.OmitArgPrefixes[
        tyro.conf.OmitSubcommandPrefixes[
            Run | Install | Uninstall | Start | Stop | Restart | Status
        ]
    ]


class AmbiguousAssignmentError(installation_config.InstallationFileError):
    pass


@dataclass(frozen=True)
class DiscoveredTwinkly:
    host: str
    device: diagnostic.TwinklyDeviceInfo


@dataclass(frozen=True)
class TwinklyAssignment:
    name: str
    host: str
    device: diagnostic.TwinklyDeviceInfo


class StringStatus(BaseModel):
    transport: Literal['twinkly', 'wled'] = 'twinkly'
    state: str = 'pending'
    host: str | None = None
    mac: str | None = None
    led_count: int | None = None
    frame_count: int = 0
    failure_count: int = 0
    last_error: str | None = None


class InstallationStatus(ReccyStatus):
    schedule: ScheduleStatus | None = None
    artnet: ArtNetStatus | None = None
    fixtures: dict[str, dict[str, float | str]] = Field(default_factory=dict)
    recording: bool = False
    recording_path: str | None = None
    recording_error: str | None = None
    render_error: str | None = None
    status_error: str | None = None
    master_level: float = 1
    transition_duration: float = 0
    outgoing_animation: str | None = None
    transition_from_snapshot: bool = False
    animations: list[str] = Field(default_factory=list)
    render_costs: dict[str, dict[str, RenderCost]] = Field(default_factory=dict)
    delivery: DeliveryTiming | None = None
    active_animation: str | None = None
    queued_animation: str | None = None
    selection_error: str | None = None
    blackout: bool = False
    strings: dict[str, StringStatus] = Field(default_factory=dict)
    bindings: dict[str, str] = Field(default_factory=dict)
    midi_connected: bool = False
    midi_error: str | None = None
    note: int | None = None
    breath: int | None = None
    pitch_bend: int | None = None
    queued_test: runtime_control.LightTestCommand | None = None
    active_test: runtime_control.LightTestCommand | None = None


def assign_twinkly_devices(
    selectors: dict[str, installation_config.TwinklySelector],
    devices: list[DiscoveredTwinkly],
) -> dict[str, DiscoveredTwinkly]:
    matches = {
        name: [device for device in devices if selector.matches(device.device)]
        for name, selector in selectors.items()
    }

    def matching(
        exclude: tuple[str, str] | None = None,
    ) -> dict[str, DiscoveredTwinkly] | None:
        owners: dict[str, str] = {}
        selected: dict[str, DiscoveredTwinkly] = {}

        def assign(name: str, seen: set[str]) -> bool:
            for device in matches[name]:
                host = device.host
                if host in seen or (name, host) == exclude:
                    continue
                seen.add(host)
                if host not in owners or assign(owners[host], seen):
                    owners[host] = name
                    selected[name] = device
                    return True
            return False

        for name in sorted(matches, key=lambda n: len(matches[n])):
            if not assign(name, set()):
                return None
        return selected

    result = matching() if len(selectors) <= len({d.host for d in devices}) else None
    if result is None:
        unmatched = [n for n, m in matches.items() if not m]
        detail = ', '.join(unmatched) if unmatched else 'selectors'
        raise installation_config.InstallationFileError(
            f'could not assign Twinkly strings: {detail}'
        )
    if any(matching((n, d.host)) is not None for n, d in result.items()):
        raise AmbiguousAssignmentError('Twinkly device assignment is ambiguous')
    return result


class TwinklyOutput:
    def __init__(
        self,
        assignment: TwinklyAssignment,
        config: installation_config.InstallationFile,
    ) -> None:
        self.assignment = assignment
        self.status = StringStatus(host=assignment.host, mac=assignment.device.mac)
        client = TwinklyClient(host=assignment.host, timeout=config.timeout)
        self.track = track.TwinklyTrack(
            client=client,
            retry=RetryConfig(
                attempts=config.attempts,
                delay=config.retry_delay,
                backoff=config.retry_backoff,
            ),
            host=assignment.host,
            configured_host=None,
            discovery_timeout=config.discovery_timeout,
            device=animation.Device(led_count=1),
            expected_mac=assignment.device.mac,
            on_connection_state=self._connection_state,
            on_device_connected=self._connected,
            on_frame_sent=self._sent,
            on_output_failure=self._failed,
        )
        self.socket: socket.socket | None = None

    @property
    def led_count(self) -> int:
        return self.track.device.led_count

    def open(self, deadline: float | None = None) -> bool:
        opened = False
        try:
            if not self.track.prepare(deadline):
                self.status.state = 'failed'
                return False
            self.socket = socket.socket(
                socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP
            )
            self.status.state = 'streaming'
            self.status.led_count = self.led_count
            opened = True
            return True
        finally:
            if not opened:
                self.close()

    def send(self, animation_name: str, frame: NDArray[np.uint8]) -> bool:
        if self.socket is None:
            raise RuntimeError('Twinkly output is not open')
        sent = self.track.send_frame(animation_name, frame, self.socket)
        self.status.led_count = self.led_count
        return sent

    def close(self) -> None:
        try:
            self.track.close()
        finally:
            if self.socket is not None:
                self.socket.close()
                self.socket = None

    def _connected(self, host: str, mac: str | None) -> None:
        self.status.host = host
        self.status.mac = mac
        self.status.led_count = self.led_count

    def _connection_state(self, state: realtime.PlaybackConnectionState) -> None:
        self.status.state = state

    def _sent(self) -> None:
        self.status.frame_count += 1
        self.status.last_error = None

    def _failed(self, message: str) -> None:
        self.record_failure(message)

    def record_failure(self, message: str) -> None:
        self.status.state = 'failed'
        self.status.failure_count += 1
        self.status.last_error = message


class WledOutput:
    def __init__(self, target: installation_config.WledTarget, timeout: float) -> None:
        self.target = target
        self.timeout = timeout
        self.led_count = target.led_count
        self.status = StringStatus(
            transport='wled', host=target.host, led_count=target.led_count
        )
        self.output: WledDdpOutput | None = None

    def open(self) -> bool:
        # DDP has no handshake. Socket acquisition is retried by scheduled sends.
        self.status.state = 'ready'
        return True

    def send(self, animation_name: str, frame: NDArray[np.uint8]) -> bool:
        if self.output is None:
            output = WledDdpOutput(self.target.host, self.led_count)
            try:
                output.socket.settimeout(self.timeout)
            except OSError:
                output.close()
                raise
            self.output = output
        try:
            self.output.send(frame)
        except OSError:
            self.output.close()
            self.output = None
            raise
        self.status.state = 'sending (unconfirmed)'
        self.status.frame_count += 1
        self.status.last_error = None
        return True

    def record_failure(self, message: str) -> None:
        self.status.state = 'failed'
        self.status.failure_count += 1
        self.status.last_error = message

    def close(self) -> None:
        if self.output is not None:
            try:
                self.output.send(np.zeros((self.led_count, 3), dtype=np.uint8))
            except OSError as error:
                self.record_failure(str(error))
                LOGGER.warning(f'Could not send final WLED blackout: {error}')
            finally:
                self.output.close()
                self.output = None
        if self.status.state != 'failed':
            self.status.state = 'stopped'


class InstallationService(Reccy):
    name = 'lyte'
    service_spec = LYTE_SERVICE
    status_model = InstallationStatus
    rpc_enabled = True

    config: installation_config.InstallationFile
    library: Library
    outputs: dict[str, TwinklyOutput | WledOutput]

    model_config = ConfigDict(arbitrary_types_allowed=True)

    _midi_port: MidiInput | None = PrivateAttr(default=None)
    _next_midi_open_at: float = PrivateAttr(default=0.0)
    _midi_connected: bool = PrivateAttr(default=False)
    _midi_error: str | None = PrivateAttr(default=None)
    _stop_requested: threading.Event = PrivateAttr(default_factory=threading.Event)
    _lock: threading.RLock = PrivateAttr(default_factory=threading.RLock)
    _strings: dict[str, StringStatus] = PrivateAttr(default_factory=dict)
    _artnet: ArtNetStatus | None = PrivateAttr(default=None)
    _delivery: DeliveryTiming | None = PrivateAttr(default=None)
    _render_error: str | None = PrivateAttr(default=None)
    _status_error: str | None = PrivateAttr(default=None)
    _schedule_status: ScheduleStatus | None = PrivateAttr(default=None)

    def publish_status(self) -> None:
        try:
            super().publish_status()
        except (OSError, ReccyError, ValueError) as error:
            if self._status_error != str(error):
                LOGGER.error(f'Could not publish installation status: {error}')
            self._status_error = str(error)
        else:
            self._status_error = None

    @cached_property
    def playback(self) -> installation_playback.InstallationPlayback:
        return installation_playback.InstallationPlayback(
            self.config, self.library, {n: o.led_count for n, o in self.outputs.items()}
        )

    @cached_property
    def scheduler(self) -> SunsetScheduler | None:
        return SunsetScheduler(self.config.schedule) if self.config.schedule else None

    @cached_property
    def artnet_output(self) -> ArtNetOutput | None:
        if self.config.artnet is None:
            return None
        return ArtNetOutput(
            self.config.artnet,
            sorted({f.universe for f in self.config.dmx.values()}),
            self.config.timeout,
        )

    def rpc_response(
        self, request: rpc.Request, cancelled: threading.Event
    ) -> rpc.Result:
        with self._lock:
            if cancelled.is_set():
                return ipc.Error(type='error', message='request was cancelled')
            if request.command == 'status':
                return self.status_snapshot().model_dump(mode='json')
            if request.command == 'stop':
                self._stop_requested.set()
                return 'ok'
            if self._stop_requested.is_set():
                return ipc.Error(type='error', message='installation is stopping')
            result = self.playback.command(request.command, request.params)
        if not isinstance(result, ipc.Error):
            self.publish_status()
        return result

    def _snapshot_outputs(self, delivery: DeliveryTiming | None = None) -> None:
        with self._lock:
            self._strings = {n: o.status.model_copy() for n, o in self.outputs.items()}
            self._artnet = (
                self.artnet_output.status.model_copy(deep=True)
                if self.artnet_output
                else None
            )
            if delivery is not None:
                self._delivery = delivery.model_copy()

    def status_snapshot(self) -> InstallationStatus:
        with self._lock:
            if not self._strings and self.outputs:
                self._snapshot_outputs()
            active = None if self.playback.active is None else self.playback.active.name
            bindings = (
                {}
                if self.playback.active is None
                else self.config.animations[self.playback.active.name].outputs.copy()
            )
            return InstallationStatus(
                schedule=self._schedule_status,
                artnet=self._artnet,
                fixtures=self.playback.fixtures.values,
                recording=self.playback.recorder is not None
                and self.playback.recorder.stream is not None
                and self.playback.recorder.error is None,
                recording_path=str(self.playback.recorder.path)
                if self.playback.recorder
                else None,
                recording_error=self.playback.recorder.error
                if self.playback.recorder
                else None,
                render_error=self._render_error,
                status_error=self._status_error,
                master_level=self.playback.master_level,
                transition_duration=self.playback.transition_duration,
                outgoing_animation=self.playback.outgoing.name
                if self.playback.outgoing
                else None,
                transition_from_snapshot=self.playback.transition_snapshot is not None,
                animations=list(self.config.animations),
                render_costs=self.playback.render_costs,
                delivery=self._delivery,
                running=self._started,
                errors=self._errors.copy(),
                active_animation=active,
                queued_animation=self.playback.queued_name,
                selection_error=self.playback.selection_error,
                blackout=self.playback.blackout,
                strings=self._strings,
                bindings=bindings,
                midi_connected=self._midi_connected,
                midi_error=self._midi_error,
                note=self.playback.performance.note,
                breath=self.playback.performance.breath,
                pitch_bend=self.playback.performance.pitch,
                queued_test=self.playback.selected_test,
                active_test=(
                    None
                    if self.playback.active_test is None
                    else self.playback.active_test.command
                ),
            ).model_copy(deep=True)

    def run(
        self, duration: float | None = None, record_input: Path | None = None
    ) -> int:
        if duration is not None and duration <= 0:
            raise ValueError('duration must be greater than zero')
        self.playback.select(self.config.initial_animation)
        if record_input is not None:
            self.playback.recorder = ControlRecorder(record_input)
            self.playback.recorder.start(self.config, self.library)
        self._snapshot_outputs()
        opened: list[TwinklyOutput | WledOutput] = []
        try:
            self.start()
            setup_deadline = time.monotonic() + self.config.setup_timeout
            for name, output in self.outputs.items():
                if self._stop_requested.is_set():
                    return 0
                if isinstance(output, TwinklyOutput):
                    output.track.stop_event = self._stop_requested
                    ready = output.open(setup_deadline)
                else:
                    ready = output.open()
                self._snapshot_outputs()
                if ready:
                    opened.append(output)
                else:
                    self.publish_error(f'{name}: could not open output')
            if len(opened) != len(self.outputs):
                return 1
            self.publish_status()
            first_frame = time.monotonic()
            next_frame = first_frame
            frame_index = 0
            deadline = None if duration is None else next_frame + duration
            delivery = DeliveryTiming(scheduled_interval_seconds=1 / self.config.fps)
            previous_frame: float | None = None
            while not self._stop_requested.is_set():
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    break
                if now < next_frame:
                    wake = next_frame if deadline is None else min(next_frame, deadline)
                    self._stop_requested.wait(wake - now)
                    continue
                self._process_midi(now)
                delivery.record(
                    None if previous_frame is None else now - previous_frame,
                    now - next_frame,
                )
                previous_frame = now
                assert self.playback.active is not None
                previous_error = self._render_error
                try:
                    frames = self.render(now)
                except (OSError, RuntimeError, ValueError) as error:
                    if self._render_error != str(error):
                        LOGGER.error(f'Animation render failed; continuing: {error}')
                    self._render_error = str(error)
                    frames = []
                else:
                    self._render_error = None
                if self._render_error != previous_error:
                    self.publish_status()
                failures = delivery.output_failures
                recovered = False
                errors: list[str] = []
                for name, frame in frames:
                    output = self.outputs[name]
                    started = time.perf_counter()
                    try:
                        recovering = (
                            output.status.state
                            == realtime.PlaybackConnectionState.RECOVERING
                        )
                        if output.send(self.playback.active.name, frame):
                            recovered |= recovering
                        elif not recovering:
                            delivery.output_failures += 1
                    except (OSError, RuntimeError, ValueError) as error:
                        delivery.output_failures += 1
                        output.record_failure(str(error))
                        errors.append(f'{name}: output failed: {error}')
                    finally:
                        delivery.output_seconds += time.perf_counter() - started
                if self.artnet_output is not None:
                    started = time.perf_counter()
                    if not self.artnet_output.send(self.playback.dmx_frames):
                        delivery.output_failures += 1
                    delivery.output_seconds += time.perf_counter() - started
                self._snapshot_outputs(delivery)
                for message in errors:
                    self.publish_error(message)
                if (delivery.output_failures != failures or recovered) and not errors:
                    self.publish_status()
                frame_index = max(
                    frame_index + 1,
                    int((now - first_frame) * self.config.fps) + 1,
                )
                next_frame = first_frame + frame_index / self.config.fps
        except KeyboardInterrupt:
            LOGGER.info('[installation] Interrupted.')
        finally:
            with self._lock:
                self._stop_requested.set()
            if self.playback.recorder is not None:
                try:
                    self.playback.recorder.close()
                except (OSError, RuntimeError, ValueError) as error:
                    LOGGER.error(f'[shutdown] Could not close recording: {error}')
            self._close_midi()
            if self.artnet_output is not None:
                try:
                    if not self.artnet_output.send(
                        self.playback.fixture_frames(force_blackout=True)
                    ):
                        LOGGER.error('[shutdown] Art-Net blackout was not sent')
                except (OSError, RuntimeError, ValueError) as error:
                    LOGGER.error(f'[shutdown] Art-Net blackout failed: {error}')
                finally:
                    try:
                        self.artnet_output.close()
                    except (OSError, RuntimeError, ValueError) as error:
                        LOGGER.error(f'[shutdown] Could not close Art-Net: {error}')
            try:
                if opened:
                    with ThreadPoolExecutor(max_workers=min(len(opened), 4)) as pool:
                        closing = {
                            pool.submit(output.close): name
                            for name, output in self.outputs.items()
                            if output in opened
                        }
                        for future in as_completed(closing):
                            name = closing[future]
                            try:
                                future.result()
                            except (OSError, RuntimeError, ValueError) as error:
                                LOGGER.error(
                                    f'[shutdown] Could not close {name}: {error}'
                                )
                            else:
                                output = self.outputs[name]
                                state = (
                                    output.track.connection.state
                                    if isinstance(output, TwinklyOutput)
                                    else output.status.state
                                )
                                LOGGER.info(f'[shutdown] {name}: {state}')
            finally:
                self._snapshot_outputs()
                try:
                    self.close()
                except (OSError, RuntimeError, ValueError) as error:
                    LOGGER.error(f'[shutdown] Could not close service: {error}')
        return 0

    def render(self, now: float) -> list[tuple[str, NDArray[np.uint8]]]:
        recorder = self.playback.recorder
        recording_error = recorder.error if recorder is not None else None
        delivery = None
        try:
            with self._lock:
                schedule_changed = False
                if self.scheduler is not None:
                    scheduled = self.scheduler.evaluate(datetime.now(UTC))
                    previous = self._schedule_status
                    schedule_changed = previous is None or (
                        scheduled.phase != previous.phase
                        or scheduled.starts_at != previous.starts_at
                        or scheduled.error != previous.error
                    )
                    self._schedule_status = scheduled
                    self.playback.schedule_level = scheduled.level
                    if schedule_changed and scheduled.error:
                        LOGGER.error(f'Daily schedule: {scheduled.error}')
                self.playback.led_counts.update(
                    {n: o.led_count for n, o in self.outputs.items()}
                )
                revision = self.playback.revision
                if recorder is not None:
                    delivery = recorder.capture(
                        now, self.playback.led_counts, self.playback.schedule_level
                    )
                frames = self.playback.render_frame(now)
                changed = schedule_changed or self.playback.revision != revision
        finally:
            if recorder is not None:
                recorder.save(delivery)
                if recorder.error != recording_error:
                    self.publish_status()
        if changed:
            self.publish_status()
        return frames

    def _process_midi(self, now: float) -> None:
        if self.config.midi is None:
            return
        if self._midi_port is None:
            if now < self._next_midi_open_at:
                return
            try:
                self._midi_port = open_input(self.config.midi)
            except (OSError, ValueError) as error:
                self._next_midi_open_at = now + 1
                self._set_midi_status(False, str(error))
                return
            self._set_midi_status(True, None)
        try:
            messages = list(
                input_messages(
                    self._midi_port, self.config.midi, MAX_MIDI_MESSAGES_PER_FRAME
                )
            )
        except (OSError, ValueError) as error:
            self._close_midi()
            self._next_midi_open_at = now + 1
            with self._lock:
                self.playback.reset_midi()
            self._set_midi_status(False, str(error))
            return
        with self._lock:
            revision = self.playback.revision
            for message in messages:
                try:
                    self.playback.receive_midi(message)
                except (OSError, ValueError) as error:
                    LOGGER.error(f'MIDI playback failed: {error}')
            changed = self.playback.revision != revision
        if changed:
            self.publish_status()

    def _set_midi_status(self, connected: bool, error: str | None) -> None:
        with self._lock:
            changed = self._midi_connected != connected or self._midi_error != error
            self._midi_connected = connected
            self._midi_error = error
        if changed:
            self.publish_status()

    def _close_midi(self) -> None:
        if self._midi_port is None:
            return
        try:
            self._midi_port.close()
        except (OSError, ValueError) as error:
            LOGGER.warning(f'[warn] Could not close MIDI input: {error}')
        self._midi_port = None


def discover_assignments(
    config: installation_config.InstallationFile,
) -> dict[str, TwinklyAssignment]:
    if not config.twinkly:
        return {}
    deadline = time.monotonic() + config.startup_timeout

    def remaining() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise installation_config.InstallationFileError(
                f'device discovery exceeded startup_timeout={config.startup_timeout:g}s'
            )
        return seconds

    retry = RetryConfig(
        attempts=config.attempts,
        delay=config.retry_delay,
        backoff=config.retry_backoff,
    )
    observed: dict[str, DiscoveredTwinkly] = {}
    while True:
        try:
            scan = list(discovery.discover(min(config.discovery_timeout, remaining())))
        except OSError as error:
            LOGGER.warning(f'[waiting] Twinkly discovery failed: {error}')
            scan = []
        for found in scan:
            client = TwinklyClient(
                host=found.ip_address, timeout=min(config.timeout, remaining())
            )
            gestalt = session.read_gestalt(
                client, retry, f'GET gestalt on {found.ip_address}', deadline=deadline
            )
            if gestalt is None:
                LOGGER.warning(
                    f'[waiting] Could not read gestalt from {found.ip_address}'
                )
                continue
            device = diagnostic.TwinklyDeviceInfo.from_gestalt(gestalt)
            identity = device.mac or found.device_id or found.ip_address
            observed = {k: v for k, v in observed.items() if v.host != found.ip_address}
            observed[identity.casefold()] = DiscoveredTwinkly(found.ip_address, device)
            LOGGER.info(f'[discovered] {found.ip_address}: {_describe_device(device)}')
        try:
            assignment = assign_twinkly_devices(config.twinkly, list(observed.values()))
        except AmbiguousAssignmentError:
            raise
        except installation_config.InstallationFileError as error:
            LOGGER.warning(f'[waiting] {error}')
            time.sleep(min(config.retry_delay, remaining()))
            continue
        remaining()
        return {
            name: TwinklyAssignment(name, found.host, found.device)
            for name, found in assignment.items()
        }


def build_service(
    config: installation_config.InstallationFile,
    assignments: dict[str, TwinklyAssignment] | None = None,
) -> InstallationService:
    library = installation_playback.load_library(config)
    resolved = discover_assignments(config) if assignments is None else assignments
    if set(resolved) != set(config.twinkly):
        raise installation_config.InstallationFileError(
            'Twinkly assignments do not match configured strings'
        )
    return InstallationService(
        config=config,
        library=library,
        outputs={
            **{n: TwinklyOutput(v, config) for n, v in resolved.items()},
            **{n: WledOutput(v, config.timeout) for n, v in config.wled.items()},
        },
    )


def run_installation_command(
    config: Run | Install | Uninstall | Start | Stop | Restart | Status,
) -> int:
    if isinstance(config, Run):
        return build_service(installation_config.load_installation(config.config)).run(
            config.duration, config.record_input
        )
    runtime = InstallationService.model_construct()
    if isinstance(config, Install):
        runtime.install_service(['installation', 'run', str(config.config.resolve())])
    elif isinstance(config, Uninstall):
        runtime.uninstall_service()
    elif isinstance(config, Start):
        runtime.start_service()
    elif isinstance(config, Stop):
        runtime.stop_service()
    elif isinstance(config, Restart):
        runtime.restart_service()
    result = runtime.service_status()
    controller.print_service_status(LYTE_SERVICE.name, result)
    return 1 if isinstance(config, Status) and result.running is False else 0


def _describe_device(device: diagnostic.TwinklyDeviceInfo) -> str:
    return (
        ' '.join(
            value
            for value in (device.device_name, device.product_name, device.product_code)
            if value is not None
        )
        or 'unnamed Twinkly'
    )
