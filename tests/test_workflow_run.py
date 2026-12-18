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
Unit tests for the local workflow run lifecycle in ``qall.core.workflow_run``:
the per-run unifs cleanup, the dataloader pre-flight ordering, the daemon
auto-start/stop pairing, the end-of-run artifact hints, and the
``qall.core.run`` -> ``create_workflow_run`` parameter forwarding.
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from qall.core.run import run as core_run
from qall.core.workflow_run import _artifact_show_hints, create_workflow_run
from qall.core.exceptions import DataloaderDependencyError, DataloaderUnreachableError
from qall.object import DaemonStatus, ExecutionMode, WorkflowRunStatus


def test_artifact_show_hints_emit_runable_commands():
    artifacts = [SimpleNamespace(hash="aaa111"), SimpleNamespace(hash="bbb222")]

    hints = _artifact_show_hints(artifacts)

    assert hints.splitlines() == [
        "To show an artifact, run the following command(s):",
        "\t-> 'qall artifact show aaa111'",
        "\t-> 'qall artifact show bbb222'",
    ]


def test_artifact_show_hints_without_task_name():
    hints = _artifact_show_hints([SimpleNamespace(hash="abc")])

    assert hints == (
        "To show an artifact, run the following command(s):\n"
        "\t-> 'qall artifact show abc'"
    )


def test_artifact_show_hints_skips_hashless_and_empty_inputs():
    artifacts = [SimpleNamespace(name="no-hash"), SimpleNamespace(hash="ok")]

    assert _artifact_show_hints(artifacts) == (
        "To show an artifact, run the following command(s):\n"
        "\t-> 'qall artifact show ok'"
    )

    assert _artifact_show_hints([]) == ""
    assert _artifact_show_hints(None) == ""


def _local_plan(task_assignments=None):
    """A resolved ``WorkflowPlan``-shaped object for a fully local run."""
    return SimpleNamespace(
        tag="workflow:latest",
        task_assignments=task_assignments or {},
        execution_mode=ExecutionMode.local,
    )


def _run_local_workflow(
    run_task_kwargs=None,
    *,
    daemon_running=True,
    auto_start_daemon=True,
    dataloaders=None,
    preflight_side_effect=None,
    reachable_side_effect=None,
    task_assignments=None,
    **create_kwargs,
):
    """Run a minimal local workflow with every side effect mocked out."""
    dag = SimpleNamespace(nodes=[], root_hash="root-hash")
    plan = _local_plan(task_assignments=task_assignments)

    with (
        patch("qall.core.workflow_run.BlockRegistry") as m_registry_cls,
        patch(
            "qall.core.workflow_run.get_provider_login_credentials",
            return_value=None,
        ),
        patch(
            "qall.core.workflow_run.get_daemon_status",
            return_value=SimpleNamespace(
                status=DaemonStatus.RUNNING if daemon_running else DaemonStatus.STOPPED
            ),
        ),
        patch(
            "qall.core.workflow_run.resolve_dataloaders_by_task",
            return_value=dataloaders or [],
        ),
        patch(
            "qall.core.workflow_run.ensure_remote_dataloader_support",
            side_effect=preflight_side_effect,
        ) as m_preflight,
        patch(
            "qall.core.workflow_run.ensure_dataloaders_reachable",
            side_effect=reachable_side_effect,
        ) as m_reachable,
        patch("qall.core.workflow_run.apply_resource_assignments") as m_assign,
        patch("qall.core.workflow_run.start_daemon") as m_start,
        patch("qall.core.workflow_run.run_task", **(run_task_kwargs or {})) as m_run,
        patch("qall.core.workflow_run.stop_daemon") as m_stop,
        patch("qall.core.workflow_run.cleanup_workflow_unifs") as m_cleanup,
    ):
        m_registry_cls.return_value.get_workflow_dag.return_value = dag
        result, artifacts = create_workflow_run(
            workflow_plan=plan,
            auto_start_daemon=auto_start_daemon,
            **create_kwargs,
        )

    return SimpleNamespace(
        result=result,
        artifacts=artifacts,
        plan=plan,
        dag=dag,
        registry=m_registry_cls,
        run=m_run,
        cleanup=m_cleanup,
        start=m_start,
        stop=m_stop,
        preflight=m_preflight,
        reachable=m_reachable,
        assign=m_assign,
    )


def test_local_run_cleans_only_its_workflow_run_unifs():
    out = _run_local_workflow({"return_value": []})

    assert out.result.status == WorkflowRunStatus.DONE
    workflow_run_id = out.run.call_args.kwargs["workflow_run_id"]
    # A shared, already-running daemon is reused: only this run is reaped.
    out.cleanup.assert_called_once_with(workflow_run_id)
    out.start.assert_not_called()
    out.stop.assert_not_called()


