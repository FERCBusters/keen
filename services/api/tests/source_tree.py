"""KEEN's own modules and the mosp modules it runs on, scanned as one tree.

Source contracts hold for every module KEEN runs, wherever it lives. A path
is named relative to its own package root, so ``security/regex.py`` names the
module whether it sits in ``app`` or in ``mosp``. Where KEEN and mosp each have
a module of one name (KEEN's permission catalogue beside mosp's resolver), the
mosp module is named with its package, ``mosp/security/permissions.py``, so
both are scanned however the two are installed.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import mosp

API = Path(__file__).resolve().parents[1]
ROOTS = (API / "app", Path(mosp.__file__).resolve().parent)


class SourceTree:
    def __init__(self, *parts: str) -> None:
        self.parts = parts

    def __truediv__(self, part: str) -> SourceTree | Path:
        parts = (*self.parts, part)
        for root in ROOTS:
            candidate = root.joinpath(*parts)
            if candidate.is_file():
                return candidate
        return SourceTree(*parts)

    def rglob(self, pattern: str) -> Iterator[Path]:
        for root in ROOTS:
            base = root.joinpath(*self.parts)
            if base.is_dir():
                yield from base.rglob(pattern)

    def is_dir(self) -> bool:
        return any(root.joinpath(*self.parts).is_dir() for root in ROOTS)


SOURCES = SourceTree()


def relative(path: Path) -> PurePosixPath:
    """``path`` named from its package root (``app`` or ``mosp``), and a mosp
    module that shares its name with one of KEEN's from ``mosp``."""
    app, *others = ROOTS
    if path.is_relative_to(app):
        return PurePosixPath(path.relative_to(app).as_posix())
    for root in others:
        if path.is_relative_to(root):
            name = PurePosixPath(path.relative_to(root).as_posix())
            if app.joinpath(*name.parts).is_file():
                return root.name / name
            return name
    raise ValueError(f"{path} is outside KEEN's sources")


def name_in(path: Path, root: SourceTree | Path) -> PurePosixPath:
    """``path`` named from ``root``: a package root for the source tree."""
    if isinstance(root, SourceTree):
        return relative(path)
    return PurePosixPath(path.relative_to(root).as_posix())
