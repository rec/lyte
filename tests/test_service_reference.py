"""Refresh with pytest -n 0 --force-regen tests/test_service_reference.py."""

import json
from pathlib import Path

from pytest_regressions.file_regression import FileRegressionFixture
from reccy.protocol import ipc, rpc
from ufor.library import Library

from lyte.installation_config import load_installation
from lyte.installation_playback import InstallationPlayback


def test_service_reference(file_regression: FileRegressionFixture) -> None:
    config = load_installation(Path('examples/installation.toml'))
    player = InstallationPlayback(config, Library([]), {'left': 301})
    lines = [
        '# Pixel control requests and replies',
        '',
        'These examples use the [example installation](../examples/installation.toml).',
        'Each request is followed by the command result. A queued test will',
        'start on the next frame. Check the lights to confirm delivery.',
        '',
    ]
    for title, request in [
        (
            'Queue a one-second test at 30 percent',
            rpc.Request(command='test', params={'level': 30.0, 'duration': 1.0}),
        ),
        (
            'Set master level to 0.30 on a scale from 0 to 1',
            rpc.Request(command='master_level', params={'level': 0.30}),
        ),
        ('Enter blackout', rpc.Request(command='blackout')),
        ('Request a test during blackout', rpc.Request(command='test')),
    ]:
        result = player.command(request.command, request.params)
        reply = (
            result.model_dump_json(exclude_none=True)
            if isinstance(result, ipc.Error)
            else json.dumps(result)
        )
        lines.extend(
            [f'## {title}', '', '```jsonl', request.model_dump_json(), reply, '```', '']
        )
    file_regression.check('\n'.join(lines), fullpath=Path('doc/service.md').resolve())
