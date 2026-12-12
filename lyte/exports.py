"""Publish complete exports without replacing user files."""

from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory


def publish_text(path: Path, text: str | Iterable[str]) -> None:
    with TemporaryDirectory(prefix='.lyte-export-', dir=path.parent) as directory:
        staged = Path(directory) / 'export'
        with staged.open('w') as stream:
            if isinstance(text, str):
                stream.write(text)
            else:
                stream.writelines(text)
        path.hardlink_to(staged)
