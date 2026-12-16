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
from enum import StrEnum
from typing import Any, Optional


class ExecutionMode(StrEnum):
    unknown = "unknown"
    local = "local"
    classical_local_quantum_remote = "classical_local_quantum_remote"
    remote = "remote"


class QpuTopology(StrEnum):
    unknown = "unknown"
    linear = "linear"
    grid = "grid"
    hexagonal = "hexagonal"
    all_to_all = "all_to_all"


class QpuType(StrEnum):
    unknown = "unknown"
    emulator = "emulator"
    physical = "physical"


class QpuHosting(StrEnum):
    unknown = "unknown"
    remote = "remote"
    on_premise = "on_premise"


class QpuTechnology(StrEnum):
    unknown = "unknown"
    continuous_photon = "continuous_photon"
    discrete_photon = "discrete_photon"
    superconducting = "superconducting"
    trapped_ion = "trapped_ion"
    neutral_atom = "neutral_atom"
    nv_diamond = "nv_diamond"
    general_purpose = "general_purpose"


class QpuModality(StrEnum):
    unknown = "unknown"
    digital = "digital"
    gate_based = "gate_based"
    linear_optic = "linear_optic"
    analog = "analog"
    digital_analog = "digital_analog"
    annealing = "annealing"


class ResourceAvailability(StrEnum):
    unknown = "unknown"
    available = "available"
    unavailable = "unavailable"
    maintenance = "maintenance"
    scarce = "scarce"


@dataclass(frozen=True)
class GpuSpec:
    gpu_count: int = 1
    vram_per_gpu_gb: int = 0
    model_name: str = ""
    network_topology: Optional[str] = None


@dataclass(frozen=True)
class CpuSpec:
    available_cores: int = 1
    available_memory_gb: int = 1
    network_bandwidth_mbps: int = 1000
    architecture: str = "x86_64"
    instruction_set: Optional[str] = None
    model_name: str = ""


@dataclass(frozen=True)
class QpuSpec:
    available_qubits: int
    max_shots: int = 10000
    max_ops: int = 10000
    provider: Optional[str] = None
    modality: QpuModality = QpuModality.unknown
    topology: QpuTopology = QpuTopology.unknown
    technology: QpuTechnology = QpuTechnology.unknown
    gateset: list[str] = field(default_factory=list)
    model_name: str = ""
    type: QpuType = QpuType.unknown
    bookable: bool = False
    mcm_support: bool = False
    reset_support: bool = False
    hosting: QpuHosting = QpuHosting.unknown


@dataclass(frozen=True)
class ResourcePrice:
    price_per_hour: float = 0.0
    price_per_shot: float = 0.0
    price_per_circuit: float = 0.0
    currency: str = "EUR"


@dataclass(frozen=True)
class Resource:
    name: str
    id: str
    provider: Optional[str] = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    description: Optional[str] = ""
    region: Optional[str] = ""
    gpu: Optional[GpuSpec] = None
    cpu: Optional[CpuSpec] = None
    qpu: Optional[QpuSpec] = None
    price: ResourcePrice = field(default_factory=ResourcePrice)
    availability: ResourceAvailability = ResourceAvailability.unknown
    compatible_workers: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TaskResourceAssignment:
    task_hash: str
    provider: str
    resources: list[Resource]
    worker_hash: Optional[str] = None

    @property
    def execution_mode(self) -> ExecutionMode:
        if not self.resources:
            return ExecutionMode.unknown

        classical_providers = {
            r.provider for r in self.resources if r.qpu is None and r.provider
        }
        quantum_providers = {
            r.provider for r in self.resources if r.qpu is not None and r.provider
        }

        has_remote_classical = any(p != "local" for p in classical_providers)
        has_remote_quantum = any(p != "local" for p in quantum_providers)

        if has_remote_classical:
            return ExecutionMode.remote
        if has_remote_quantum:
            return ExecutionMode.classical_local_quantum_remote

        return ExecutionMode.local