def test_local_run_cleans_unifs_when_a_task_fails():
    out = _run_local_workflow({"side_effect": RuntimeError("boom")})

    assert out.result.status == WorkflowRunStatus.ERROR
    out.cleanup.assert_called_once_with(out.run.call_args.kwargs["workflow_run_id"])


def test_local_run_preflights_dataloaders_before_starting_the_daemon():
    """A missing fuse/rclone must fail before any daemon is started.

    Regression: the local auto-start path started the daemon (and then followed
    its logs forever) before the dataloader pre-flight, so the dependency error
    was never surfaced when the daemon was down.
    """
    out = _run_local_workflow(
        daemon_running=False,
        dataloaders=[{"name": "bucket", "src": "s3://bucket", "task_hash": "h"}],
        preflight_side_effect=DataloaderDependencyError("fuse is missing"),
    )

    assert out.result.status == WorkflowRunStatus.ERROR
    out.preflight.assert_called_once()
    out.start.assert_not_called()
    out.run.assert_not_called()
    out.cleanup.assert_not_called()
    out.stop.assert_not_called()


def test_local_run_aborts_before_the_daemon_when_a_dataloader_is_unreachable():
    """An unreachable dataloader fails the run before any container exists."""
    out = _run_local_workflow(
        {"return_value": []},
        daemon_running=False,
        dataloaders=[{"name": "bucket", "src": "s3://bucket", "task_hash": "h"}],
        reachable_side_effect=DataloaderUnreachableError("dataloader is unreachable"),
    )

    assert out.result.status == WorkflowRunStatus.ERROR
    out.reachable.assert_called_once()
    out.start.assert_not_called()
    out.run.assert_not_called()
    out.cleanup.assert_not_called()
    out.stop.assert_not_called()


def test_local_run_can_skip_the_dataloader_reachability_check():
    out = _run_local_workflow({"return_value": []}, check_dataloaders=False)

    assert out.result.status == WorkflowRunStatus.DONE
    out.reachable.assert_not_called()
    out.run.assert_called_once()


def test_local_run_starts_and_stops_the_daemon_it_started():
    out = _run_local_workflow({"return_value": []}, daemon_running=False)

    assert out.result.status == WorkflowRunStatus.DONE
    out.start.assert_called_once()
    out.stop.assert_called_once()
    out.cleanup.assert_called_once_with(out.run.call_args.kwargs["workflow_run_id"])


def test_local_run_requires_a_running_daemon_or_an_explicit_auto_start():
    with pytest.raises(RuntimeError, match="No qall daemon running"):
        _run_local_workflow(
            {"return_value": []},
            daemon_running=False,
            auto_start_daemon=False,
        )


def test_local_run_forwards_input_hash_and_registers_assignments():
    assignments = {"task-hash": SimpleNamespace()}

    out = _run_local_workflow(
        {"return_value": []},
        task_assignments=assignments,
        run_input_artifact_hash="abc123",
    )

    assert out.result.status == WorkflowRunStatus.DONE
    # The DAG is pulled from the registry for the plan's tag.
    out.registry.return_value.get_workflow_dag.assert_called_once_with(out.plan.tag)
    # The plan's resolved assignments are pushed to the daemon.
    out.assign.assert_called_once_with(resource_assignments=assignments)

    run_kwargs = out.run.call_args.kwargs
    assert run_kwargs["task_hash"] == out.dag.root_hash
    assert run_kwargs["input_artifact_hash"] == "abc123"
    assert run_kwargs["provider_credentials"] is None


def test_core_run_forwards_check_dataloaders_and_input_hash(tmp_path):
    entrypoint = tmp_path / "workflow.py"
    entrypoint.write_text("")
    plan = _local_plan()

    with (
        patch(
            "qall.core.run.build_workflow",
            return_value=("workflow:latest", SimpleNamespace()),
        ),
        patch("qall.core.run.plan_workflow", return_value=plan),
        patch(
            "qall.core.run.create_workflow_run",
            return_value=(SimpleNamespace(id="run-1"), []),
        ) as m_create,
    ):
        run_obj, artifacts = core_run(
            entrypoint_file=str(entrypoint),
            execution_mode="local",
            check_dataloaders=False,
            run_input_artifact_hash="input-hash",
        )

    assert run_obj.id == "run-1"
    assert artifacts == []
    create_kwargs = m_create.call_args.kwargs
    assert create_kwargs["workflow_plan"] is plan
    assert create_kwargs["run_input_artifact_hash"] == "input-hash"
    assert create_kwargs["check_dataloaders"] is False
    assert create_kwargs["auto_start_daemon"] is True
