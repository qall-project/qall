# Copyright 2026 Scaleway
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import logging
import shutil

from pathlib import Path

from qall.config.paths import TASK_RUNTIME_WORKDIR, host_volumes_root

logger = logging.getLogger(__name__)


UNIFIED_FS = TASK_RUNTIME_WORKDIR  # / "unifs"


def setup_unifs() -> Path:
    """
    Run this in the parent process before spawning the subprocess to setup shared directory.
    WARNING: IT IS NOT INTENDED TO BE RUN DIRECTLY ON HOST, ONLY INSIDE RUNTIME CONTAINER.
    """
    if not UNIFIED_FS.exists():
        logger.info(f"Creating unified FS root directory : {UNIFIED_FS}")
        UNIFIED_FS.mkdir(0o777, parents=True, exist_ok=True)
    return UNIFIED_FS


def cleanup_unifs() -> bool:
    """
    Run this in the runtime container to cleanup shared directory.
    WARNING: IT IS NOT INTENDED TO BE RUN DIRECTLY ON HOST, ONLY INSIDE RUNTIME CONTAINER.
    """
    if not UNIFIED_FS.is_dir():
        logger.warning(
            f"The given unifs path '{UNIFIED_FS}' is not a directory or does not exist. Cleanup canceled."
        )
        return False

    for item in UNIFIED_FS.iterdir():
        if item.is_file() or item.is_symlink():
            item.unlink()  # Remove files or symlinks
        elif item.is_dir():
            shutil.rmtree(item)  # Remove directories and their contents
    logger.info(f"Unifs ({UNIFIED_FS}) cleaned.")
    return True


def _is_safe_workflow_run_id(workflow_run_id: str) -> bool:
    """Whether an id can safely be used as a single path component.

    Mirrors ``validateWorkflowRunID`` in the daemon (``docker_runtime.go``):
    empty ids, ``.``/``..``, path separators and control characters are
    rejected so the run id cannot escape the shared unifs root.
    """
    if not workflow_run_id or workflow_run_id in (".", ".."):
        return False
    if "/" in workflow_run_id or "\\" in workflow_run_id:
        return False
    return not any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in workflow_run_id)


def cleanup_workflow_unifs(workflow_run_id: str) -> bool:
    """
    Remove the host directory backing one workflow run's shared filesystem.

    Host-side counterpart of :func:`cleanup_unifs`. The daemon bind-mounts
    ``<host_volumes_root>/unifs/<workflow_run_id>`` at ``/workdir`` in every task
    container of the run, so this deletes only that run's subdirectory; the
    shared ``unifs`` parent and other runs' subdirectories are left intact.

    Best-effort by design: files created inside the container are root-owned, so
    the in-container :func:`cleanup_unifs` empties the directory (as root) while
    the workflow runs. Here we only unlink the (usually empty) run directory
    from the client-owned, world-writable parent.
    """
    if not _is_safe_workflow_run_id(workflow_run_id):
        logger.warning(
            f"Refusing to clean up unifs for unsafe workflow run id {workflow_run_id!r}."
        )
        return False

    unifs_root = host_volumes_root().resolve() / "unifs"
    target = unifs_root / workflow_run_id

    # Defense in depth: a validated id is a single path component, so the
    # target must always be a direct child of the shared unifs root.
    if target.parent != unifs_root:
        logger.warning(
            f"Refusing to clean up unifs path {target} outside {unifs_root}."
        )
        return False

    if not unifs_root.is_dir():
        logger.warning(
            f"The shared unifs root '{unifs_root}' is not a directory or does not exist. Cleanup canceled."
        )
        return False

    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target, ignore_errors=True)
    else:
        logger.info(
            f"No unifs directory to clean up for workflow run {workflow_run_id}."
        )
        return False

    logger.info(
        f"Unifs directory for workflow run {workflow_run_id} cleaned ({target})."
    )
    return True
