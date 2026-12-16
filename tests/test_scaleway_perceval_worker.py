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
    pytest.skip()

    counts = run_workflow_offload(
        tmp_path,
        f"scw_perceval_{qpu_name.lower()}.py",
        """
        import perceval as pcvl
        import qall

        @qall.workflow(requirements=["perceval-quandela"])
        def main():
            circuit = pcvl.Circuit(2) // pcvl.BS()
            result = qall.sample(circuit, shots=100)
            raw = result["results"] if isinstance(result, dict) and "results" in result else result
            return {str(state): int(count) for state, count in raw.items()}
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) > 0
