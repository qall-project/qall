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
from __future__ import annotations

from dataclasses import dataclass, field

from dataclasses_json import dataclass_json


@dataclass_json
@dataclass(frozen=True)
class DataloaderEntry:
    """
    Value-only persisted representation of a dataloader inside a
    ``ProfileConfiguration`` (``profiles`` + ``dataloaders`` + ``version``).

    Keeps the YAML clean: the entry lives under the ``dataloaders:`` map keyed
    by dataloader name, so the name itself is not duplicated inside the entry.
    """

    src: str
    dst: str
    creds: dict = field(default_factory=dict)


@dataclass_json
@dataclass(frozen=True)
class Dataloader:
    """
    Binds an arbitrary user-owned object storage as a virtual POSIX filesystem
    mount point inside tasks referencing it (see ``TaskSpec.dataloaders``).

    ``creds`` holds the storage-options required by the ``fsspec`` backend of
    ``src``. Sensitive values (see
    :data:`qall.config.dataloader.SECRET_CREDENTIAL_KEYS`) are stored obfuscated
    in the configuration file and resolved from the host keyring at bind time.

    ``scope`` records which config file the dataloader was loaded from
    (``"global"`` by default; ``"local"`` for the current project's
    ``.qall.yml``).
    """

    name: str
    src: str
    dst: str
    creds: dict = field(default_factory=dict)
    scope: str = "global"
