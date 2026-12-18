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
"""Profile configuration helpers.

``ProfileConfiguration`` (yaml + dataclasses_json) and the dataloader-backed
config paths are resolved lazily so importing ``qall.config.paths`` -- which
every layer does -- does not pull those dependencies.
"""

from __future__ import annotations

from pathlib import Path

from typing import TYPE_CHECKING, Union

import qall.utils.lazy as _lazy

_DEFAULT_CONFIG_FILENAME = ".qall.yml"

_EXPORTS = {
    "ProfileConfiguration": "qall.config.profile_config",
    "global_config_path": "qall.config.dataloader",
    "local_config_path": "qall.config.dataloader",
}


if TYPE_CHECKING:  # pragma: no cover - static tooling only
    from .dataloader import global_config_path, local_config_path
    from .profile_config import ProfileConfiguration


def __getattr__(name: str):
    return _lazy.resolve(__name__, globals(), _EXPORTS, name)


def __dir__() -> list[str]:
    return _lazy.module_dir(globals(), _EXPORTS, _lazy.submodules(__name__))


def get_local_configuration() -> "ProfileConfiguration":
    from .dataloader import local_config_path
    from .profile_config import ProfileConfiguration

    return ProfileConfiguration.from_yaml_file(local_config_path())


def get_global_configuration() -> "ProfileConfiguration":
    from .dataloader import global_config_path
    from .profile_config import ProfileConfiguration

    return ProfileConfiguration.from_yaml_file(global_config_path())


def get_profile_configuration() -> "ProfileConfiguration":
    from .profile_config import ProfileConfiguration

    return ProfileConfiguration.from_yaml_file(_DEFAULT_CONFIG_FILENAME)


def create_default_profile_configuration(provider_name: str) -> "ProfileConfiguration":
    from .profile_config import ProfileConfiguration

    return ProfileConfiguration.create_default_configuration(
        filepath=_DEFAULT_CONFIG_FILENAME, provider_name=provider_name
    )


def get_default_profile_configuration(provider_name: str) -> "ProfileConfiguration":
    from .profile_config import ProfileConfiguration

    return ProfileConfiguration.create_default_configuration(
        filepath=None, provider_name=provider_name
    )


def create_profile_configuration(
    config: Union[str, "ProfileConfiguration"],
) -> "ProfileConfiguration":
    from .profile_config import ProfileConfiguration

    if isinstance(config, str):
        config = ProfileConfiguration.from_yaml(config)

    config.to_yaml_file(_DEFAULT_CONFIG_FILENAME)

    return config


def profile_configuration_exists() -> bool:
    path = Path(_DEFAULT_CONFIG_FILENAME)
    return path.exists()
