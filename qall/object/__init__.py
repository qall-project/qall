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
from .artifact import Artifact, LocalArtifact
from .checkpoint import Checkpoint
from .task_run import TaskRun, TaskRunStatus, TaskRunOutput
from .workflow_run import WorkflowRun, WorkflowRunStatus
from .tag import Tag
from .workflow import Workflow, WorkflowPlan
from .resource import (
    Resource,
    QpuSpec,
    CpuSpec,
    GpuSpec,
    ResourcePrice,
    ResourceAvailability,
    TaskResourceAssignment,
    QpuModality,
    QpuTopology,
    QpuTechnology,
    QpuType,
    QpuHosting,
    ExecutionMode,
)
from .log import Log
from .task import (
    TaskEnvironment,
    TaskMetadata,
    TaskResource,
    TaskNode,
    TaskPayload,
    TaskDag,
)
from .resource_contraint import ClassicalResourceConstraints, QuantumResourceConstraints
from .resource_profile import (
    ResourceProfile,
    AllowedResourceCollection,
)
from .dataloader import (
    Dataloader,
    DataloaderEntry,
    DATALOADER_SCOPES,
    SECRET_CREDENTIAL_KEYS,
    credential_fields_for_protocol,
    is_remote_src,
    normalize_dst,
)
from .block import Block
from .daemon import DaemonStatus, Daemon
from .worker import (
    WorkerPayload,
    WorkerNode,
    WorkerEnvironment,
    WorkerMetadata,
    WorkerDag,
)
from .worker_entry import WorkerEntry
