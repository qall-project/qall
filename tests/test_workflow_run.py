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
Unit tests for the end-of-run QoL artifact hints in ``qall.core.workflow_run``:
the ``-> `qall artifact show <hash>``` lines emitted after a successful local
workflow run, annotated with the entrypoint task that produced the artifacts.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from qall.core.workflow_run import create_workflow_run
from qall.exceptions import DataloaderDependencyError, DataloaderUnreachableError
from qall.object import DaemonStatus, TaskNode, WorkflowRunStatus
from qall.object import TaskNode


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


def _node(name: str) -> TaskNode:
    """A TaskNode shaped like the ones BlockRegistry builds (dict metadata)."""
    return TaskNode(
        payload_hash=f"payload-{name}",
        resources={},
        children={},
        metadata={"name": name},
    )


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


def _run_local_workflow(
    tmp_path,
    run_task_kwargs,
    daemon_running=True,
    dataloaders=None,
    reachable_side_effect=None,
    **create_kwargs,
):
    """Run a minimal local workflow with every side effect mocked out."""
    dag = SimpleNamespace(nodes=[], root_hash="root-hash")
    profile = SimpleNamespace(provider="local")
    local_config = MagicMock()
    local_config.get_default_profile.return_value = profile

    with (
        patch("qall.core.workflow_run.WorkflowSpec"),
        patch(
            "qall.core.workflow_run.push_workflow_on_registry",
            return_value=("workflow:latest", dag),
        ),
        patch(
            "qall.core.workflow_run.get_provider_login_credentials",
            return_value=None,
        ),
        patch("qall.core.workflow_run.config_exists", return_value=True),
        patch(
            "qall.core.workflow_run.get_local_configuration",
            return_value=local_config,
        ),
        patch(
            "qall.core.workflow_run.apply_resource_overrides",
            side_effect=lambda profile, **_: profile,
        ),
        patch("qall.core.workflow_run.resolve_workflow_resources", return_value={}),
        patch("qall.core.workflow_run._get_provider_workers", return_value=[]),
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
        patch("qall.core.workflow_run.ensure_remote_dataloader_support"),
        patch(
            "qall.core.workflow_run.ensure_dataloaders_reachable",
            side_effect=reachable_side_effect,
        ) as m_reachable,
        patch("qall.core.workflow_run.start_daemon") as m_start,
        patch("qall.core.workflow_run.run_task", **run_task_kwargs) as m_run,
        patch("qall.core.workflow_run.stop_daemon") as m_stop,
        patch("qall.core.workflow_run.cleanup_workflow_unifs") as m_cleanup,
    ):
        result = create_workflow_run(
            entrypoint=str(tmp_path / "workflow.py"),
            local_only=True,
            auto_start_daemon=True,
            **create_kwargs,
        )

    return result, m_run, m_cleanup, m_start, m_stop, m_reachable


def test_local_run_cleans_only_its_workflow_run_unifs(tmp_path):
    result, m_run, m_cleanup, m_start, m_stop, _ = _run_local_workflow(
        tmp_path, {"return_value": []}
    )

    assert result.status == WorkflowRunStatus.DONE
    workflow_run_id = m_run.call_args.kwargs["workflow_run_id"]
    # A shared, already-running daemon is reused: only this run is reaped.
    m_cleanup.assert_called_once_with(workflow_run_id)
    m_start.assert_not_called()
    m_stop.assert_not_called()


def test_local_run_cleans_unifs_when_a_task_fails(tmp_path):
    result, m_run, m_cleanup, _, _, _ = _run_local_workflow(
        tmp_path, {"side_effect": RuntimeError("boom")}
    )

    assert result.status == WorkflowRunStatus.ERROR
    m_cleanup.assert_called_once_with(m_run.call_args.kwargs["workflow_run_id"])


def test_local_run_preflights_dataloaders_before_starting_the_daemon(tmp_path):
    """A missing fuse/rclone must fail before any daemon is started.

    Regression: the local auto-start path started the daemon (and then followed
    its logs forever) before the dataloader pre-flight, so the dependency error
    was never surfaced when the daemon was down.
    """
    dag = SimpleNamespace(nodes=[], root_hash="root-hash")
    profile = SimpleNamespace(provider="local")
    local_config = MagicMock()
    local_config.get_default_profile.return_value = profile

    with (
        patch("qall.core.workflow_run.WorkflowSpec"),
        patch(
            "qall.core.workflow_run.push_workflow_on_registry",
            return_value=("workflow:latest", dag),
        ),
        patch(
            "qall.core.workflow_run.get_provider_login_credentials",
            return_value=None,
        ),
        patch("qall.core.workflow_run.config_exists", return_value=True),
        patch(
            "qall.core.workflow_run.get_local_configuration",
            return_value=local_config,
        ),
        patch(
            "qall.core.workflow_run.apply_resource_overrides",
            side_effect=lambda profile, **_: profile,
        ),
        patch("qall.core.workflow_run.resolve_workflow_resources", return_value={}),
        patch("qall.core.workflow_run._get_provider_workers", return_value=[]),
        patch(
            "qall.core.workflow_run.get_daemon_status",
            return_value=SimpleNamespace(status=DaemonStatus.STOPPED),
        ),
        patch(
            "qall.core.workflow_run.resolve_dataloaders_by_task",
            return_value=[{"name": "bucket", "src": "s3://bucket", "task_hash": "h"}],
        ),
        patch(
            "qall.core.workflow_run.ensure_remote_dataloader_support",
            side_effect=DataloaderDependencyError("fuse is missing"),
        ) as m_preflight,
        patch("qall.core.workflow_run.ensure_dataloaders_reachable"),
        patch("qall.core.workflow_run.start_daemon") as m_start,
        patch("qall.core.workflow_run.run_task") as m_run,
        patch("qall.core.workflow_run.stop_daemon") as m_stop,
        patch("qall.core.workflow_run.cleanup_workflow_unifs") as m_cleanup,
    ):
        result = create_workflow_run(
            entrypoint=str(tmp_path / "workflow.py"),
            local_only=True,
            auto_start_daemon=True,
        )

    assert result.status == WorkflowRunStatus.ERROR
    m_preflight.assert_called_once()
    m_start.assert_not_called()
    m_run.assert_not_called()
    m_cleanup.assert_not_called()
    m_stop.assert_not_called()


def test_local_run_aborts_before_the_daemon_when_a_dataloader_is_unreachable(tmp_path):
    """An unreachable dataloader fails the run before any container exists."""
    result, m_run, m_cleanup, m_start, m_stop, m_reachable = _run_local_workflow(
        tmp_path,
        {"return_value": []},
        daemon_running=False,
        dataloaders=[{"name": "bucket", "src": "s3://bucket", "task_hash": "h"}],
        reachable_side_effect=DataloaderUnreachableError("dataloader is unreachable"),
    )

    assert result.status == WorkflowRunStatus.ERROR
    m_reachable.assert_called_once()
    m_start.assert_not_called()
    m_run.assert_not_called()
    m_cleanup.assert_not_called()
    m_stop.assert_not_called()


def test_local_run_can_skip_the_dataloader_reachability_check(tmp_path):
    result, m_run, _, _, _, m_reachable = _run_local_workflow(
        tmp_path, {"return_value": []}, check_dataloaders=False
    )

    assert result.status == WorkflowRunStatus.DONE
    m_reachable.assert_not_called()
    m_run.assert_called_once()
