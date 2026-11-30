from pathlib import Path

import pytest

from .utils import run_workflow_offload, scaleway_daemon_session  # noqa: F401


@pytest.mark.integration
@pytest.mark.parametrize(
    "qpu_name",
    ["EMU-SAMPLING-L4", "EMU-ASCELLA-6PQ"],
)
def test_scaleway_perceval_worker_hong_ou_mandel(
    tmp_path: Path,
    scaleway_daemon_session,
    qpu_name: str,
):
    counts = run_workflow_offload(
        tmp_path,
        f"scw_perceval_{qpu_name.lower()}.py",
        """
        import perceval as pcvl
        import qall

        @qall.workflow(requirements=["perceval-quandela"])
        def main():
            circuit = pcvl.Circuit(2) // pcvl.BS()
            proc = pcvl.Processor("SLOS", circuit)
            proc.with_input(pcvl.BasicState([1, 1]))
            result = qall.sample(proc, shots=100)
            return {str(k): int(v) for k, v in dict(result).items()}
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) == 100
