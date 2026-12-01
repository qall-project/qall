from pathlib import Path

import pytest

from .utils import run_workflow_offload, scaleway_daemon_session  # noqa: F401


@pytest.mark.integration
@pytest.mark.parametrize(
    "qpu_name",
    ["EMU-FRESNEL-50PQ-64C-512M", "EMU-DISTRIQ-50PQ-64C-512M"],
)
def test_scaleway_pulser_worker_analog_sequence(
    tmp_path: Path,
    scaleway_daemon_session,
    qpu_name: str,
):
    counts = run_workflow_offload(
        tmp_path,
        f"scw_pulser_{qpu_name.lower()}.py",
        """
        import numpy as np
        import pulser
        import qall

        @qall.workflow(requirements=["pulser-core"])
        def main():
            device = qall.context["device"]
            reg = pulser.Register.square(2, spacing=5.0, prefix="q")
            seq = pulser.Sequence(reg, device)
            seq.declare_channel("rydberg", "rydberg_global")
            seq.add(pulser.Pulse.ConstantPulse(1000, np.pi, 0.0, 0.0), "rydberg")
            result = qall.sample(seq, shots=100)
            dict_result_bitstring = dict(result.final_bitstrings)
            return {str(k): int(v) for k, v in dict_result_bitstring.items()}
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, dict)
    assert sum(counts.values()) == 100
