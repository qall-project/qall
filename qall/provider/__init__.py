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
"""Workflow providers, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

import sys

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "WorkflowProviderClient": "qall.provider.workflow",
    "workflow_provider": "qall.provider.workflow",
    "get_provider_client_by_name": "qall.provider.workflow",
    "login": "qall.provider.login",
    "logout": "qall.provider.login",
    "ProviderCredentials": "qall.provider.login",
    "get_logged_provider_name": "qall.provider.login",
    "get_provider_login_credentials": "qall.provider.login",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .login import (
        ProviderCredentials,
        get_logged_provider_name,
        get_provider_login_credentials,
        login,
        logout,
    )
    from .workflow import (
        WorkflowProviderClient,
        get_provider_client_by_name,
        workflow_provider,
    )


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))


# `login` is both the exported function and the `qall.provider.login`
# submodule: keep the exported symbol reachable whatever the import order.
_lazy_symbol_names = frozenset({"login"})
sys.modules[__name__].__class__ = _lazy.LazyPackage
