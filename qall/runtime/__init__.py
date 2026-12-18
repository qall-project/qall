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
"""Runtime executors, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "ArtifactBackend": "qall.runtime.artifact_backend",
    "DaemonArtifactBackend": "qall.runtime.artifact_backend",
    "LocalArtifactBackend": "qall.runtime.artifact_backend",
    "DaemonSubtaskExecutor": "qall.runtime.subtask_executor",
    "SubtaskExecutor": "qall.runtime.subtask_executor",
    "TaskRuntimeExecutor": "qall.runtime.task_executor",
    "WorkerRuntimeExecutor": "qall.runtime.worker_executor",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .artifact_backend import (
        ArtifactBackend,
        DaemonArtifactBackend,
        LocalArtifactBackend,
    )
    from .subtask_executor import DaemonSubtaskExecutor, SubtaskExecutor
    from .task_executor import TaskRuntimeExecutor
    from .worker_executor import WorkerRuntimeExecutor


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))
