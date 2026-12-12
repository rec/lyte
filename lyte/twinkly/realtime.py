from __future__ import annotations

import enum
import socket
import threading
import time

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel
from reccy.checks import Outcome, Result
from reccy.runtime import logging
from tinkly.client import TwinklyClient
from tinkly.discovery import DiscoveredDevice, discover
from tinkly.errors import DiscoveryError, ProtocolError
from tinkly.frame import send_frame

from ..retry import RetryConfig
from . import session
from .frame import frame_payload

LOGGER = logging.get_logger(__name__)

DISCOVERY_ATTEMPT_TIMEOUT = 5.0
RECOVERY_ATTEMPT_TIMEOUT = 3.0


class PlaybackConnectionState(enum.StrEnum):
    CONNECTING = enum.auto()
    STREAMING = enum.auto()
    RECOVERING = enum.auto()
    BLACKED_OUT = enum.auto()
    UNKNOWN = enum.auto()


class PlaybackConnection(BaseModel):
    state: PlaybackConnectionState = PlaybackConnectionState.UNKNOWN
    blackout_requested: bool = True

    def set_state(self, state: PlaybackConnectionState) -> None:
        self.state = state
        LOGGER.info(f'[connection] {state}')

    def begin_recovery(self) -> None:
        self.blackout_requested = True
        self.set_state(PlaybackConnectionState.RECOVERING)

    def resume_streaming(self) -> None:
        self.blackout_requested = False
        self.set_state(PlaybackConnectionState.STREAMING)

    def finish_blackout(self, succeeded: bool) -> None:
        self.blackout_requested = True
        state = (
            PlaybackConnectionState.BLACKED_OUT
            if succeeded
            else PlaybackConnectionState.UNKNOWN
        )
        self.set_state(state)


class FrameSendStatus(enum.StrEnum):
    SENT = enum.auto()
    TOKEN_MISSING = enum.auto()
    TRANSPORT_FAILED = enum.auto()


class FrameSendResult(BaseModel, frozen=True):
    status: FrameSendStatus
    byte_count: int = 0
    error: str | None = None


def send_realtime_frame(
    client: TwinklyClient,
    retry: RetryConfig,
    host: str,
    frame: NDArray[np.uint8],
    output: socket.socket | None = None,
) -> FrameSendResult:
    if client.token is None:
        return FrameSendResult(
            status=FrameSendStatus.TOKEN_MISSING,
            error='Twinkly authentication token is missing',
        )
    try:
        sent = send_frame(host, client.token.value, frame_payload(frame), output)
    except (OSError, ProtocolError, ValueError) as error:
        message = f'{type(error).__name__}: {error}'
        LOGGER.error(f'[network] Realtime UDP send to {host} failed: {message}')
        return FrameSendResult(status=FrameSendStatus.TRANSPORT_FAILED, error=message)
    return FrameSendResult(status=FrameSendStatus.SENT, byte_count=sent)


def read_led_count(
    client: TwinklyClient,
    retry: RetryConfig,
    planned_led_count: int | None,
    host: str,
    deadline: float | None = None,
    stop_event: threading.Event | None = None,
) -> int | None:
    LOGGER.debug(f'[step] Reading device info from {host}')
    led_count, gestalt = session.read_device_led_count(
        client,
        retry,
        f'HTTP device info read from {host}',
        deadline,
        stop_event,
    )
    if gestalt is None:
        LOGGER.error(f'[failed] Could not read device info from {host}.')
        return None
    if led_count is None:
        LOGGER.error('[failed] Device did not report number_of_led.')
        return None
    if planned_led_count is not None and planned_led_count != led_count:
        LOGGER.warning(
            f'[warn] {host}: configured for {planned_led_count} LEDs, '
            f'but device reports {led_count}; scaling output.'
        )
    LOGGER.info(f'[connected] {host}: {led_count} LEDs')
    return led_count


def prepare_device(
    client: TwinklyClient,
    retry: RetryConfig,
    host: str,
    deadline: float | None = None,
    stop_event: threading.Event | None = None,
) -> bool:
    LOGGER.debug('[step] Authenticating')
    token = session.authenticate_device(
        client,
        retry,
        f'login and verify with {host}',
        deadline,
        stop_event,
    )
    if token is None:
        LOGGER.error(f'[failed] Could not authenticate with {host}.')
        return False
    if client.token is None:
        LOGGER.error('[failed] Authentication succeeded without producing a token.')
        return False
    LOGGER.info(f'[connected] Authenticated with {host}')

    LOGGER.debug('[step] Switching to realtime mode')
    response = session.set_device_realtime_mode(
        client,
        retry,
        f'switch {host} to realtime mode',
        deadline,
        stop_event,
    )
    if response is None:
        LOGGER.error(f'[failed] Could not switch {host} to realtime mode.')
        return False
    LOGGER.info(f'[connected] {host} is in realtime mode')
    return True


