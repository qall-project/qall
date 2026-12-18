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
"""Helpers backing qall's lazily resolved public re-exports (PEP 562).

The package ``__init__`` modules used to eagerly import every submodule, so
importing any single symbol -- or the ``qall`` package itself, which the CLI
does at startup -- pulled the whole application, including heavy third-party
clients (``scaleway_qaas_client``, ``qio``/``numpy``, ``grpc``, ``docker``,
``keyring``, ``fsspec``, ...).

They now expose the exact same public names through module-level
``__getattr__``: a submodule is imported the first time one of its names is
accessed, then the resolved object is cached in the module namespace. The
public API is unchanged -- same names, same module of origin, same object
identities, same ``__all__``, same ``dir()``; only the import timing differs.
"""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import types
from typing import Iterable, Mapping

__all__ = ["LazyPackage", "module_dir", "resolve", "submodules"]


_SUBMODULE_CACHE: dict[str, frozenset[str]] = {}


def submodules(package: str) -> frozenset[str]:
    """Names of the direct submodules of ``package`` (discovered once, cached)."""
    cached = _SUBMODULE_CACHE.get(package)
    if cached is None:
        spec = importlib.util.find_spec(package)
        locations = list(spec.submodule_search_locations or ()) if spec else []
        cached = frozenset(info.name for info in pkgutil.iter_modules(locations))
        _SUBMODULE_CACHE[package] = cached
    return cached


def resolve(
    package: str,
    namespace: dict,
    exports: Mapping[str, str],
    name: str,
):
    """Resolve a lazily exported name for a package ``__getattr__``.

    ``exports`` maps each public name to the fully qualified module defining
    it. Names that are not exported are still resolved when they designate a
    direct submodule of ``package`` (``qall.core.workflow``, ``qall.object.task``,
    ...), mirroring the attribute access that the eager ``__init__`` files used
    to make available as a side effect of importing them.

    Resolved objects are cached in ``namespace`` so later lookups take the
    regular module attribute fast path. Only genuinely unknown names raise
    ``AttributeError``; genuine import failures of a dependency propagate as-is
    instead of being disguised as a missing attribute.
    """
    target = exports.get(name)
    if target is not None:
        module = importlib.import_module(target)
        value = getattr(module, name)
        namespace[name] = value
        return value

    if name in submodules(package):
        module = importlib.import_module(f"{package}.{name}")
        namespace[name] = module
        return module

    raise AttributeError(f"module {package!r} has no attribute {name!r}")


def module_dir(
    namespace: Mapping[str, object],
    exports: Mapping[str, str],
    available_submodules: Iterable[str],
) -> list[str]:
    """Return the names exposed by a lazy package module's ``__dir__``."""
    return sorted({*namespace, *exports, *available_submodules})


class LazyPackage(types.ModuleType):
    """Module type preserving exported symbols over same-named submodules.

    ``import qall.core.run`` makes the import machinery bind the ``run``
    submodule to ``qall.core.run``. Before laziness, the eager
    ``from .run import run`` in ``qall/core/__init__.py`` ran after that binding
    and left the exported *function* in place, so ``qall.core.run`` was always
    callable. This restores that invariant whatever the access order: when a
    submodule whose name is also an exported symbol gets bound on the package,
    the exported symbol wins.

    Packages opt in by assigning ``__class__`` to ``LazyPackage`` and declaring
    ``_lazy_symbol_names`` (the colliding names).
    """

    def __setattr__(self, name: str, value) -> None:
        symbol_names = self.__dict__.get("_lazy_symbol_names", ())
        if (
            name in symbol_names
            and isinstance(value, types.ModuleType)
            and value.__name__ == f"{self.__name__}.{name}"
        ):
            try:
                value = getattr(value, name)
            except AttributeError:
                pass
        super().__setattr__(name, value)
