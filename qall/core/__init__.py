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
"""Business-logic core surface, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

import sys

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "build_workflow": "qall.core.workflow",
    "plan_workflow": "qall.core.workflow",
    "deploy_workflow": "qall.core.workflow",
    "get_workflow": "qall.core.workflow",
    "list_workflows": "qall.core.workflow",
    "get_workflow_from_hash": "qall.core.workflow",
    "create_workflow_run": "qall.core.workflow_run",
    "fix_workflow_run": "qall.core.workflow_run",
    "stop_workflow_run": "qall.core.workflow_run",
    "get_workflow_run": "qall.core.workflow_run",
    "list_workflow_runs": "qall.core.workflow_run",
    "create_quantum_worker_manager": "qall.core.quantum_run",
    "execute_quantum_sample": "qall.core.quantum_run",
    "execute_quantum_estimation": "qall.core.quantum_run",
    "stop_quantum_worker_manager": "qall.core.quantum_run",
    "list_artifacts": "qall.core.artifact",
    "get_artifact": "qall.core.artifact",
    "download_artifact": "qall.core.artifact",
    "freeze_config": "qall.core.profile",
    "init_profile_config": "qall.core.profile",
    "list_logs": "qall.core.log",
    "push_worker_on_registry": "qall.core.registry",
    "push_workflow_on_registry": "qall.core.registry",
    "pull_from_registry": "qall.core.registry",
    "login_registry": "qall.core.registry",
    "logout_registry": "qall.core.registry",
    "clear_registry": "qall.core.registry",
    "login_provider": "qall.core.provider",
    "logout_provider": "qall.core.provider",
    "get_provider_client_by_name": "qall.core.provider",
    "list_resources": "qall.core.provider",
    "execute_task": "qall.core.runtime",
    "normalize_dst": "qall.core.dataloader",
    "is_remote_src": "qall.core.dataloader",
    "credential_fields_for_protocol": "qall.core.dataloader",
    "redact_dataloader": "qall.core.dataloader",
    "init_dataloader_config": "qall.core.dataloader",
    "add_dataloader": "qall.core.dataloader",
    "update_dataloader": "qall.core.dataloader",
    "remove_dataloader": "qall.core.dataloader",
    "list_dataloaders": "qall.core.dataloader",
    "get_dataloader": "qall.core.dataloader",
    "get_dataloaders_for_names": "qall.core.dataloader",
    "validate_dataloader": "qall.core.dataloader",
    "ensure_dataloaders_reachable": "qall.core.dataloader",
    "check_dataloader_host_dependencies": "qall.core.dataloader",
    "setup_dataloader_host_dependencies": "qall.core.dataloader",
    "resolve_dataloader_specs": "qall.core.dataloader",
    "resolve_dataloaders_by_task": "qall.core.dataloader",
    "start_daemon": "qall.core.daemon",
    "stop_daemon": "qall.core.daemon",
    "restart_daemon": "qall.core.daemon",
    "run_task": "qall.core.daemon",
    "get_daemon_status": "qall.core.daemon",
    "push_artifact": "qall.core.daemon",
    "run": "qall.core.run",
    "fix": "qall.core.run",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .artifact import download_artifact, get_artifact, list_artifacts
    from .daemon import (
        get_daemon_status,
        push_artifact,
        restart_daemon,
        run_task,
        start_daemon,
        stop_daemon,
    )
    from .dataloader import (
        add_dataloader,
        check_dataloader_host_dependencies,
        credential_fields_for_protocol,
        ensure_dataloaders_reachable,
        get_dataloader,
        get_dataloaders_for_names,
        init_dataloader_config,
        is_remote_src,
        list_dataloaders,
        normalize_dst,
        redact_dataloader,
        remove_dataloader,
        resolve_dataloader_specs,
        resolve_dataloaders_by_task,
        setup_dataloader_host_dependencies,
        update_dataloader,
        validate_dataloader,
    )
    from .log import list_logs
    from .profile import freeze_config, init_profile_config
    from .provider import (
        get_provider_client_by_name,
        list_resources,
        login_provider,
        logout_provider,
    )
    from .quantum_run import (
        create_quantum_worker_manager,
        execute_quantum_estimation,
        execute_quantum_sample,
        stop_quantum_worker_manager,
    )
    from .registry import (
        clear_registry,
        login_registry,
        logout_registry,
        pull_from_registry,
        push_worker_on_registry,
        push_workflow_on_registry,
    )
    from .run import fix, run
    from .runtime import execute_task
    from .workflow import (
        build_workflow,
        deploy_workflow,
        get_workflow,
        get_workflow_from_hash,
        list_workflows,
        plan_workflow,
    )
    from .workflow_run import (
        create_workflow_run,
        fix_workflow_run,
        get_workflow_run,
        list_workflow_runs,
        stop_workflow_run,
    )


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))


# `run` is both the exported function and the `qall.core.run` submodule: keep
# the exported symbol reachable whatever the import order.
_lazy_symbol_names = frozenset({"run"})
sys.modules[__name__].__class__ = _lazy.LazyPackage
