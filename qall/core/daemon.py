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

import logging
import os

from typing import Optional, Union, Any
from pathlib import Path

from qall.object import Artifact, DaemonStatus, Daemon
from qall.daemon import get_daemon_manager
from qall.core.exceptions import (
    DataloaderError,
    DATALOADER_ERROR_REASONS,
    exception_for_reason,
)
from qall.config.paths import (
    DEFAULT_BLOCK_REGISTRY_PATH,
    DEFAULT_ARTIFACT_REGISTRY_PATH,
)

logger = logging.getLogger(__name__)


def __getattr__(name: str):
    # ``is_remote_src`` and ``TaskRunStatus`` used to be imported here eagerly;
    # resolve them on demand so this module does not pull the dataloader/object
    # or gRPC daemon-client stacks at import time.
    if name == "is_remote_src":
        from qall.core.dataloader import is_remote_src

        globals()[name] = is_remote_src
        return is_remote_src
    if name == "TaskRunStatus":
        from qall_daemon_client.v1.objects import TaskRunStatus

        globals()[name] = TaskRunStatus
        return TaskRunStatus
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _dataloader_error_from_rpc(exc: grpc.RpcError) -> DataloaderError:
    """
    Turns a daemon gRPC failure into a clean :class:`DataloaderError`.

    The daemon attaches a machine-readable ``google.rpc.ErrorInfo`` reason
    (``QALL_DATALOADER_*``) plus a user-facing hint to the status details. When
    the details cannot be decoded (older daemon, missing ``googleapis-common-
    protos``), the plain gRPC message — which already carries the actionable
    hint — is used instead.
    """
    message = exc.details() or str(exc)
    reason = None
    hint = None

    raw_details = dict(getattr(exc, "trailing_metadata", lambda: ())() or ()).get(
        "grpc-status-details-bin"
    )
    if raw_details:
        try:
            from google.rpc import error_details_pb2, status_pb2

            status = status_pb2.Status()
            status.ParseFromString(bytes(raw_details))
            for detail in status.details:
                if detail.Is(error_details_pb2.ErrorInfo.DESCRIPTOR):
                    info = error_details_pb2.ErrorInfo()
                    detail.Unpack(info)
                    if info.reason in DATALOADER_ERROR_REASONS:
                        reason = info.reason
                        hint = (info.metadata or {}).get("hint") or hint
                        break
        except Exception:  # pragma: no cover - best-effort decoding
            pass

    if reason is None:
        # Fall back to any dataloader reason carried in the message itself.
        for candidate in DATALOADER_ERROR_REASONS:
            if candidate in message:
                reason = candidate
                break

    error = exception_for_reason(reason, message, hint)
    logger.debug(f"Translated daemon dataloader failure ({reason}): {message}")
    return error


def ensure_remote_dataloader_support(dataloaders: Optional[list]) -> None:
    """
    Pre-flight the host requirements of every *remote* dataloader referenced by
    the run, before any container is started.

    Only remote sources (``s3://``, ``gs://``, ...) need ``fuse`` and the
    ``rclone`` Docker volume plugin; ``file://`` dataloaders are plain bind
    mounts. Checks are side-effect free: a missing dependency raises a clean
    :class:`DataloaderDependencyError` pointing at ``qall dataloader setup``.
    """
    from qall.core.dataloader import is_remote_src

    remote = [
        entry
        for entry in (dataloaders or [])
        if is_remote_src((entry or {}).get("src", ""))
    ]
    if not remote:
        return

    from qall.daemon.dependencies import ensure_dataloader_dependencies

    names = ", ".join(sorted({entry.get("name", "?") for entry in remote}))
    logger.info(f"Checking host dependencies for dataloader(s): {names}")
    ensure_dataloader_dependencies()


def _resolve_input_artifact_hash(
    client,
    input_artifact: Optional[Union[str, dict, bytes, Artifact]] = None,
) -> Optional[str]:
    """
    Resolves an input artifact (hash string, Artifact object, args/kwargs dict,
    or raw serialized bytes) into a stored artifact hash in the daemon.
    """
    if input_artifact is None:
        return None
    if isinstance(input_artifact, str):
        return input_artifact
    if isinstance(input_artifact, Artifact):
        return input_artifact.hash
    if isinstance(input_artifact, dict):
        import cloudpickle

        payload = cloudpickle.dumps(input_artifact)
        return client.create_artifact(
            payload=payload,
        ).hash
    if isinstance(input_artifact, bytes):
        return client.create_artifact(
            payload=input_artifact,
        ).hash

    raise TypeError(
        f"Unsupported input_artifact type '{type(input_artifact).__name__}'. "
        "Expected str (hash), Artifact, dict, or bytes."
    )


