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
    ],
)
def test_scaleway_cudaq_worker_bell_state(
    tmp_path: Path,
    scaleway_daemon_session,
    qpu_name: str,
):
    counts = run_workflow_offload(
        tmp_path,
        f"scw_cudaq_{qpu_name.lower()}.py",
        """
        import cudaq
        import qall

        @cudaq.kernel
        def bell_2():
            q = cudaq.qvector(2)
            h(q[0])
            x.ctrl(q[0], q[1])
            mz(q)

        @qall.workflow(requirements=["cudaq"])
        def main():
            @cudaq.kernel
            def bell_1():
                q = cudaq.qvector(2)
                h(q[0])
                x.ctrl(q[0], q[1])
                mz(q)

            result = qall.sample(bell_1, shots=100)
            result = qall.sample(bell_2, shots=100)
            return {str(k): int(v) for k, v in result.items()}
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) == 100
    assert set(counts.keys()).issubset({"00", "01", "10", "11"})
