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

import datetime
import logging
import uuid

from typing import Optional

from qall.object import (
    WorkflowRun,
    WorkflowRunStatus,
    DaemonStatus,
    WorkflowPlan,
    ExecutionMode,
)
from qall.runtime.unifs import cleanup_workflow_unifs
from qall.registry import BlockRegistry, RegistryCredentials
from qall.provider import (
    WorkflowProviderClient,
    ProviderCredentials,
    get_provider_login_credentials,
)
from qall.core.daemon import (
    get_daemon_status,
    run_task,
    start_daemon,
    stop_daemon,
    apply_resource_assignments,
    ensure_remote_dataloader_support,
)
from qall.core.dataloader import (
    ensure_dataloaders_reachable,
    resolve_dataloaders_by_task,
)

logger = logging.getLogger(__name__)


def _artifact_show_hints(artifacts) -> str:
    """Copy-paste ``qall artifact show <hash>`` hints for each generated artifact.

    Each hint lets the user launch the CLI command that deserializes and prints
    the matching local artifact, optionally annotated with the producing task.
    Artifacts without a usable content hash are skipped.
    """
    hints = ["To show an artifact, run the following command(s):"] if artifacts else []
    for artifact in artifacts or []:
        artifact_hash = getattr(artifact, "hash", None)
        if not artifact_hash:
            continue

        hint = f"\n\t-> 'qall artifact show {artifact_hash}'"
        hints.append(hint)

    return "".join(hints)


