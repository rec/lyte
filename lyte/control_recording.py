"""A delivery journal using uFor MIDI events and reccy command requests."""

from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal, TextIO

import mido
from pydantic import BaseModel, Field
from reccy.protocol import rpc
from reccy.runtime import logging
from ufor.events import MidiEvent
from ufor.library import Library

from .installation_config import InstallationFile

LOGGER = logging.get_logger(__name__)
MAX_PENDING_INPUTS = 4096


class RecordingHeader(BaseModel, frozen=True):
    kind: Literal['lyte-control-recording'] = 'lyte-control-recording'
    installation: dict[str, object]
    scores: dict[str, dict[str, object]]


class Delivery(BaseModel, frozen=True):
    at: float = Field(allow_inf_nan=False)
    string_counts: dict[str, Annotated[int, Field(gt=0)]]
    inputs: list[MidiEvent | rpc.Request]
    schedule_level: float = Field(default=1, ge=0, le=1)


class ControlRecorder:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.stream: TextIO | None = None
        self.error: str | None = None
        self._lock = Lock()
        self.pending: list[MidiEvent | rpc.Request] = []
        self.tick = 0
        self.ordinal = 0
        try:
            self.stream = path.open('x')
        except OSError as error:
            self.fail(error)

    def start(self, config: InstallationFile, library: Library) -> None:
        if self.error is not None:
            return
        try:
            self.write(recording_header(config, library).model_dump_json())
        except (OSError, ValueError) as error:
            self.fail(error)

    def midi(self, message: mido.Message) -> None:
        if self.error is not None:
            return
        self._append(
            MidiEvent(tick=self.tick, ordinal=self.ordinal, data=message.bytes())
        )
        self.ordinal += 1

    def command(self, command: str, params: dict[str, object]) -> None:
        if self.error is not None:
            return
        self._append(rpc.Request(command=command, params=params))

    def _append(self, event: MidiEvent | rpc.Request) -> None:
        with self._lock:
            if self.error is not None:
                return
            if len(self.pending) < MAX_PENDING_INPUTS:
                self.pending.append(event)
                return
            self.error = (
                f'Recording exceeded {MAX_PENDING_INPUTS} inputs between deliveries'
            )
            self.pending.clear()
        LOGGER.error(self.error)

    def capture(
        self, now: float, counts: dict[str, int], schedule_level: float
    ) -> Delivery | None:
        if self.error is not None or self.stream is None:
            return None
        inputs, self.pending = self.pending, []
        self.tick += 1
        try:
            return Delivery(
                at=now,
                string_counts=counts,
                inputs=inputs,
                schedule_level=schedule_level,
            )
        except ValueError as error:
            self.error = str(error)
            LOGGER.error(f'Control recording stopped: {error}')
            return None

    def save(self, delivery: Delivery | None) -> None:
        if self.error is not None:
            self.close()
        elif delivery is not None:
            try:
                exclude = {'schedule_level'} if delivery.schedule_level == 1 else None
                self.write(delivery.model_dump_json(exclude=exclude))
            except ValueError as error:
                self.fail(error)

    def write(self, line: str) -> None:
        if self.stream is None:
            return
        try:
            self.stream.write(line + '\n')
            self.stream.flush()
        except (OSError, ValueError) as error:
            self.fail(error)

    def close(self) -> None:
        if self.error is None:
            self.write('{"kind":"end"}')
        self.pending.clear()
        if self.stream is None:
            return
        try:
            self.stream.close()
        except (OSError, ValueError) as error:
            self.fail(error)
        finally:
            self.stream = None

    def fail(self, error: OSError | ValueError) -> None:
        if self.error is None:
            LOGGER.error(f'Control recording stopped: {error}')
        with self._lock:
            self.error = self.error or str(error)
            self.pending.clear()
        if self.stream is not None:
            try:
                self.stream.close()
            except (OSError, ValueError):
                pass
            self.stream = None


def recording_header(config: InstallationFile, library: Library) -> RecordingHeader:
    return RecordingHeader(
        installation=config.model_dump(mode='json'),
        scores={
            e.key: {'sha256': e.sha256, 'score': e.resolved.model_dump(mode='json')}
            for e in library.entries.values()
            if e.resolved is not None
        }
        | {
            f'fixture:{n}': {'sha256': sha256(f.profile.read_bytes()).hexdigest()}
            for n, f in config.dmx.items()
        },
    )
