from pathlib import Path

import pytest

from .utils import run_workflow_offload, scaleway_daemon_session  # noqa: F401


@pytest.mark.integration
@pytest.mark.parametrize(
    "qpu_name",
    [
        "EMU-QSIM-8C-64M",
        "EMU-IBEX-12PQ-16C-128M",
        "EMU-PIONEER-17PQ-16C-128M",
        "EMU-AER-16C-128M",
    ],
)
def test_scaleway_cirq_worker_bell_state(
    tmp_path: Path,
    scaleway_daemon_session,
    qpu_name: str,
):
    counts = run_workflow_offload(
        tmp_path,
        f"scw_cirq_{qpu_name.lower()}.py",
        """
        import cirq
        import qall

        @qall.workflow(requirements=["cirq-core"])
        def main():
            q0, q1 = cirq.LineQubit.range(2)
            circuit = cirq.Circuit(
                cirq.H(q0),
                cirq.CNOT(q0, q1),
                cirq.measure(q0, q1, key="m"),
            )
            result = qall.sample(circuit, shots=100)
            return {str(k): int(v) for k, v in dict(result).items()}
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) == 100
    assert set(counts.keys()).issubset({"00", "11"})
