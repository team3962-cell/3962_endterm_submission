"""Where settings files are read from and written to.

Normally a settings, policy or address-book file is read from and written to disk. Once the app has
opened its encrypted settings vault (app/settings_vault.py), the vault registers itself here and every
file it holds is served from it instead: reads come from the decrypted copy in memory and writes go back
into the vault (re-encrypted on disk). The plain files on disk are then only the first-run template, so
editing them changes nothing.

Lives in core so the runner's loaders (runner/run.py) and the app (app/session.py) share it without the
lower layer importing the app.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Protocol


class FileProvider(Protocol):
    def holds(self, path: Path) -> bool: ...

    def read(self, path: Path) -> str: ...

    def write(self, path: Path, text: str) -> None: ...


_provider: Optional[FileProvider] = None


def set_provider(provider: Optional[FileProvider]) -> None:
    """Route settings files through ``provider`` (None: plain files on disk again)."""
    global _provider
    _provider = provider


def active_provider() -> Optional[FileProvider]:
    return _provider


def _norm(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def read_text(path: str | Path) -> str:
    p = _norm(path)
    if _provider is not None and _provider.holds(p):
        return _provider.read(p)
    return Path(path).expanduser().read_text(encoding="utf-8")


def write_text(path: str | Path, text: str) -> None:
    p = _norm(path)
    if _provider is not None and _provider.holds(p):
        _provider.write(p, text)
        return
    Path(path).expanduser().write_text(text, encoding="utf-8")


def exists(path: str | Path) -> bool:
    p = _norm(path)
    if _provider is not None and _provider.holds(p):
        return True
    return Path(path).expanduser().exists()
