from __future__ import annotations

from collections.abc import Sequence

import tyro
from reccy.runtime import logging
from tinkly.client import TwinklyClient
from ufor.lights import Interpretation

from .. import animation, show
from ..retry import RetryConfig
from ..twinkly import realtime, track
from .config import AnimateConfig, validate_args

LOGGER = logging.get_logger(__name__)


def main() -> int:
    logging.configure()
    args = parse_args()
    return run_animate(args)


def run_animate(args: AnimateConfig) -> int:
    validate_args(args)
    prepared = show.prepare_animation(
        show.LightProgramSpec(
            selector=args.selector,
            output=args.light_output,
            parameters=args.parameters,
            wiring=args.wiring,
        ),
        args.library_config,
    )
    if prepared.requires_audio:
        raise ValueError(
            'audio-driven scores currently support offline preview and export only'
        )
    if prepared.output.components != ['red', 'green', 'blue']:
        raise ValueError('Twinkly output requires red, green, blue components')
    if prepared.output.interpretation != Interpretation.drive:
        raise ValueError('Twinkly output requires drive light values')

    host = args.host or realtime.discover_host(args.discovery_timeout)
    if host is None:
        return 1
    retry = RetryConfig(
        attempts=args.attempts,
        delay=args.retry_delay,
        backoff=args.retry_backoff,
    )
    client = TwinklyClient(host=host, timeout=args.timeout)
    twinkly_track = track.TwinklyTrack(
        client=client,
        retry=retry,
        host=host,
        configured_host=args.host,
        discovery_timeout=args.discovery_timeout,
        device=animation.Device(led_count=len(prepared.output.layout.lights)),
        logical_led_count=len(prepared.output.layout.lights),
        planned_led_count=args.led_count,
    )
    try:
        if not twinkly_track.prepare():
            return 1
        LOGGER.debug(
            f'[ok] Streaming {args.selector} to {host} for '
            f'{twinkly_track.device.led_count} LEDs '
            f'at {prepared.fps:g} FPS'
        )
        twinkly_track.stream_frames(
            args.selector,
            prepared.fps,
            args.duration,
            lambda: prepared.byte_frame(wired=True),
        )
    except KeyboardInterrupt:
        LOGGER.debug('')
        LOGGER.debug('[ok] Stopped')
    finally:
        twinkly_track.close()
    return 0


def parse_args(args: Sequence[str] | None = None) -> AnimateConfig:
    return tyro.cli(AnimateConfig, prog='lyte animate', args=args)
