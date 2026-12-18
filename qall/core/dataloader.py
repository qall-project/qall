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
from __future__ import annotations

import dataclasses
import logging
import re

from pathlib import Path
from typing import TYPE_CHECKING, Optional
from urllib.parse import urlparse

from qall.object import Dataloader
from qall.core.exceptions import DataloaderUnreachableError
from qall.config.dataloader import (
    ensure_config,
    load_config,
    save_config,
    store_secrets,
    delete_secrets,
    obfuscate_creds,
    resolve_secrets,
    is_secret_key,
)
from qall.runtime.dataloader import check_reachable, describe_reachability

if TYPE_CHECKING:
    from qall.daemon.dependencies import DependencyReport

logger = logging.getLogger(__name__)

### Dataloader value helpers ###

_MASK = "****"

# Reasonable functional identifier (mirrors POSIX file-name constraints).
_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")


def validate_dataloader_name(name: str) -> None:
    """Rejects a dataloader name that is not a safe functional identifier."""
    if not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid dataloader name {name!r}: must match {_NAME_RE.pattern!r}."
        )


def redact_dataloader(dataloader: Dataloader) -> Dataloader:
    """Returns a copy whose sensitive credentials are masked for display."""
    return dataclasses.replace(
        dataloader,
        creds={
            k: _MASK if is_secret_key(k) else v for k, v in dataloader.creds.items()
        },
    )


# Interactive credential prompt table, keyed by the ``fsspec`` protocol (scheme)
# of the dataloader ``src``. Each field mirrors the provider-login shape:
# ``{"name", "prompt", "hide_input"}`` where ``name`` is the fsspec-native
# credential key. Unknown schemes and local files need no credentials, so they
# map to an empty table (automation must pass flags for those backends).
_CREDENTIAL_FIELD_PROTOCOLS = {
    "s3": [
        {"name": "key", "prompt": "Access key", "hide_input": False},
        {"name": "secret", "prompt": "Secret key", "hide_input": True},
        {
            "name": "endpoint_url",
            "prompt": "Endpoint URL (optional)",
            "hide_input": False,
        },
    ],
    "s3a": [
        {"name": "key", "prompt": "Access key", "hide_input": False},
        {"name": "secret", "prompt": "Secret key", "hide_input": True},
        {
            "name": "endpoint_url",
            "prompt": "Endpoint URL (optional)",
            "hide_input": False,
        },
    ],
    "s3n": [
        {"name": "key", "prompt": "Access key", "hide_input": False},
        {"name": "secret", "prompt": "Secret key", "hide_input": True},
        {
            "name": "endpoint_url",
            "prompt": "Endpoint URL (optional)",
            "hide_input": False,
        },
    ],
}


def credential_fields_for_protocol(protocol: str) -> list[dict]:
    """
    Returns the interactive credential prompt fields for an object-storage
    protocol (URL scheme), mirroring the provider-login shape
    ``[{name, prompt, hide_input}, ...]``.

    Only protocols with a known prompt table are listed; ``file://`` and any
    unknown scheme return ``[]`` (no prompts, credentials via flags only).
    """
    return list(_CREDENTIAL_FIELD_PROTOCOLS.get((protocol or "").lower(), []))


### Mount-point normalisation (mirrored by the daemon) ###


def normalize_dst(dst: str) -> str:
    """
    Normalises a dataloader mount point into a safe *relative* path.

    ``"./my_data/"``, ``"my_data"`` and ``"/my_data/"`` are equivalent, and the
    daemon mounts the result at ``/<normalised>`` inside the task container
    (``dst="my_bucket"`` -> ``/my_bucket``). Empty targets, absolute-only
    targets (``"/"``) and ``..`` traversal are rejected.

    This is the single source of truth on the SDK side; the daemon implements
    the exact same rule in ``normalizeDst`` (Go) because it builds the mount
    target itself. Keep both in sync.
    """
    if dst is None or not str(dst).strip():
        raise ValueError("dataloader dst must not be empty.")
    norm = str(dst).replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.strip("/")
    if not norm:
        raise ValueError(
            f"dataloader dst {dst!r} must point to a sub-directory, not the root."
        )
    parts = norm.split("/")
    if ".." in parts:
        raise ValueError(
            f"dataloader dst {dst!r} must not contain '..' path traversal."
        )
    norm = "/".join(p for p in parts if p not in ("", "."))
    if not norm:
        raise ValueError(f"dataloader dst {dst!r} normalized to an empty mount point.")
    return norm


