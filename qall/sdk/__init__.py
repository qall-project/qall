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
"""Public SDK surface, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

import sys

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "task": "qall.sdk.decorator",
    "workflow": "qall.sdk.decorator",
    "artifact": "qall.sdk.artifact",
    "checkpoint": "qall.sdk.checkpoint",
    "run": "qall.sdk.run",
    "sample": "qall.sdk.quantum",
    "observe": "qall.sdk.quantum",
    "context": "qall.sdk.context",
}

__all__ = [
    "task",
    "workflow",
    "artifact",
    "checkpoint",
    "run",
    "sample",
    "observe",
    "context",
]


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .artifact import artifact
    from .checkpoint import checkpoint
    from .context import context
    from .decorator import task, workflow
    from .quantum import observe, sample
    from .run import run


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))


# `artifact`, `checkpoint`, `run` and `context` are both exported symbols and
# submodule names: keep the exported symbol reachable whatever the import order.
_lazy_symbol_names = frozenset({"artifact", "checkpoint", "run", "context"})
sys.modules[__name__].__class__ = _lazy.LazyPackage
