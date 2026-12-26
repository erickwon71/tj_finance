"""Where the source file of a filing is, and whether the storage that holds it is reachable.

A missing file and an unplugged volume used to look the same (`Path.exists()` is False for both):
- the machine pass stored the verdict `no_source`, which nothing re-checks until the next reload
  (2026-12-26: 77 of 80 sampled report `no_source` filings opened fine);
- `batch reload` ended the filing as `failed`, which is never retried (2026-12-21: 36,598 filings).
Here a file that is missing while its storage is down raises SourceUnavailable instead: the caller
records nothing and the work is taken up again later.
"""
from __future__ import annotations

import os
from pathlib import Path

RAW_REPORT = "/Users/taejin/Project/tj_finance/raw_report"      # symlink to the NAS


class SourceUnavailable(OSError):
    """The storage holding the source files is not reachable (NAS / SD card not mounted)."""


def _root_of(file_path: str) -> str | None:
    """The storage root a path depends on; None for a plain local path (tests, temp files)."""
    if file_path.startswith(RAW_REPORT + "/"):
        return RAW_REPORT
    parts = Path(file_path).parts
    if len(parts) > 2 and parts[1] == "Volumes":
        return str(Path(*parts[:3]))
    return None


def store_available(root: str = RAW_REPORT) -> bool:
    """True when the root can be listed and is not empty (an unmounted mount point is empty/absent)."""
    try:
        with os.scandir(root) as it:
            return next(it, None) is not None
    except OSError:
        return False


def require_store(file_path: str) -> None:
    """Raise SourceUnavailable when the storage of `file_path` is down."""
    root = _root_of(file_path)
    if root is not None and not store_available(root):
        raise SourceUnavailable(f"원문 저장소에 접근할 수 없다: {root}")


def resolve(file_path: str) -> str | None:
    """Readable path of a stored file_path: the SD mirror when it has the file, else the NAS in its
    on-disk spelling. None = the storage is up and the file is really not there."""
    from fin2.verification.ops import _sd_path
    path = _sd_path(file_path)
    if Path(path).exists():
        return path
    require_store(file_path)
    return None
