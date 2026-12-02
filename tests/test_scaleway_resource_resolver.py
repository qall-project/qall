import textwrap
import pytest

from pathlib import Path

from qall.core.provider import list_resources
from qall.object import ExecutionMode, ResourceProfile, AllowedResourceCollection
from qall.provider import get_provider_client_by_name, get_provider_login_credentials
from qall.registry import BlockRegistry
from qall.resolver import resolve_workflow_resources
from qall.specification import WorkflowSpec


@pytest.fixture(scope="module")
def scaleway_live_resources():
    creds = get_provider_login_credentials()

    if not creds or creds.provider != "scaleway" or not creds.credentials:
        pytest.skip("Skipped: not logged in to Scaleway (`qall login scaleway`).")

    client = get_provider_client_by_name("scaleway")

    if not client.login(creds.credentials):
        pytest.skip("Skipped: stored Scaleway credentials are invalid or expired.")

    resources = list_resources(
        provider_name="scaleway",
        execution_mode=ExecutionMode.classical_local_quantum_remote,
    )

    qpus = [r for r in resources if r.qpu is not None]

    if not qpus:
        pytest.skip("Skipped: no QPU resources returned by Scaleway.")

    return resources


def _compile_dag(tmp_path: Path, filename: str, source: str):
    wf_path = tmp_path / filename
    wf_path.write_text(textwrap.dedent(source), encoding="utf-8")
    spec = WorkflowSpec(wf_path)
    registry = BlockRegistry()
    dag = registry.create_workflow_dag(spec)
    return dag, registry


def _make_profile(
    strategy: str = "cheapest",
    allowed_qpus: list[str] | None = None,
) -> ResourceProfile:
    return ResourceProfile(
        provider="scaleway",
        match_strategy=strategy,
        allowed=AllowedResourceCollection(
            qpu=allowed_qpus if allowed_qpus else ["*"], cpu=["*"], gpu=["*"]
        ),
    )


@pytest.mark.integration
def test_resolver_selects_analog_qpu_for_pulser(
    tmp_path: Path, scaleway_live_resources
):
    dag, registry = _compile_dag(
        tmp_path,
        "res_pulser.py",
        """
        import pulser
        import qall

        @qall.task(min_qubits=4)
        def analog_step():
            reg = pulser.Register.square(2, spacing=5.0, prefix="q")
            seq = pulser.Sequence(reg, pulser.devices.MockDevice)
            return qall.sample(seq, shots=10)

        @qall.workflow
        def main():
            return analog_step()
        """,
    )

    assignments = resolve_workflow_resources(
        task_dag=dag,
        profile=_make_profile("cheapest"),
        available_resources=scaleway_live_resources,
        registry=registry,
    )

    qpu_assigned = [
        res for a in assignments.values() for res in a.resources if res.qpu is not None
    ]
    assert len(qpu_assigned) == 1
    assert qpu_assigned[0].qpu.modality.value == "analog"
    assert qpu_assigned[0].qpu.available_qubits >= 4


@pytest.mark.integration
def test_resolver_respects_min_qubits_constraint(
    tmp_path: Path, scaleway_live_resources
):
    qpus = [
        r
        for r in scaleway_live_resources
        if r.qpu and r.qpu.modality.value == "gate_based"
    ]
    if len(qpus) < 2:
        pytest.skip(
            "Not enough gate-based QPUs on Scaleway to test min_qubits filtering."
        )

    sorted_qubits = sorted({r.qpu.available_qubits for r in qpus})
    if len(sorted_qubits) < 2:
        pytest.skip("All gate-based QPUs share the same qubit count.")

    target_min_qubits = sorted_qubits[-1]

    dag, registry = _compile_dag(
        tmp_path,
        "res_min_qubits.py",
        f"""
        import qiskit
        import qall

        @qall.task(min_qubits={target_min_qubits})
        def large_circuit():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.measure_all()
            return qall.sample(qc, shots=10)

        @qall.workflow
        def main():
            return large_circuit()
        """,
    )

    assignments = resolve_workflow_resources(
        task_dag=dag,
        profile=_make_profile("cheapest"),
        available_resources=scaleway_live_resources,
        registry=registry,
    )

    qpu_assigned = [
        res for a in assignments.values() for res in a.resources if res.qpu is not None
    ]
    assert len(qpu_assigned) == 1
    assert qpu_assigned[0].qpu.available_qubits >= target_min_qubits


