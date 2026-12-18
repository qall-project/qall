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
"""Quantum worker surface, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "QuantumWorkerManager": "qall.provider.worker.client.qc_worker_manager",
    "QuantumWorker": "qall.provider.worker.server.qc_worker",
    "QuantumWorkerApi": "qall.provider.worker.server.grpc_server",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .client.qc_worker_manager import QuantumWorkerManager
    from .server.grpc_server import QuantumWorkerApi
    from .server.qc_worker import QuantumWorker


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))