def is_remote_src(src: str) -> bool:
    """
    Returns True when ``src`` targets a *remote* object storage (``s3://``,
    ``gs://``, ``az://``, ...), i.e. when binding it needs a kernel mount
    (rclone/FUSE) rather than a plain host bind mount.

    ``file://`` and bare local paths are not remote: the daemon bind-mounts them
    read-only without any host dependency.
    """
    scheme = (urlparse(src or "").scheme or "").lower()
    return bool(scheme) and scheme != "file"


def init_dataloader_config() -> Path:
    """Transparently bootstraps the global config file (no-op if it exists)."""
    return ensure_config("global")


def add_dataloader(
    name: str,
    src: str,
    dst: str,
    creds: Optional[dict] = None,
    validate: bool = True,
    scope: str = "global",
) -> Dataloader:
    """Creates, validates and persists a new dataloader."""
    validate_dataloader_name(name)
    creds = creds or {}

    if not src:
        raise ValueError("dataloader 'src' is required.")
    # The daemon mounts the normalised, relative form at "/<dst>". Store it so
    # every consumer (CLI, daemon spec resolution) agrees on the same target.
    dst = normalize_dst(dst)

    if validate and not check_reachable(src, creds):
        raise ValueError(
            f"Source {src!r} is not reachable with the provided credentials."
        )

    ensure_config(scope)
    config = load_config(scope)
    if name in config["dataloaders"]:
        raise ValueError(
            f"A dataloader named {name!r} already exists in the {scope} config."
        )
    if scope == "local" and name in load_config("global")["dataloaders"]:
        logger.info(
            f"Dataloader {name!r} also exists in the global config; the local "
            "entry will shadow it for this project."
        )

    store_secrets(scope, name, creds)
    config["dataloaders"][name] = {
        "src": src,
        "dst": dst,
        "creds": obfuscate_creds(scope, name, creds),
    }
    save_config(config, scope)

    logger.info(f"Added dataloader {name!r} ({src} -> {dst}) [{scope}].")
    return Dataloader(
        name=name,
        src=src,
        dst=dst,
        creds=config["dataloaders"][name]["creds"],
        scope=scope,
    )


def update_dataloader(
    name: str,
    src: Optional[str] = None,
    dst: Optional[str] = None,
    creds: Optional[dict] = None,
    validate: bool = True,
    scope: Optional[str] = None,
) -> Dataloader:
    """
    Updates an existing dataloader (only provided fields are changed).

    ``scope=None`` targets the effective dataloader (local first, then global).
    When ``creds`` is provided it is merged over the currently resolved
    plaintext values, so credential keys simply omitted (e.g. an empty prompt
    answer) keep their stored value.
    """
    current = get_dataloader(name)
    if current is None:
        raise ValueError(f"No dataloader named {name!r} found.")

    effective_scope = scope if scope is not None else current.scope
    if scope is not None and scope != current.scope:
        raise ValueError(f"No dataloader named {name!r} found in the {scope} config.")

    new_src = src if src is not None else current.src
    new_dst = normalize_dst(dst if dst is not None else current.dst)

    if creds is not None:
        # Merge the explicitly-provided plaintext over the currently resolved
        # values so prompts left empty keep the stored credential.
        stored_plain = resolve_secrets(current)
        merged_plain = {
            **stored_plain,
            **{k: v for k, v in creds.items() if v != ""},
        }
        if validate and not check_reachable(new_src, merged_plain):
            raise ValueError(
                f"Source {new_src!r} is not reachable with the provided credentials."
            )
        store_secrets(effective_scope, name, merged_plain)
        new_creds = obfuscate_creds(effective_scope, name, merged_plain)
    else:
        new_creds = current.creds
        if (
            validate
            and src is not None
            and not check_reachable(new_src, resolve_secrets(current))
        ):
            raise ValueError(
                f"Source {new_src!r} is not reachable with the provided credentials."
            )

    config = load_config(effective_scope)
    config["dataloaders"][name] = {
        "src": new_src,
        "dst": new_dst,
        "creds": new_creds,
    }
    save_config(config, effective_scope)

    logger.info(f"Updated dataloader {name!r} [{effective_scope}].")
    return Dataloader(
        name=name,
        src=new_src,
        dst=new_dst,
        creds=new_creds,
        scope=effective_scope,
    )