def recover_streaming_device(
    client: TwinklyClient,
    retry: RetryConfig,
    configured_host: str | None,
    discovery_timeout: float | None,
    planned_led_count: int | None,
    expected_mac: str | None = None,
    stop_event: threading.Event | None = None,
) -> tuple[str, int] | None:
    if stop_event is not None and stop_event.is_set():
        return None
    deadline = time.monotonic() + RECOVERY_ATTEMPT_TIMEOUT
    if configured_host:
        hosts = [configured_host]
    else:
        timeout = min(discovery_timeout or DISCOVERY_ATTEMPT_TIMEOUT, 0.5)
        try:
            hosts = [d.ip_address for d in discover(timeout=timeout)]
        except (OSError, DiscoveryError, UnicodeDecodeError) as error:
            LOGGER.warning(f'[waiting] Twinkly discovery failed: {error}')
            return None
    for index, host in enumerate(hosts):
        if stop_event is not None and stop_event.is_set():
            return None
        now = time.monotonic()
        if now >= deadline:
            break
        candidate = TwinklyClient(host=host, timeout=client.timeout)
        probe_deadline = now + (deadline - now) / (len(hosts) - index)
        led_count = read_led_count(
            candidate, retry, None, host, probe_deadline, stop_event
        )
        if led_count is None:
            continue
        if expected_mac is not None and candidate.mac != expected_mac:
            LOGGER.error(
                f'[failed] {host} MAC changed: expected {expected_mac}, '
                f'found {candidate.mac}.'
            )
            continue
        if planned_led_count is not None and led_count != planned_led_count:
            LOGGER.warning(
                f'[warn] {host}: expected {planned_led_count} LEDs, found '
                f'{led_count}; scaling output.'
            )
        if prepare_device(candidate, retry, host, deadline, stop_event):
            client.host, client.mac, client.token = host, candidate.mac, candidate.token
            return host, led_count
    return None


def turn_off_device(client: TwinklyClient, retry: RetryConfig, host: str) -> bool:
    LOGGER.debug(f'[step] Reading device info from {host}')
    gestalt = session.read_gestalt(client, retry, f'HTTP device info read from {host}')
    if gestalt is None:
        LOGGER.error(f'[failed] Could not read device info from {host}.')
        return False
    session.set_mac_from_gestalt(client, gestalt)

    LOGGER.debug('[step] Authenticating')
    token = session.authenticate_device(
        client,
        retry,
        f'login and verify with {host}',
    )
    if token is None:
        LOGGER.error(f'[failed] Could not authenticate with {host}.')
        return False
    LOGGER.info(f'[connected] Authenticated with {host}')

    LOGGER.debug('[step] Switching device to off mode')
    response = session.set_off_mode_with_retry(
        client,
        retry,
        f'switch {host} to off mode',
    )
    if response is None:
        LOGGER.error(f'[failed] Could not switch {host} to off mode.')
        return False
    LOGGER.debug(f'[ok] {host} is off')
    return True


def turn_off_streaming_device(
    client: TwinklyClient,
    retry: RetryConfig,
    host: str,
    deadline: float | None = None,
) -> bool:
    LOGGER.debug('[step] Switching device to off mode')
    if client.mac is not None:
        info = session.read_gestalt(
            client, retry, f'verify {host} before blackout', deadline
        )
        if info is None or info.get('mac') != client.mac:
            LOGGER.error(f'[failed] Cannot verify {host} for blackout.')
            return False
    response = session.set_off_mode_with_retry(
        client,
        retry,
        f'switch {host} to off mode',
        deadline,
    )
    if response is None:
        LOGGER.error(f'[failed] Could not switch {host} to off mode.')
        return False
    LOGGER.debug(f'[ok] {host} is off')
    return True


def discovery_attempt(timeout: float) -> tuple[Result, list[DiscoveredDevice]]:
    """Distinguish a completed scan with no replies from a socket failure."""
    key = 'twinkly.responded'
    try:
        devices = list(discover(timeout=timeout))
    except OSError as error:
        return Result(
            key=key,
            outcome=Outcome.unknown,
            detail=f'Twinkly discovery failed: {error}',
        ), []
    return Result(
        key=key,
        outcome=Outcome.passed if devices else Outcome.failed,
        detail=f'{len(devices)} Twinkly discovery replies',
    ), devices


def discover_host(
    timeout: float | None, stop_event: threading.Event | None = None
) -> str | None:
    LOGGER.debug('[step] Discovering Twinkly devices')
    started_at = time.monotonic()
    attempts = 0
    while True:
        if stop_event is not None and stop_event.is_set():
            return None
        remaining = (
            None if timeout is None else timeout - (time.monotonic() - started_at)
        )
        if remaining is not None and remaining <= 0:
            LOGGER.error('[failed] No Twinkly discovery replies received.')
            return None
        attempt_timeout = DISCOVERY_ATTEMPT_TIMEOUT
        if remaining is not None:
            attempt_timeout = min(attempt_timeout, remaining)
        if stop_event is not None:
            attempt_timeout = min(attempt_timeout, 0.25)
        attempts += 1
        result, devices = discovery_attempt(attempt_timeout)
        if result.outcome == Outcome.unknown:
            LOGGER.error(f'[warn] {result.detail}')
            continue
        if result.outcome == Outcome.passed:
            if len(devices) > 1:
                LOGGER.debug('[warn] Multiple devices found; using the first one.')
            device = devices[0]
            LOGGER.info(f'[connected] Found {device.device_id} at {device.ip_address}')
            return device.ip_address
        if timeout is None:
            LOGGER.debug(
                f'[warn] No Twinkly discovery replies on attempt {attempts}; retrying.'
            )
        else:
            LOGGER.debug(f'[warn] No Twinkly discovery replies on attempt {attempts}.')


def probe_streaming_device(
    client: TwinklyClient,
    retry: RetryConfig,
    host: str,
    deadline: float,
    stop_event: threading.Event | None = None,
) -> bool:
    data = session.read_gestalt(
        client, retry, f'HTTP health probe for {host}', deadline, stop_event
    )
    return data is not None and (client.mac is None or data.get('mac') == client.mac)
