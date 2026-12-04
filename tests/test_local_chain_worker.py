# Copyright 2026 Scaleway
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     [https://www.apache.org/licenses/LICENSE-2.0](https://www.apache.org/licenses/LICENSE-2.0)
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
from pathlib import Path
import pytest

from .utils import local_daemon_session, run_workflow_file  # noqa: F401

pytestmark = pytest.mark.daemon_integration


def test_chain_local_worker_end_to_end(tmp_path: Path, local_daemon_session):
    result = run_workflow_file(
        tmp_path,
        "qiskit_bell_wf.py",
        """
        from qiskit import QuantumCircuit
        import qall
        import numpy as np
        import pulser

        @qall.task(requirements=["pulser-core"])
        def quantum_pulser_stuff():
            device = qall.context["device"]
            reg = pulser.Register.square(2, spacing=5.0, prefix="q")
            seq = pulser.Sequence(reg, device)
            seq.declare_channel("rydberg", "rydberg_global")
            seq.add(pulser.Pulse.ConstantPulse(1000, np.pi, 0.0, 0.0), "rydberg")
            result = qall.sample(seq, shots=100)
            dict_result_bitstring = dict(result.final_bitstrings)
            return {str(k): int(v) for k, v in dict_result_bitstring.items()}

        @qall.task(requirements=["qiskit"])
        def quantum_stuff():
            qc = QuantumCircuit(2, 2)
            qc.h(0)
            qc.cx(0, 1)
            qc.measure([0, 1], [0, 1])
            result = qall.sample(qc, shots=100)
            return dict(result.get_counts())

        @qall.task()
        def useless():
            return (quantum_stuff(), quantum_pulser_stuff())

        @qall.workflow()
        def main():
            return useless()
        """,
    )

    assert isinstance(result, tuple)
    assert len(result) == 2
    assert all(isinstance(r, dict) for r in result)
    assert all(sum(r.values()) == 100 for r in result)
