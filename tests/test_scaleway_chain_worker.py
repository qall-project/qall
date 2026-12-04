from pathlib import Path

import pytest

from .utils import run_workflow_offload, scaleway_daemon_session  # noqa: F401


@pytest.mark.integration
@pytest.mark.parametrize(
    "qpu_name",
    [
        "EMU-AER-16C-128M",
    ],
)
def test_scaleway_qiskit_worker_bell_state_in_chain(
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

        @qall.task(requirements=["qiskit"])
        def quantum_stuff():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.cx(0, 1)
            qc.measure([0, 1], [0, 1])
            result = qall.sample(qc, shots=100)
            return dict(result.get_counts())

        @qall.task()
        def useless_task_2():
            return quantum_stuff()

        @qall.task()
        def useless_task_1():
            return useless_task_2()

        @qall.workflow()
        def main():
            return useless_task_1()
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) == 100
    assert set(counts.keys()).issubset({"00", "01", "10", "11"})