def create_workflow_run(
    workflow_plan: WorkflowPlan,
    run_input_artifact_hash: Optional[str] = None,
    registry_client: Optional[BlockRegistry] = None,
    registry_credentials: Optional[RegistryCredentials] = None,
    provider_client: Optional[WorkflowProviderClient] = None,
    provider_credentials: Optional[ProviderCredentials] = None,
    auto_start_daemon: bool = False,
    check_dataloaders: bool = True,
) -> tuple[WorkflowRun, Optional[list]]:
    """
    Executes a resolved :class:`WorkflowPlan` through the local daemon.

    The plan already carries the workflow tag and the per-task resource
    assignments (see :func:`qall.core.workflow.plan_workflow`); this function
    resolves the workflow DAG from the registry, provisions its dataloaders and
    runs the entrypoint task, returning the run record and the produced
    artifacts.

    ``check_dataloaders`` toggles the pre-run reachability pre-flight of the
    workflow's dataloaders (see
    :func:`qall.core.dataloader.ensure_dataloaders_reachable`).
    """
    registry = registry_client or BlockRegistry(read_only=True)
    dag = registry.get_workflow_dag(workflow_plan.tag)

    provider_credentials = provider_credentials or get_provider_login_credentials()

    execution_mode = workflow_plan.execution_mode

    if execution_mode is ExecutionMode.unknown:
        raise RuntimeError("Cannot run if unknown execution mode.")

    must_run_locally = execution_mode in [
        ExecutionMode.local,
        ExecutionMode.classical_local_quantum_remote,
    ]
    must_be_logged = execution_mode in [
        ExecutionMode.remote,
        ExecutionMode.classical_local_quantum_remote,
    ]

    if must_be_logged and not provider_credentials:
        raise RuntimeError(
            "You must be logged in to execute workflows remotely. "
            "Run `qall login <provider>` or use `--local`."
        )

    if not must_run_locally:
        raise NotImplementedError("remote workflow run not implemented yet")

    daemon_status = get_daemon_status()
    daemon_is_already_running = daemon_status.status == DaemonStatus.RUNNING

    # Keep the "no daemon + no auto-start" configuration error immediate:
    # this is a caller mistake, not a workflow failure.
    if not daemon_is_already_running and not auto_start_daemon:
        raise RuntimeError(
            "No qall daemon running. Start it first, or set auto_start_daemon=True."
        )

    artifacts = None

    # Mint the workflow run id up front: the daemon scopes the task's shared
    # filesystem (/workdir) per workflow run, so every task of this run
    # (including child tasks submitted by the workflow itself) must carry the
    # same id.
    workflow_run_id = str(uuid.uuid4())
    start = datetime.datetime.now()
    daemon_startup_attempted = False
    # Only clean up the run's unifs directory once a task was actually
    # submitted: failures before run_task (dataloader pre-flight, daemon start)
    # never created anything on the host.
    run_started = False
    try:
        # Resolve the whole DAG's dataloader credentials and pre-flight the
        # host requirements *before* starting the daemon. A missing fuse /
        # rclone must surface as a clean DataloaderDependencyError instead of
        # launching a container, and the resolved entries are handed to the
        # daemon on the root CreateTaskRunRequest: it creates one
        # rclone-backed volume per (run, dataloader) and mounts each task's own
        # entries at /<dst> in its container.
        dataloaders = resolve_dataloaders_by_task(dag)
        ensure_remote_dataloader_support(dataloaders)

        # Same idea one step further: probe every referenced dataloader (the
        # `qall dataloader validate` check) so an unreachable source or a
        # credential that may list but not read the data fails the run *here*,
        # not in the middle of a task.
        if check_dataloaders:
            ensure_dataloaders_reachable(dataloaders)

        # Start a local daemon instance if we cannot reach a running one.
        if not daemon_is_already_running:
            logger.info("Daemon not running. Starting local daemon...")
            # Set before the call so a partially started daemon is still
            # cleaned up by the finally block.
            daemon_startup_attempted = True
            start_daemon()

        if workflow_plan.task_assignments:
            apply_resource_assignments(
                resource_assignments=workflow_plan.task_assignments
            )

        logger.info(f"Starting workflow run {workflow_run_id}")
        run_started = True
        artifacts = run_task(
            task_hash=dag.root_hash,
            workflow_run_id=workflow_run_id,
            input_artifact_hash=run_input_artifact_hash,
            provider_credentials=provider_credentials,
            dataloaders=dataloaders,
        )
        stop = datetime.datetime.now()

        if artifacts:
            logger.info(
                "Workflow done. Generated artifacts:\n\t"
                + "\n\t".join(str(artifact) for artifact in artifacts)
            )
        else:
            logger.info("Workflow done. No artifacts generated.")

        # QoL: let the user launch `qall artifact show <hash>` to display the
        # actual output(s), annotated with the entrypoint task that produced them.
        hints = _artifact_show_hints(artifacts)
        if hints:
            logger.info(hints)

        workflow_run = WorkflowRun(
            id=workflow_run_id,
            workflow_id=str(workflow_plan.tag),
            status=WorkflowRunStatus.DONE,
            created_at=start,
            started_at=start,
            finished_at=stop,
        )
    except Exception as e:
        logger.error(f"Error running workflow `{workflow_plan.tag}`: {e}")
        workflow_run = WorkflowRun(
            id=workflow_run_id,
            workflow_id=str(workflow_plan.tag),
            status=WorkflowRunStatus.ERROR,
            created_at=start,
            started_at=start,
            finished_at=datetime.datetime.now(),
        )
    finally:
        # Tear down only this run's shared filesystem sandbox
        # (<host_volumes_root>/unifs/<workflow_run_id>): the shared unifs
        # parent and other concurrent runs' directories must survive.
        if run_started:
            cleanup_workflow_unifs(workflow_run_id)

        if daemon_startup_attempted:
            stop_daemon()

    return workflow_run, artifacts


def get_workflow_run(
    workflow_run_id: str,
    provider_client: Optional[WorkflowProviderClient] = None,
    provider_credentials: Optional[ProviderCredentials] = None,
):
    raise NotImplementedError()


def list_workflow_runs(
    provider_client: Optional[WorkflowProviderClient] = None,
    provider_credentials: Optional[ProviderCredentials] = None,
):
    raise NotImplementedError()


def stop_workflow_run(
    workflow_run_id: str,
    provider_client: Optional[WorkflowProviderClient] = None,
    provider_credentials: Optional[ProviderCredentials] = None,
):
    raise NotImplementedError()


def fix_workflow_run(
    entrypoint: str,
    workflow_run_id: str,
    registry_client: Optional[BlockRegistry] = None,
    registry_credentials: Optional[RegistryCredentials] = None,
    provider_client: Optional[WorkflowProviderClient] = None,
    provider_credentials: Optional[ProviderCredentials] = None,
) -> WorkflowRun:
    raise NotImplementedError()
