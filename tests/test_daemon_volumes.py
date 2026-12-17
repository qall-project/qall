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
Unit tests for the host-volume plumbing of the Docker daemon manager.

Dataloader v2 replaces the in-container fsspec shim with real kernel mounts: the
daemon creates an rclone-backed Docker volume per
``(workflow_run_id, dataloader_name)`` under a host directory that must be
bind-mounted 1:1 into the daemon container. These tests pin that wiring without
requiring a real Docker daemon (``docker.from_env`` is mocked, as in
``test_task_failure.py``).
"""

import builtins
import inspect
import pathlib
import stat

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from docker.errors import NotFound

import qall.config.dataloader as config_dataloader
import qall.runtime.dataloader as runtime_dataloader
from qall.config.paths import DEFAULT_HOST_VOLUMES_ROOT
from qall.daemon.docker_manager import DockerDaemonManager
from qall.runtime.subprocessor import run_task_in_subprocess
from qall.runtime.unifs import cleanup_workflow_unifs


def _build_manager(registry_root: Path):
    """Build a manager backed by a mocked Docker client."""
    docker_client = MagicMock()
    docker_client.containers.list.return_value = []
    docker_client.containers.get.side_effect = NotFound("no such container")
    docker_client.containers.run.return_value = MagicMock(short_id="abc123456")

    with patch(
        "qall.daemon.docker_manager.docker.from_env",
        return_value=docker_client,
    ):
        manager = DockerDaemonManager(
            host_block_registry_path=registry_root / "blocks",
            host_artifact_registry_path=registry_root / "artifacts",
        )
    return manager, docker_client


def test_create_host_volumes_creates_unifs_and_blocks(tmp_path, monkeypatch):
    root = tmp_path / "host-volumes"
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(root))
    manager, _ = _build_manager(tmp_path)

    manager._create_host_volumes()

    resolved_root = root.resolve()
    unifs = resolved_root / "unifs"
    assert unifs.is_dir(), f"missing host volume dir {unifs}"
    # 0777: the root daemon and the unprivileged client must both write here.
    assert stat.S_IMODE(unifs.stat().st_mode) == 0o777
    # Dataloader caches are owned by the rclone plugin itself (under
    # /var/lib/docker-plugins/rclone), not by the SDK: nothing else is created.
    assert list(resolved_root.iterdir()) == [unifs]
    # Block registry shard root is pre-created too (client-owned).
    assert (tmp_path / "blocks" / "blocks").is_dir()


def test_start_daemon_binds_unifs_and_registries(tmp_path, monkeypatch):
    root = tmp_path / "host-volumes"
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(root))
    manager, docker_client = _build_manager(tmp_path)

    manager._start_daemon()

    run_kwargs = docker_client.containers.run.call_args.kwargs
    command = run_kwargs["command"]
    volumes = run_kwargs["volumes"]

    assert "--host-task-dir=" + str(tmp_path / "blocks") in command
    # The daemon no longer takes a host-volumes-root flag: its only host
    # directory below the root is the hardcoded unifs sandbox, and the rclone
    # plugin manages its own cache.
    assert not any(arg.startswith("--host-volumes-root=") for arg in command)

    unifs_dir = str(root.resolve() / "unifs")
    # 1:1 bind mounts: the same string is the host source and the container target.
    assert volumes[unifs_dir] == {"bind": unifs_dir, "mode": "rw"}
    assert volumes["/var/run/docker.sock"] == {
        "bind": "/var/run/docker.sock",
        "mode": "rw",
    }
    assert volumes["/tmp/qall-secrets"] == {
        "bind": "/tmp/qall-secrets",
        "mode": "rw",
    }
    # No dataloader cache bind: the rclone plugin owns its cache.
    assert not any("dataloaders" in str(source) for source in volumes)


def test_start_daemon_uses_daemon_image_env_override(tmp_path, monkeypatch):
    # Sandbox the host root like the other _start_daemon tests: starting a
    # manager always tears down its unifs root (_cleanup_existing_container),
    # which must never hit the real shared /tmp/qall of a concurrently
    # running session daemon.
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(tmp_path / "host-volumes"))
    monkeypatch.setenv(
        "QALL_DAEMON_IMAGE", "rg.fr-par.scw.cloud/qall-project/qall-daemon:v0.1.8"
    )
    manager, docker_client = _build_manager(tmp_path)

    manager._start_daemon()

    run_kwargs = docker_client.containers.run.call_args.kwargs
    assert run_kwargs["image"] == "rg.fr-par.scw.cloud/qall-project/qall-daemon:v0.1.8"


def test_unifs_dir_honours_env_and_resolves_symlinks(tmp_path, monkeypatch):
    real_root = tmp_path / "real-root"
    real_root.mkdir()
    symlink_root = tmp_path / "link-root"
    symlink_root.symlink_to(real_root, target_is_directory=True)

    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(symlink_root))
    manager, _ = _build_manager(tmp_path)

    # The bind source/target must be the canonicalised path (macOS: /tmp ->
    # /private/tmp), never the symlink itself.
    assert manager._DockerDaemonManager__unifs == real_root.resolve() / "unifs"


def test_unifs_dir_defaults_to_host_volumes_root(tmp_path, monkeypatch):
    monkeypatch.delenv("QALL_HOST_VOLUMES_ROOT", raising=False)
    manager, _ = _build_manager(tmp_path)

    assert (
        manager._DockerDaemonManager__unifs
        == DEFAULT_HOST_VOLUMES_ROOT.resolve() / "unifs"
    )


def test_daemon_image_defaults_and_env_override(monkeypatch, tmp_path):
    from qall.daemon import docker_manager

    monkeypatch.delenv("QALL_DAEMON_IMAGE", raising=False)
    _manager, _ = _build_manager(tmp_path)
    assert _manager._DockerDaemonManager__image == docker_manager._DEFAULT_IMAGE

    monkeypatch.setenv(
        "QALL_DAEMON_IMAGE", "rg.fr-par.scw.cloud/qall-project/qall-daemon:v0.1.8"
    )
    overridden, _ = _build_manager(tmp_path)
    assert (
        overridden._DockerDaemonManager__image
        == "rg.fr-par.scw.cloud/qall-project/qall-daemon:v0.1.8"
    )


def _make_run_dirs(root: Path, *names: str) -> Path:
    """Create the shared unifs root and one sub-directory per workflow run."""
    unifs = root.resolve() / "unifs"
    unifs.mkdir(parents=True, exist_ok=True)
    for name in names:
        run_dir = unifs / name
        run_dir.mkdir()
        (run_dir / "payload.bin").write_text("data")
    return unifs


def test_cleanup_workflow_unifs_removes_only_its_run_directory(tmp_path, monkeypatch):
    root = tmp_path / "host-volumes"
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(root))
    unifs = _make_run_dirs(root, "run-a", "run-b")

    assert cleanup_workflow_unifs("run-a") is True

    # Only the finished run is gone: the shared root and sibling runs survive.
    assert not (unifs / "run-a").exists()
    assert (unifs / "run-b" / "payload.bin").is_file()
    assert unifs.is_dir()


@pytest.mark.parametrize(
    "unsafe_id",
    ["", ".", "..", "a/b", "a\\b", "../escape", "a\nb", "a\tb"],
)
def test_cleanup_workflow_unifs_rejects_unsafe_run_ids(
    tmp_path, monkeypatch, unsafe_id
):
    root = tmp_path / "host-volumes"
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(root))
    unifs = _make_run_dirs(root, "run-a")

    assert cleanup_workflow_unifs(unsafe_id) is False

    assert (unifs / "run-a" / "payload.bin").is_file()


def test_cleanup_workflow_unifs_is_a_noop_without_shared_root_or_run_dir(
    tmp_path, monkeypatch
):
    root = tmp_path / "host-volumes"
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(root))

    # Shared unifs root does not exist yet.
    assert cleanup_workflow_unifs("run-a") is False

    unifs = _make_run_dirs(root)
    # Root exists, but this run never created a directory.
    assert cleanup_workflow_unifs("run-a") is False
    assert unifs.is_dir()


def test_stop_daemon_preserves_the_shared_unifs_root(tmp_path, monkeypatch):
    root = tmp_path / "host-volumes"
    monkeypatch.setenv("QALL_HOST_VOLUMES_ROOT", str(root))
    manager, _ = _build_manager(tmp_path)
    manager._create_host_volumes()
    unifs = _make_run_dirs(root, "run-a")
    manager._DockerDaemonManager__container = MagicMock()

    manager.stop()

    # Stopping the daemon no longer wipes the shared root or other runs.
    assert unifs.is_dir()
    assert (unifs / "run-a" / "payload.bin").is_file()


def test_config_dataloader_no_longer_provisions_task_secrets():
    for removed in (
        "dataloaders_secrets_dir",
        "dataloader_secrets_path",
        "write_dataloader_secrets",
        "read_dataloader_secrets",
        "cleanup_dataloader_secrets",
        "_DEFAULT_DATALOADERS_SECRETS_DIR",
        "_SECRETS_DIR_MODE",
        "_SECRETS_FILE_MODE",
    ):
        assert not hasattr(config_dataloader, removed), f"{removed} should be gone"

    # The credential/keyring machinery is untouched.
    for kept in (
        "resolve_secrets",
        "store_secrets",
        "delete_secrets",
        "obfuscate_creds",
        "load_config",
        "save_config",
    ):
        assert hasattr(config_dataloader, kept), f"{kept} must be kept"


def test_runtime_dataloader_no_longer_installs_stdlib_shims():
    for removed in (
        "bind_dataloader",
        "bind_dataloaders",
        "unbind_dataloaders",
        "reset",
        "_install_shims",
        "QallPath",
        "_qall_open",
        "_MOUNTS",
        "_INSTALLED",
    ):
        assert not hasattr(runtime_dataloader, removed), f"{removed} should be gone"

    # No stdlib patching is in place.
    assert builtins.open is not getattr(runtime_dataloader, "_qall_open", None)
    assert pathlib.Path is not getattr(runtime_dataloader, "QallPath", None)

    # Only the client-side reachability helpers remain.
    assert callable(runtime_dataloader.build_fs)
    assert callable(runtime_dataloader.check_reachable)


def test_subprocess_runner_has_no_dataloader_bootstrap():
    parameters = inspect.signature(run_task_in_subprocess).parameters
    assert "dataloaders_file" not in parameters
