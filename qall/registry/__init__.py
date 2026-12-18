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
"""Block registry surface, resolved lazily (see :mod:`qall.utils.lazy`)."""

from __future__ import annotations

import sys

from typing import TYPE_CHECKING

import qall.utils.lazy as _lazy

_EXPORTS = {
    "BlockRegistry": "qall.registry.block_registry",
    "RegistryCredentials": "qall.registry.login",
    "login": "qall.registry.login",
    "logout": "qall.registry.login",
    "get_registry_login_credentials": "qall.registry.login",
    "get_logged_registry_domain": "qall.registry.login",
}

__all__ = sorted(_EXPORTS)


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .block_registry import BlockRegistry
    from .login import (
        RegistryCredentials,
        get_logged_registry_domain,
        get_registry_login_credentials,
        login,
        logout,
    )


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))


# `login` is both the exported function and the `qall.registry.login`
# submodule: keep the exported symbol reachable whatever the import order.
_lazy_symbol_names = frozenset({"login"})
sys.modules[__name__].__class__ = _lazy.LazyPackage