@pytest.mark.integration
def test_resolver_cheapest_vs_performance_strategy(
    tmp_path: Path, scaleway_live_resources
):
    real_qpus = [
        r.name
        for r in scaleway_live_resources
        if r.qpu and r.qpu.type.value == "physical"
    ]

    dag, registry = _compile_dag(
        tmp_path,
        "res_strategy.py",
        """
        import qiskit
        import qall

        @qall.task(min_qubits=2)
        def bell():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.cx(0, 1)
            qc.measure_all()
            return qall.sample(qc, shots=10)

        @qall.workflow
        def main():
            return bell()
        """,
    )

    cheapest_assignments = resolve_workflow_resources(
        task_dag=dag,
        profile=_make_profile("cheapest", allowed_qpus=real_qpus),
        available_resources=scaleway_live_resources,
        registry=registry,
    )
    perf_assignments = resolve_workflow_resources(
        task_dag=dag,
        profile=_make_profile("performance", allowed_qpus=real_qpus),
        available_resources=scaleway_live_resources,
        registry=registry,
    )

    cheapest_qpu = next(
        res for a in cheapest_assignments.values() for res in a.resources if res.qpu
    )
    perf_qpu = next(
        res for a in perf_assignments.values() for res in a.resources if res.qpu
    )

    cheapest_cost = (
        cheapest_qpu.price.price_per_shot
        or cheapest_qpu.price.price_per_circuit
        or cheapest_qpu.price.price_per_hour
        or 0.0
    )
    perf_cost = (
        perf_qpu.price.price_per_shot
        or perf_qpu.price.price_per_circuit
        or perf_qpu.price.price_per_hour
        or 0.0
    )

    assert cheapest_cost <= perf_cost
    assert perf_qpu.qpu.available_qubits >= cheapest_qpu.qpu.available_qubits


@pytest.mark.integration
def test_resolver_cheapest_vs_performance_strategy_emulator(
    tmp_path: Path, scaleway_live_resources
):
    real_qpus = [
        r.name
        for r in scaleway_live_resources
        if r.qpu and r.qpu.type.value == "emulator"
    ]

    dag, registry = _compile_dag(
        tmp_path,
        "res_strategy.py",
        """
        import qiskit
        import qall

        @qall.task(min_qubits=2)
        def bell():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.cx(0, 1)
            qc.measure_all()
            return qall.sample(qc, shots=10)

        @qall.workflow
        def main():
            return bell()
        """,
    )

    cheapest_assignments = resolve_workflow_resources(
        task_dag=dag,
        profile=_make_profile("cheapest", allowed_qpus=real_qpus),
        available_resources=scaleway_live_resources,
        registry=registry,
    )
    perf_assignments = resolve_workflow_resources(
        task_dag=dag,
        profile=_make_profile("performance", allowed_qpus=real_qpus),
        available_resources=scaleway_live_resources,
        registry=registry,
    )

    cheapest_qpu = next(
        res for a in cheapest_assignments.values() for res in a.resources if res.qpu
    )
    perf_qpu = next(
        res for a in perf_assignments.values() for res in a.resources if res.qpu
    )

    cheapest_cost = (
        cheapest_qpu.price.price_per_shot
        or cheapest_qpu.price.price_per_circuit
        or cheapest_qpu.price.price_per_hour
        or 0.0
    )
    perf_cost = (
        perf_qpu.price.price_per_shot
        or perf_qpu.price.price_per_circuit
        or perf_qpu.price.price_per_hour
        or 0.0
    )

    assert cheapest_cost <= perf_cost
    assert perf_qpu.qpu.available_qubits >= cheapest_qpu.qpu.available_qubits


@pytest.mark.integration
def test_resolver_raises_on_unachievable_min_qubits(
    tmp_path: Path, scaleway_live_resources
):
    dag, registry = _compile_dag(
        tmp_path,
        "res_too_many_qubits.py",
        """
        import qiskit
        import qall

        @qall.task(min_qubits=999999)
        def impossible_circuit():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.measure_all()
            return qall.sample(qc, shots=10)

        @qall.workflow
        def main():
            return impossible_circuit()
        """,
    )

    with pytest.raises(RuntimeError):
        resolve_workflow_resources(
            task_dag=dag,
            profile=_make_profile("cheapest"),
            available_resources=scaleway_live_resources,
            registry=registry,
        )


@pytest.mark.integration
def test_resolver_raises_on_incompatible_allowed_qpu(
    tmp_path: Path, scaleway_live_resources
):
    analog_qpus = [
        r.name
        for r in scaleway_live_resources
        if r.qpu and r.qpu.modality.value == "analog"
    ]

    print("analog_qpus", analog_qpus)

    if not analog_qpus:
        pytest.skip("No analog QPU available on Scaleway to test modality mismatch.")

    dag, registry = _compile_dag(
        tmp_path,
        "res_incompatible_modality.py",
        """
        import qiskit
        import qall

        @qall.task(min_qubits=2)
        def gate_circuit_on_analog():
            qc = qiskit.QuantumCircuit(2, 2)
            qc.h(0)
            qc.measure_all()
            return qall.sample(qc, shots=10)

        @qall.workflow
        def main():
            return gate_circuit_on_analog()
        """,
    )

    with pytest.raises(RuntimeError):
        resolve_workflow_resources(
            task_dag=dag,
            profile=_make_profile("cheapest", allowed_qpus=analog_qpus),
            available_resources=scaleway_live_resources,
            registry=registry,
        )
