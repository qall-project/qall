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
"""DTO surface, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "Artifact": "qall.object.artifact",
    "LocalArtifact": "qall.object.artifact",
    "Checkpoint": "qall.object.checkpoint",
    "TaskRun": "qall.object.task_run",
    "TaskRunStatus": "qall.object.task_run",
    "TaskRunOutput": "qall.object.task_run",
    "WorkflowRun": "qall.object.workflow_run",
    "WorkflowRunStatus": "qall.object.workflow_run",
    "Tag": "qall.object.tag",
    "Workflow": "qall.object.workflow",
    "WorkflowPlan": "qall.object.workflow",
    "Resource": "qall.object.resource",
    "QpuSpec": "qall.object.resource",
    "CpuSpec": "qall.object.resource",
    "GpuSpec": "qall.object.resource",
    "ResourcePrice": "qall.object.resource",
    "ResourceAvailability": "qall.object.resource",
    "TaskResourceAssignment": "qall.object.resource",
    "QpuModality": "qall.object.resource",
    "QpuTopology": "qall.object.resource",
    "QpuTechnology": "qall.object.resource",
    "QpuType": "qall.object.resource",
    "QpuHosting": "qall.object.resource",
    "ExecutionMode": "qall.object.resource",
    "Log": "qall.object.log",
    "TaskEnvironment": "qall.object.task",
    "TaskMetadata": "qall.object.task",
    "TaskResource": "qall.object.task",
    "TaskNode": "qall.object.task",
    "TaskPayload": "qall.object.task",
    "TaskDag": "qall.object.task",
    "ClassicalResourceConstraints": "qall.object.resource_contraint",
    "QuantumResourceConstraints": "qall.object.resource_contraint",
    "ResourceProfile": "qall.object.resource_profile",
    "AllowedResourceCollection": "qall.object.resource_profile",
    "Dataloader": "qall.object.dataloader",
    "DataloaderEntry": "qall.object.dataloader",
    "Block": "qall.object.block",
    "DaemonStatus": "qall.object.daemon",
    "Daemon": "qall.object.daemon",
    "WorkerPayload": "qall.object.worker",
    "WorkerNode": "qall.object.worker",
    "WorkerEnvironment": "qall.object.worker",
    "WorkerMetadata": "qall.object.worker",
    "WorkerDag": "qall.object.worker",
    "WorkerEntry": "qall.object.worker_entry",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .artifact import Artifact, LocalArtifact
    from .block import Block
    from .checkpoint import Checkpoint
    from .daemon import Daemon, DaemonStatus
    from .dataloader import Dataloader, DataloaderEntry
    from .log import Log
    from .resource import (
        CpuSpec,
        ExecutionMode,
        GpuSpec,
        QpuHosting,
        QpuModality,
        QpuSpec,
        QpuTechnology,
        QpuTopology,
        QpuType,
        Resource,
        ResourceAvailability,
        ResourcePrice,
        TaskResourceAssignment,
    )
    from .resource_contraint import (
        ClassicalResourceConstraints,
        QuantumResourceConstraints,
    )
    from .resource_profile import AllowedResourceCollection, ResourceProfile
    from .tag import Tag
    from .task import (
        TaskDag,
        TaskEnvironment,
        TaskMetadata,
        TaskNode,
        TaskPayload,
        TaskResource,
    )
    from .task_run import TaskRun, TaskRunOutput, TaskRunStatus
    from .worker import (
        WorkerDag,
        WorkerEnvironment,
        WorkerMetadata,
        WorkerNode,
        WorkerPayload,
    )
    from .worker_entry import WorkerEntry
    from .workflow import Workflow, WorkflowPlan
    from .workflow_run import WorkflowRun, WorkflowRunStatus


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))