def _format_task_failure(
    task_hash: str,
    task_run_id: str,
    stdout: str,
    stderr: str,
) -> str:
    """
    Build a clearly formatted failure report for a failing task, including the
    task's stdout and stderr captured from its container.
    """
    header = f"Task {task_hash} (run {task_run_id}) failed."

    lines = [header, "=" * 40]

    lines.append("[stdout]")
    lines.append(stdout.rstrip("\n") if stdout else "(empty)")

    lines.append("")
    lines.append("[stderr]")
    lines.append(stderr.rstrip("\n") if stderr else "(empty)")

    return "\n".join(lines)


def start_daemon(
    port: int = 50053,
    block_registry_path: Optional[str | Path] = None,
    artifact_registry_path: Optional[str | Path] = None,
    backend: Optional[str] = None,
    follow_logs: bool = False,
    **manager_kwargs,
):
    """
    Start a local Qall daemon (Docker or systemd backend) and return once it is
    healthy.

    This never follows the daemon logs: both backends' ``logs()`` are *follow*
    streams that only end when the daemon stops, so consuming them here would
    block every caller (e.g. the ``qall run --local`` auto-start path) forever.
    Log following is opt-in through :func:`follow_daemon_logs`, used by
    ``qall daemon start``.
    """
    block_registry_path = block_registry_path or DEFAULT_BLOCK_REGISTRY_PATH
    artifact_registry_path = artifact_registry_path or DEFAULT_ARTIFACT_REGISTRY_PATH

    block_path = Path(block_registry_path).resolve()
    artifact_path = Path(artifact_registry_path).resolve()

    block_path.mkdir(parents=True, exist_ok=True)
    artifact_path.mkdir(parents=True, exist_ok=True)

    daemon_mgr = get_daemon_manager(
        backend=backend,
        grpc_port=port,
        host_block_registry_path=str(block_path),
        host_artifact_registry_path=str(artifact_path),
        **manager_kwargs,
    )

    if daemon_mgr.service_info():
        raise RuntimeError(f"Daemon already running locally on port {port}")

    daemon_mgr.start()

    logger.info(f"Daemon started on port {port}")


def follow_daemon_logs(
    port: int = 50053,
    backend: Optional[str] = None,
    **manager_kwargs,
):
    """
    Stream the log lines of an already running local daemon.

    This is a blocking call: the stream ends when the daemon stops (or the
    caller interrupts it). Only ``qall daemon start`` uses it, to let the user
    watch the daemon it just launched; programmatic callers must not, or they
    would hang forever (see :func:`start_daemon`).
    """
    daemon_mgr = get_daemon_manager(
        backend=backend,
        grpc_port=port,
        **manager_kwargs,
    )

    # The Docker manager must attach to its container before it can stream
    # anything; the systemd manager checks the unit state itself in logs().
    if not daemon_mgr.is_running():
        logger.warning("No running daemon to stream logs from.")
        return

    logs = daemon_mgr.logs()
    if logs is None:
        return

    for line in logs:
        logger.info(line.rstrip())


def apply_resource_assignments(
    resource_assignments: dict,
    backend: Optional[str] = None,
    **manager_kwargs,
):
    try:
        daemon_mgr = get_daemon_manager(backend=backend, **manager_kwargs)

        daemon_mgr.register_resource_assignments(resource_assignments)

    except Exception as e:
        logger.error(f"Could not connect to local daemon.")
        logger.error(f"Reason: {e}")
        return


def stop_daemon(port: int = 50053, backend: Optional[str] = None, **manager_kwargs):
    """
    Stops an already running local Qall daemon.
    """

    try:
        daemon_mgr = get_daemon_manager(
            backend=backend, grpc_port=port, **manager_kwargs
        )

        if not daemon_mgr.is_running():
            logger.warning("No running daemon to stop.")
            return

        daemon_mgr.stop()
        logger.info(f"Daemon stopped")

    except Exception as e:
        logger.error(f"Could not stop local daemon.")
        logger.error(f"Reason: {e}")