def remove_dataloader(name: str, scope: Optional[str] = None) -> bool:
    """
    Removes a dataloader (config entry + keyring secrets).

    ``scope=None`` removes the effective dataloader (local first, then global).
    """
    current = get_dataloader(name)
    if current is None:
        return False
    effective_scope = scope if scope is not None else current.scope
    if scope is not None and scope != current.scope:
        return False

    config = load_config(effective_scope)
    if name not in config["dataloaders"]:
        return False
    del config["dataloaders"][name]
    save_config(config, effective_scope)
    delete_secrets(effective_scope, name)
    logger.info(f"Removed dataloader {name!r} [{effective_scope}].")
    return True


def list_dataloaders() -> list[Dataloader]:
    """
    Returns every defined dataloader (obfuscated creds) across scopes, with
    local entries shadowing global ones of the same name.
    """
    merged: dict[str, Dataloader] = {}
    for scope in ("global", "local"):
        config = load_config(scope)
        for name, entry in config["dataloaders"].items():
            merged[name] = Dataloader(
                name=name,
                src=entry["src"],
                dst=entry["dst"],
                creds=entry.get("creds", {}),
                scope=scope,
            )
    return list(merged.values())


def get_dataloader(name: str) -> Optional[Dataloader]:
    """Returns a single dataloader (local first, then global) or ``None``."""
    for dl in list_dataloaders():
        if dl.name == name:
            return dl
    return None


def get_dataloaders_for_names(names: list[str]) -> list[Dataloader]:
    """Resolves dataloader names referenced by a task into their DTOs."""
    by_name = {dl.name: dl for dl in list_dataloaders()}
    resolved = []
    for name in names:
        dl = by_name.get(name)
        if dl is None:
            raise ValueError(
                f"Task references dataloader {name!r} but no such dataloader is "
                "defined (see `qall dataloader add`)."
            )
        resolved.append(dl)
    return resolved


def validate_dataloader(name: str) -> bool:
    """Re-checks reachability of a dataloader with its resolved secrets."""
    dl = get_dataloader(name)
    if dl is None:
        raise ValueError(f"No dataloader named {name!r} found.")
    return check_reachable(dl.src, resolve_secrets(dl))


def ensure_dataloaders_reachable(dataloaders: Optional[list[dict]]) -> None:
    """
    Pre-flights the reachability of every dataloader referenced by a run,
    *before* any container is started: the same probe as ``qall dataloader
    validate`` (list the source root, then read one byte of an object when one
    is available).

    ``dataloaders`` is the flat ``[{task_hash, name, src, dst, credentials}]``
    list produced by :func:`resolve_dataloaders_by_task`. Its credentials are
    already resolved from the keyring, so nothing is re-read here and a name is
    probed at most once, however many tasks reference it.

    Raises :class:`DataloaderUnreachableError` listing *every* unreachable
    dataloader, so they can all be fixed in one pass instead of one run at a
    time. An empty (or missing) list is a no-op: workflows without dataloaders
    pay no network round-trip.
    """
    # Deduplicate on the functional identifier: one probe per dataloader.
    unique: dict[str, dict] = {}
    for entry in dataloaders or []:
        entry = entry or {}
        key = str(entry.get("name") or entry.get("src") or "?")
        unique.setdefault(key, entry)

    if not unique:
        return

    logger.info(f"Checking dataloader reachability: {', '.join(sorted(unique))}")

    failures: list[tuple[str, str, str]] = []
    for name, entry in unique.items():
        src = entry.get("src", "")
        reason = describe_reachability(src, entry.get("credentials") or {})
        if reason is not None:
            failures.append((name, src, reason))

    if not failures:
        return

    details = "\n".join(
        f"  - {name!r} ({src}): {reason}" for name, src, reason in failures
    )
    raise DataloaderUnreachableError(
        f"Dataloader pre-flight failed for {len(failures)} dataloader(s):\n{details}",
        hint=(
            "run `qall dataloader validate <name>` to retry and "
            "`qall dataloader update <name>` to fix its source or credentials, "
            "or skip this pre-flight with `qall run --skip-dataloader-check`."
        ),
    )


