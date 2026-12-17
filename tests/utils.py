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

import textwrap
import pytest
import os
import shutil

from pathlib import Path
from typing import Any, Optional

from qall.core.artifact import deserialize_local_artifact, list_local_artifacts
from qall.core.daemon import get_daemon_status, start_daemon, stop_daemon, push_artifact
from qall.core.run import run
from qall.object import DaemonStatus, Tag, WorkflowRunStatus, ExecutionMode
from qall.registry import BlockRegistry
from qall.specification import WorkflowSpec
from qall.core import build_workflow, create_workflow_run, plan_workflow
from qall.provider import get_provider_client_by_name, get_provider_login_credentials


def _ensure_host_registry_writable() -> None:
    """Ensures host registry folders remain writable if the Docker daemon runs as root."""
    try:
        from docker import from_env

        container = from_env().containers.get("qalld")
        container.exec_run("chmod -R a+rwX /block-registry /artifact-registry")
    except Exception:
        pass


@pytest.fixture(scope="module")
def scaleway_daemon_session(tmp_path_factory):
    """Skip les tests si non loggé sur Scaleway, sinon isole la config avec les credentials actifs."""
    from _pytest.monkeypatch import MonkeyPatch

    creds = get_provider_login_credentials()
    if not creds or creds.provider != "scaleway" or not creds.credentials:
        pytest.skip("Skipped: not logged in to Scaleway (`qall login scaleway`).")

    client = get_provider_client_by_name("scaleway")
    if not client.login(creds.credentials):
        pytest.skip("Skipped: stored Scaleway credentials are invalid or expired.")

    existing_cfg = Path(
        os.environ.get(
            "QALL_CONFIG_PATH",
            Path.home() / ".config" / "qall" / "qall-config.json",
        )
    )

    mp = MonkeyPatch()
    cfg_dir = tmp_path_factory.mktemp("qall-scaleway-worker-cfg")
    isolated_cfg = cfg_dir / "qall-config.json"
    if existing_cfg.exists():
        shutil.copy2(existing_cfg, isolated_cfg)
    mp.setenv("QALL_CONFIG_PATH", str(isolated_cfg))

    repo_root = Path(__file__).resolve().parents[1]
    mp.setenv("QALL_DEV_DIR", str(repo_root))

    started_here = False
    if get_daemon_status().status != DaemonStatus.RUNNING:
        try:
            start_daemon(port=50053, backend="docker", follow_logs=False)
            started_here = True
        except Exception as exc:
            mp.undo()
            pytest.skip(f"Local Qall daemon unavailable: {exc}")

    _ensure_host_registry_writable()

    try:
        yield creds
    finally:
        _ensure_host_registry_writable()
        if started_here:
            stop_daemon(port=50053, backend="docker")
        mp.undo()


@pytest.fixture(scope="module")
def local_daemon_session(tmp_path_factory):
    """
    Ensures a local Qall daemon is running with the local SDK mounted (QALL_DEV_DIR)
    and an isolated 'local' configuration profile.
    """
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    cfg_dir = tmp_path_factory.mktemp("qall-local-worker-cfg")
    mp.setenv("QALL_CONFIG_PATH", str(cfg_dir / "qall-config.json"))

    repo_root = Path(__file__).resolve().parents[1]
    mp.setenv("QALL_DEV_DIR", str(repo_root))

    started_here = False
    if get_daemon_status().status != DaemonStatus.RUNNING:
        try:
            start_daemon(port=50053, backend="docker", follow_logs=False)
            started_here = True
        except Exception as exc:
            mp.undo()
            pytest.skip(f"Local Qall daemon unavailable: {exc}")

    _ensure_host_registry_writable()

    try:
        yield
    finally:
        _ensure_host_registry_writable()
        if started_here:
            stop_daemon(port=50053, backend="docker")
        mp.undo()


def push_workflow_file(
    tmp_path: Path,
    filename: str,
    source: str,
    tag_name: str,
    version: str = "v1",
) -> str:
    """
    Compiles a workflow file into a Merkle DAG, pushes it to the local BlockRegistry
    under `tag_name:version`, and returns its root task hash.
    """
    _ensure_host_registry_writable()

    wf_path = tmp_path / filename
    wf_path.write_text(textwrap.dedent(source), encoding="utf-8")

    spec = WorkflowSpec(wf_path)
    registry = BlockRegistry()
    dag = registry.create_workflow_dag(spec)
    registry.push(tag=Tag(name=tag_name, version=version), dag=dag)

    _ensure_host_registry_writable()
    return dag.root_hash


def run_workflow_file(
    tmp_path: Path,
    filename: str,
    source: str,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """
    Writes a workflow file, pushes optional `*args`/`**kwargs` via `push_artifact`,
    executes the workflow via `qall.core.run.run(..., execution_mode="local")`, and
    returns the deserialized output artifact.
    """
    _ensure_host_registry_writable()
    excluded_hashes = {art.hash for art in list_local_artifacts()}

    wf_path = tmp_path / filename
    wf_path.write_text(textwrap.dedent(source), encoding="utf-8")

    input_artifact_hash: Optional[str] = None
    if args or kwargs:
        input_artifact_hash = push_artifact({"args": args, "kwargs": kwargs})
        excluded_hashes.add(input_artifact_hash)

    wf_run, artifacts = run(
        entrypoint_file=str(wf_path),
        workflow_name=wf_path.stem,
        run_input_artifact_hash=input_artifact_hash,
        execution_mode="local",
    )
    assert wf_run.status == WorkflowRunStatus.DONE, f"Workflow '{wf_path.stem}' failed"
    _ensure_host_registry_writable()

    if artifacts:
        last = artifacts[-1]
        return deserialize_local_artifact(last.hash)

    new_artifacts = [
        art for art in list_local_artifacts() if art.hash not in excluded_hashes
    ]
    assert new_artifacts, f"No output artifact produced by workflow '{wf_path.stem}'"

    return deserialize_local_artifact(new_artifacts[-1].hash)


def run_workflow_offload(
    tmp_path: Path,
    filename: str,
    source: str,
    allowed_qpus: list[str],
):
    wf_file = tmp_path / filename
    wf_file.write_text(textwrap.dedent(source), encoding="utf-8")

    tag, _ = build_workflow(
        entrypoint=str(wf_file),
        workflow_name=wf_file.stem,
        workflow_version="latest",
        local_only=True,
    )

    plan = plan_workflow(
        workflow_tag=tag,
        allowed_qpus=allowed_qpus,
        execution_mode=ExecutionMode.classical_local_quantum_remote,
    )
    assert plan.execution_mode == ExecutionMode.classical_local_quantum_remote

    run_obj, artifacts = create_workflow_run(
        workflow_plan=plan,
        auto_start_daemon=False,
    )
    assert run_obj.status == WorkflowRunStatus.DONE
    assert artifacts, "Expected at least one output artifact."
    return deserialize_local_artifact(artifacts[-1].hash)
