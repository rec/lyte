"""Publish complete exports without replacing user files."""

from pathlib import Path
from tempfile import TemporaryDirectory


def publish_text(path: Path, text: str) -> None:
    with TemporaryDirectory(prefix='.lyte-export-', dir=path.parent) as directory:
        staged = Path(directory) / 'export'
        staged.write_text(text)
        path.hardlink_to(staged)
