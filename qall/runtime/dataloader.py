# Copyright 2026 Scaleway
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""
Client-side validation helpers for dataloaders.

Dataloaders are **mounted by the daemon**, not by the task process: on task-run
creation the daemon creates an rclone-backed Docker volume per
``(workflow_run_id, dataloader_name)`` and mounts it at ``/<dst>`` inside the
task container, so task code simply reads ``Path("/<dst>")`` through the kernel.
No stdlib monkeypatching, no in-process bootstrap.

This module therefore only answers the question a *client* can answer before
anything is pushed: "is this source reachable with these credentials?" It is
used by the `qall dataloader add/update/validate` commands (through
:func:`qall.core.dataloader.validate_dataloader`) and by the pre-run pre-flight
(:func:`qall.core.dataloader.ensure_dataloaders_reachable`), so a broken source
fails before the daemon starts. Nothing here is imported by the task container
at runtime.
"""

from __future__ import annotations

import logging

from typing import Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


def __getattr__(name: str):
    # fsspec is only needed to build/probe a filesystem; keep it importable from
    # this module without loading it when the module itself is imported.
    if name == "fsspec":
        import fsspec

        globals()[name] = fsspec
        return fsspec
    if name == "DirFileSystem":
        from fsspec.implementations.dirfs import DirFileSystem

        globals()[name] = DirFileSystem
        return DirFileSystem
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _src_root_path(src: str) -> str:
    parsed = urlparse(src)
    if not parsed.netloc and parsed.path.startswith("/"):
        # Absolute local path (e.g. file:///my/local/storage): the underlying
        # LocalFileSystem uses absolute POSIX paths, so keep the leading slash.
        return parsed.path.rstrip("/")
    # Object-storage root: bucket/container + optional prefix (e.g. s3://my/storage/).
    return f"{parsed.netloc}{parsed.path}".strip("/")


def build_fs(src: str, secrets: Optional[dict] = None) -> fsspec.AbstractFileSystem:
    """
    Builds an ``fsspec`` filesystem for ``src``, rooted at the bucket/prefix so
    callers can never reach storage outside ``src``.
    """
    import fsspec
    from fsspec.implementations.dirfs import DirFileSystem

    parsed = urlparse(src)
    protocol = (parsed.scheme or "file").lower()
    fs = fsspec.filesystem(protocol, **(secrets or {}))
    root_path = _src_root_path(src)
    if root_path:
        fs = DirFileSystem(path=root_path, fs=fs)
    return fs


# Upper bound of a failure reason embedded in an error message: a backend can
# return a very verbose (multi-line) error, which must not wreck the CLI output.
_MAX_REASON_LENGTH = 300


def _probe_readable_object(fs: fsspec.AbstractFileSystem, entries: list[dict]) -> bool:
    """
    Proves *data-plane* access, not just listing: reads one byte of the first
    object found at the root of ``fs``.

    Listing alone is not enough. Object storages routinely answer a listing
    (``ListObjectsV2``) while denying object reads (``GetObject`` -> 403), and
    that denied read would only surface once a task tries to load the data --
    i.e. in the middle of a workflow run. Reading a single byte turns it into a
    pre-flight failure. A prefix holding no object yet (empty, or only
    sub-directories at the first level) is left to the listing alone: there is
    nothing to prove.

    Returns True when a read was performed, False when there was nothing to read.
    """
    for entry in entries:
        if entry.get("type") == "directory":
            continue
        try:
            fs.cat_file(entry["name"], start=0, end=1)
        except IsADirectoryError:
            # Defensive: a backend that does not tag its entries must not turn
            # a directory into a probe failure.
            continue
        return True

    return False


def describe_reachability(src: str, secrets: Optional[dict] = None) -> Optional[str]:
    """
    Returns ``None`` when ``src`` is reachable with ``secrets``, otherwise a
    short one-line reason explaining the failure.

    The probe lists the source root and, when an object is available there,
    reads one byte of it, so credentials that may list but not read the data are
    reported as unreachable. Never logs or returns credentials.
    """
    try:
        fs = build_fs(src, secrets)
        _probe_readable_object(fs, fs.ls("", detail=True))
        logger.info(f"Dataloader source {src} is reachable.")
        return None
    except Exception as e:
        reason = " ".join(str(e).split()) or e.__class__.__name__
        if len(reason) > _MAX_REASON_LENGTH:
            reason = reason[: _MAX_REASON_LENGTH - 3].rstrip() + "..."
        logger.warning(f"Dataloader source {src} is not reachable: {reason}")
        return reason


def check_reachable(src: str, secrets: Optional[dict] = None) -> bool:
    """
    Validates that ``src`` is reachable with ``secrets`` (used at dataloader
    creation/validation time, from the client side). Never logs credentials.

    Thin boolean wrapper around :func:`describe_reachability`, so this command
    and the pre-run pre-flight share the very same probe.
    """
    return describe_reachability(src, secrets) is None
