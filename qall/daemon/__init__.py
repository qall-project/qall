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
"""Daemon backends, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "DockerDaemonManager": "qall.daemon.docker_manager",
    "BaseDaemonManager": "qall.daemon.base_manager",
    "SystemdDaemonManager": "qall.daemon.systemd_manager",
    "get_daemon_manager": "qall.daemon.selector",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .base_manager import BaseDaemonManager
    from .docker_manager import DockerDaemonManager
    from .selector import get_daemon_manager
    from .systemd_manager import SystemdDaemonManager


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))
