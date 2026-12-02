from pathlib import Path

import pytest

from .utils import run_workflow_offload, scaleway_daemon_session  # noqa: F401


@pytest.mark.integration
@pytest.mark.parametrize(
    "qpu_name",
    ["EMU-DISTRIQ-50PQ-64C-512M"],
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

            if device.requires_layout:
                reg = pulser.Register.square(2, spacing=5.0).with_automatic_layout(device)
            else:
                reg = pulser.Register.square(2, spacing=5.0)

            seq = pulser.Sequence(reg, device)
            seq.declare_channel("rydberg", "rydberg_global")
            seq.add(pulser.Pulse.ConstantPulse(1000, np.pi, 0.0, 0.0), "rydberg")

            result = qall.sample(seq, shots=100)
            result_2 = qall.sample(seq, shots=50)

            dict_result_bitstring = dict(result.final_bitstrings)
            dict_result_bitstring_2 = dict(result_2.final_bitstrings)

            r_1 = {str(k): int(v) for k, v in dict_result_bitstring.items()}
            r_2 = {str(k): int(v) for k, v in dict_result_bitstring_2.items()}

            return r_1, r_2
        """,
        allowed_qpus=[qpu_name],
    )

    assert isinstance(counts, tuple)
    assert sum(counts[0].values()) == 100
    assert sum(counts[1].values()) == 50