def restart_daemon(
    port: int = 50053,
    backend: Optional[str] = None,
    **manager_kwargs,
):
    """
    Restarts an already running local Qall daemon.
    """

    try:
        daemon_mgr = get_daemon_manager(
            backend=backend, grpc_port=port, **manager_kwargs
        )
        if not daemon_mgr.is_running():
            raise RuntimeError("No active daemon container running.")

        logger.info("Restarting daemon...")
        daemon_mgr.stop()
        logger.info("Daemon stopped...")
        daemon_mgr.start()
        logger.info(f"Daemon restarted on port {port}.")

    except Exception as e:
        logger.error(f"Could not restart local daemon.")
        logger.error(f"Daemon address: localhost:{port}")
        logger.error(f"Reason: {e}")


def get_daemon_status(
    daemon_address: Optional[str] = None,
    block_registry: Optional[str] = None,
    artifact_registry: Optional[str] = None,
    backend: Optional[str] = None,
    **manager_kwargs,
) -> Daemon:
    """
    Retrieve the status of a daemon instance.
    """
    block_registry = block_registry or DEFAULT_BLOCK_REGISTRY_PATH
    artifact_registry = artifact_registry or DEFAULT_ARTIFACT_REGISTRY_PATH

    daemon_address = daemon_address or os.getenv(
        "QALL_DAEMON_ADDRESS", "127.0.0.1:50053"
    )
    port = int(daemon_address.split(":")[-1])
    is_local = daemon_address.startswith(("localhost", "127.0.0.1"))
    daemon_mgr = None

    if not is_local:
        logger.warning("Remote daemon execution is not supported yet.")
        return Daemon(status=DaemonStatus.UNKNOWN_STATUS)

    block_registry = Path(block_registry).resolve()
    artifact_registry = Path(artifact_registry).resolve()

    try:
        daemon_mgr = get_daemon_manager(
            backend=backend,
            grpc_port=port,
            host_block_registry_path=str(block_registry),
            host_artifact_registry_path=str(artifact_registry),
            **manager_kwargs,
        )

        if daemon_mgr.service_info():
            return Daemon(status=DaemonStatus.RUNNING)
        else:
            return Daemon(status=DaemonStatus.STOPPED)
    except Exception as e:
        logger.error(f"Error while checking daemon status: {e}")
        return Daemon(status=DaemonStatus.ERROR)


def push_artifact(
    data: Any,
    daemon_address: Optional[str] = None,
    block_registry: Optional[str] = None,
    artifact_registry: Optional[str] = None,
    backend: Optional[str] = None,
    task_run_id: Optional[str] = None,
    **manager_kwargs,
) -> str:
    """
    Push an artifact to the local daemon.
    """
    daemon_address = daemon_address or os.getenv(
        "QALL_DAEMON_ADDRESS", "127.0.0.1:50053"
    )
    port = int(daemon_address.split(":")[-1])
    is_local = daemon_address.startswith(("localhost", "127.0.0.1"))

    if not is_local:
        raise RuntimeError(
            "Remote daemon execution is not supported yet. Please use a local daemon."
        )

    block_registry = block_registry or str(DEFAULT_BLOCK_REGISTRY_PATH)
    artifact_registry = artifact_registry or str(DEFAULT_ARTIFACT_REGISTRY_PATH)

    block_registry = Path(block_registry).resolve()
    artifact_registry = Path(artifact_registry).resolve()

    daemon_mgr = get_daemon_manager(
        backend=backend,
        grpc_port=port,
        host_block_registry_path=str(block_registry),
        host_artifact_registry_path=str(artifact_registry),
        **manager_kwargs,
    )
    daemon_mgr.ensure_running()

    with daemon_mgr.client as client:
        import cloudpickle

        artifact = client.create_artifact(
            payload=cloudpickle.dumps(data), task_run_id=task_run_id
        )

        return artifact.hash


