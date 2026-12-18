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
"""Workflow provider surface, with provider clients resolved lazily.

The concrete provider modules register themselves through the
``@workflow_provider`` decorator and are imported on first lookup (see
``qall.provider.workflow.decorator.get_provider_client_by_name``), so importing
this package no longer imports every provider client (and its third-party
dependencies) eagerly. The provider classes remain reachable from here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

from .decorator import workflow_provider, get_provider_client_by_name

from .provider_client import WorkflowProviderClient

_EXPORTS = {
    "ScalewayWorkflowProviderClient": (
        "qall.provider.workflow.scaleway.scaleway_provider"
    ),
    "LocalWorkflowProviderClient": "qall.provider.workflow.local.local_provider",
}

if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .local.local_provider import LocalWorkflowProviderClient
    from .scaleway.scaleway_provider import ScalewayWorkflowProviderClient


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))
