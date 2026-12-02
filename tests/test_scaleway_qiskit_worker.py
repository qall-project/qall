from pathlib import Path

import pytest

from .utils import run_workflow_offload, scaleway_daemon_session  # noqa: F401


@pytest.mark.integration
@pytest.mark.parametrize(
    "qpu_name",
    [
        "EMU-AER-16C-128M",
        "EMU-CUDAQ-64C-512M",
        "EMU-IBEX-12PQ-16C-128M",
        "EMU-PIONEER-17PQ-16C-128M",
        "EMU-QSIM-8C-64M",
        "EMU-GARNET-20PQ-16C-128M",
        # "QPU-GARNET-20PQ"
    ],
)
def test_scaleway_qiskit_worker_bell_state(
    tmp_path: Path,
    scaleway_daemon_session,
    qpu_name: str,
):
    counts = run_workflow_offload(
        tmp_path,
        f"scw_qiskit_{qpu_name.lower()}.py",
        """
        import qiskit
        import qall

        @qall.workflow(requirements=["qiskit"])
        def main():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.cx(0, 1)
            qc.measure([0, 1], [0, 1])
            result = qall.sample(qc, shots=10)
            return dict(result.get_counts())
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) == 100
    assert set(counts.keys()).issubset({"00", "01", "10", "11"})
