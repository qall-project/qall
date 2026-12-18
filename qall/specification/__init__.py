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
"""Specification objects, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "TaskSpec": "qall.specification.task",
    "WorkflowSpec": "qall.specification.workflow",
    "WorkerSpec": "qall.specification.worker",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .task import TaskSpec
    from .workflow import WorkflowSpec
    from .worker import WorkerSpec


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))