def run_task(
    task_hash: str,
    workflow_run_id: str,
    input_artifact_hash: Optional[str] = None,
    daemon_address: Optional[str] = None,
    block_registry: Optional[str] = None,
    artifact_registry: Optional[str] = None,
    provider_credentials: Optional[ProviderCredentials] = None,
    dataloaders: Optional[list] = None,
    timeout: int = 300,
    backend: Optional[str] = None,
    **manager_kwargs,
) -> list[Artifact]:
    """
    Orders a local Daemon instance to start and execute a given task.

    Args:
        workflow_run_id: Identifier of the workflow run this task belongs to.
            It is mandatory: the daemon scopes the task's shared filesystem
            (/workdir) per workflow run and rejects requests that omit it.
        dataloaders: Flat list of ``{task_hash, name, src, dst, credentials}``
            dicts covering the whole DAG. The daemon indexes them per
            ``workflow_run_id``, creates one ``rclone`` Docker volume per
            ``(workflow_run_id, dataloader_name)`` and mounts each task's own
            entries at ``/<dst>`` in its container. Remote dataloaders require
            the host ``fuse`` + ``rclone`` volume plugin, which is pre-flighted
            here before the daemon is contacted.
    """
    if not workflow_run_id:
        raise ValueError(
            "workflow_run_id is required: the daemon scopes each task's "
            "shared filesystem (/workdir) per workflow run, so a run "
            "identifier must be provided."
        )
    block_registry = block_registry or str(DEFAULT_BLOCK_REGISTRY_PATH)
    artifact_registry = artifact_registry or str(DEFAULT_ARTIFACT_REGISTRY_PATH)

    daemon_address = daemon_address or os.getenv(
        "QALL_DAEMON_ADDRESS", "127.0.0.1:50053"
    )
    port = int(daemon_address.split(":")[-1])
    is_local = daemon_address.startswith(("localhost", "127.0.0.1"))
    daemon_mgr = None

    import grpc

    from qall_daemon_client.v1.objects import DataloaderEntry
    from qall.object import TaskRunStatus
    from qall.provider import get_provider_login_credentials

    if not is_local:
        raise RuntimeError(
            "Remote daemon execution is not supported yet. Please use a local daemon."
        )

    # Host prerequisites first: fail cleanly before starting the daemon or
    # creating any container (fuse + the rclone Docker volume plugin are only
    # needed by remote dataloaders; file:// mounts are plain bind mounts).
    ensure_remote_dataloader_support(dataloaders)

    # Start a local daemon instance if we cannot reach a running one locally.
    if is_local:
        logger.info(f"Contacting local daemon on port {port}...")
        block_registry = Path(block_registry).resolve()
        artifact_registry = Path(artifact_registry).resolve()

        daemon_mgr = get_daemon_manager(
            backend=backend,
            grpc_port=port,
            host_block_registry_path=str(block_registry),
            host_artifact_registry_path=str(artifact_registry),
            **manager_kwargs,
        )
        daemon_mgr.ensure_running()

        logger.info(f"Daemon ready at {daemon_address}")

    # Contact daemon to execute given task
    with daemon_mgr.client as client:

        logger.info(f"Task hash: {task_hash}")
        logger.info(f"Workflow run id: {workflow_run_id}")
        logger.info(f"Input artifact hash: {input_artifact_hash}")
        logger.info(f"Requesting daemon to execute task at {daemon_address}...")

        info = client.get_service_info()
        logger.info(f"Connected to daemon: {info.name} {info.version}")

        provider_credentials = provider_credentials or get_provider_login_credentials()

        try:
            task_run = client.create_task_run(
                task_hash=task_hash,
                workflow_run_id=workflow_run_id,
                artifact_hash=input_artifact_hash,
                provider_credentials=(
                    provider_credentials.credentials if provider_credentials else None
                ),
                dataloaders=[DataloaderEntry(**entry) for entry in (dataloaders or [])],
            )
        except grpc.RpcError as e:
            # Dataloader volume creation/mounting is the synchronous part of
            # the request: surface the daemon's structured error as a clean,
            # typed exception instead of a raw gRPC traceback.
            if dataloaders and e.code() in (
                grpc.StatusCode.FAILED_PRECONDITION,
                grpc.StatusCode.UNAVAILABLE,
                grpc.StatusCode.INTERNAL,
            ):
                raise _dataloader_error_from_rpc(e) from e
            raise

        logger.info(f"Task run created: {task_run.id}")
        logger.info(f"Waiting for task completion with timeout {timeout}...")

        task_run = client.wait_for_task_run(
            task_run_id=task_run.id,
            timeout=timeout,
            poll_interval=5,
        )

        if task_run.status == TaskRunStatus.DONE:
            return client.list_artifacts(task_run_id=task_run.id)
        elif task_run.status == TaskRunStatus.ERROR:
            stdout, stderr = daemon_mgr.task_logs(task_run.id)
            logger.error(_format_task_failure(task_hash, task_run.id, stdout, stderr))
            raise RuntimeError(f"Task failed with status: {task_run.status.name}")
        else:
            raise RuntimeError(
                f"Task ended with unexpected status: {task_run.status.name}"
            )

    # Intentionally leave the daemon running after the task: subsequent
    # task runs reuse it, and only an explicit stop_daemon() /
    # `qall daemon stop` stops it.