### Dataloader host dependencies (thin daemon-layer wrappers) ###


def check_dataloader_host_dependencies() -> "DependencyReport":
    """
    Inspects the host prerequisites needed to mount dataloaders (Docker, FUSE
    and the rclone Docker volume plugin) without changing anything.

    Delegates to :mod:`qall.daemon.dependencies`, imported lazily so this module
    stays importable without the Docker SDK.
    """
    from qall.daemon.dependencies import check_dataloader_dependencies

    return check_dataloader_dependencies()


def setup_dataloader_host_dependencies(
    check_only: bool = False,
    assume_yes: bool = False,
    dry_run: bool = False,
) -> "DependencyReport":
    """
    Checks the dataloader host dependencies and, unless ``check_only`` is set,
    installs the fixable ones (FUSE package, rclone Docker volume plugin).

    Installation is privileged and therefore requires ``assume_yes=True``.
    ``dry_run`` reports the commands that would run without executing them.
    Returns the final report after the optional installation.
    """
    from qall.daemon.dependencies import (
        check_dataloader_dependencies,
        install_dataloader_dependencies,
    )

    report = check_dataloader_dependencies()
    if check_only:
        return report

    install_dataloader_dependencies(
        report=report, assume_yes=assume_yes, dry_run=dry_run
    )
    return check_dataloader_dependencies()


### Dataloader resolution for daemon task execution ###


def resolve_dataloader_specs(names: list[str]) -> dict:
    """
    Resolves dataloader names into the persisted mount-file layout
    ``{name: {"src": ..., "dst": ..., "creds": {resolved}}}`` with every
    keyring placeholder replaced by its plaintext. Raises ``ValueError`` when a
    referenced dataloader is not defined.
    """
    by_name = {dl.name: dl for dl in list_dataloaders()}
    specs: dict = {}
    for name in names:
        dl = by_name.get(name)
        if dl is None:
            raise ValueError(
                f"Task references dataloader {name!r} but no such dataloader is "
                "defined (see `qall dataloader add`)."
            )
        specs[name] = {
            "src": dl.src,
            "dst": dl.dst,
            "creds": resolve_secrets(dl),
        }
    return specs


def resolve_dataloaders_by_task(dag) -> list[dict]:
    """
    Resolves every dataloader referenced by a pushed workflow DAG into the flat
    list sent to the daemon on the run's root CreateTaskRunRequest:
    ``[{task_hash, name, src, dst, credentials}]``. ``credentials`` hold the
    plaintext resolved from the host keyring; the daemon creates one
    rclone-backed volume per ``(workflow_run_id, dataloader_name)`` and mounts
    each task's own entries at ``/<dst>`` in its container. Tasks that reference
    no dataloader contribute no entries. Raises ``ValueError`` when a referenced
    dataloader is not defined.
    """
    entries: list[dict] = []
    for node in dag.nodes:
        names = node.metadata.dataloaders
        if not names:
            continue
        for name, spec in resolve_dataloader_specs(names).items():
            entries.append(
                {
                    "task_hash": node.hash,
                    "name": name,
                    "src": spec["src"],
                    "dst": spec["dst"],
                    "credentials": spec["creds"],
                }
            )
    return entries
