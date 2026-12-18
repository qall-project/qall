# Copyright 2026 Scaleway
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import typer
import logging

from typing import Optional

import qall.core as core
from qall import (
    _configure_pyan_logging,
    _resolve_logging_level,
    logger as qall_logger,
)

from .artifact import artifact_cli
from .provider import provider_cli
from .registry import registry_cli
from .log import log_cli
from .workflow import workflow_cli
from .resource import resource_cli
from .checkpoint import checkpoint_cli
from .profile import config_cli
from .daemon import daemon_cli
from .task import task_cli
from .worker import worker_cli
from .dataloader import dataloader_cli
from .utils import parse_cli_args, parse_extra_args, pretty_artifact

cli = typer.Typer(
    name="qall",
    help="A python tool for modern hybrid and quantum workflows.",
    no_args_is_help=True,
)

cli.add_typer(workflow_cli)
cli.add_typer(registry_cli)
cli.add_typer(artifact_cli)
cli.add_typer(provider_cli)
cli.add_typer(config_cli)
cli.add_typer(resource_cli)
cli.add_typer(log_cli)
cli.add_typer(daemon_cli)
cli.add_typer(task_cli)
cli.add_typer(worker_cli)
cli.add_typer(checkpoint_cli)
cli.add_typer(dataloader_cli)


def _setup_logging():
    logging_level = _resolve_logging_level()

    # Root logger for third-party libraries (typer, urllib3, ...). pyan3 is
    # handled separately so its output is routed through qall's own logger.
    logging.basicConfig(level=logging_level)

    # Keep qall's own logger and the pyan3 verbosity gate in sync with the knob.
    qall_logger.setLevel(logging_level)
    _configure_pyan_logging()


_setup_logging()


@cli.command(
    "run",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": False},
)
def run(
    ctx: typer.Context,
    entrypoint: str = typer.Argument(
        ..., help="Path to the Python script containing tasks."
    ),
    local: bool = typer.Option(
        False, "--local", "-l", help="Wether to run the workflow fully locally."
    ),
    clocal: bool = typer.Option(
        False,
        "--clocal",
        "-cl",
        help="Wether to run the classical tasks of the workflow locally.",
    ),
    input_artifact_hash: Optional[str] = typer.Option(
        None,
        "--input-artifact-hash",
        "-i",
        help="The artifact's hash the entrypoint task may require to execute.",
    ),
    name: Optional[str] = typer.Option(
        None,
        "--name",
        "-n",
        help="Name of the workflow to declare. Script file name if not provided",
    ),
    version: Optional[str] = typer.Option(
        "latest", "--version", "-v", help="Version tag for the target push."
    ),
    profile: Optional[str] = typer.Option(
        None, "--profile", "-p", help="Target configuration profile name."
    ),
    allowed_qpus: Optional[list[str]] = typer.Option(
        None,
        "--allowed-qpu",
        "-q",
        help="Override allowed QPU from provided profile",
    ),
    allowed_cpus: Optional[list[str]] = typer.Option(
        None,
        "--allowed-cpu",
        "-c",
        help="Override allowed CPU from provided profile",
    ),
    allowed_gpus: Optional[list[str]] = typer.Option(
        None,
        "--allowed-gpu",
        "-g",
        help="Override allowed GPU from provided profile",
    ),
    skip_dataloader_check: bool = typer.Option(
        False,
        "--skip-dataloader-check",
        help="Skip the pre-run reachability check of the workflow's dataloaders.",
    ),
):
    """Compile, delta-push, provision hardware and run an arbitrary hybrid workflow script instantly."""

    from qall.object import ExecutionMode

    parsed_args, parsed_kwargs = parse_cli_args(ctx.args)

    if (parsed_args or parsed_kwargs) and input_artifact_hash is not None:
        raise typer.BadParameter(
            "Cannot combine CLI arguments with --input-artifact-hash."
        )

    typer.echo(f"Initiating compilation run for: {entrypoint}")

    if local and clocal:
        raise typer.BadParameter("Cannot combine CLI options --local and --clocal")

    execution_mode = ExecutionMode.remote

    if local:
        execution_mode = ExecutionMode.local
    elif clocal:
        execution_mode = ExecutionMode.classical_local_quantum_remote

    run_obj, artifacts = core.run(
        entrypoint_file=entrypoint,
        execution_mode=execution_mode,
        allowed_qpus=allowed_qpus,
        allowed_gpus=allowed_gpus,
        allowed_cpus=allowed_cpus,
        profile=profile,
        workflow_name=name,
        workflow_version=version,
        check_dataloaders=not skip_dataloader_check,
        run_args=parsed_args,
        run_kwargs=parsed_kwargs,
        run_input_artifact_hash=input_artifact_hash,
    )
    typer.echo(f"Workflow run ID: {run_obj.id}")

    # QoL: let the user launch `qall artifact show <hash>` to display the
    # actual output(s), annotated with the entrypoint task that produced them.

    if artifacts:
        typer.echo(pretty_artifact(artifacts))


@cli.command("fix")
def fix(
    entrypoint: str = typer.Argument(
        ..., help="Path to the Python script containing tasks."
    ),
):
    run_obj = core.fix_workflow_run(entrypoint=entrypoint)


@cli.command(
    "login", context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def login(
    ctx: typer.Context,  # Typer Context is mandatory to capture extra unkown arguments
    provider_name: str = typer.Argument(
        ...,
        help="Name of the cloud provider (e.g., scaleway, braket, qbraid, azure...).",
    ),
    registry_domain: Optional[str] = typer.Option(
        None,
        "--registry",
        "-r",
        help="Domain URI of the content-addressed registry server.",
    ),
):
    """
    Authenticate against a provider and optionally a Qall registry.
    Examples:
        qall login scaleway --project-id=XYZ --secret-key=ABC
        or
        qall login scaleway
        This will prompt for the required credentials interactively.
    """
    creds = parse_extra_args(ctx.args)

    try:
        client = core.get_provider_client_by_name(provider_name)
    except Exception as e:
        typer.echo(f"Error : {e}", err=True)
        raise typer.Exit(code=1)

    fields = client.get_credential_fields()

    if fields and len(fields) > 0:
        for field in fields:
            key_name = field["name"]

            if key_name not in creds or not creds[key_name]:
                creds[key_name] = typer.prompt(
                    field["prompt"],
                    hide_input=field.get("hide_input", False),
                )

    if not creds:
        typer.echo(
            "Warning: No credentials flags passed (e.g. --api-key=XYZ).",
            err=True,
        )

    try:
        if core.login_provider(provider_name=provider_name, credentials=creds):
            core.init_profile_config(
                provider_name=provider_name,
                erase_exists=False,
                generate_default_config=True,
            )
        typer.echo(f" Successfully authenticated on {provider_name}.")
    except Exception as e:
        typer.echo(f" Failed to login to {provider_name} : {e}", err=True)
        raise typer.Exit(code=1)

    if registry_domain:
        try:
            core.login_registry(registry_domain=registry_domain, credentials=creds)
            typer.echo(f" Successfully authenticated on {registry_domain}.")
        except Exception as e:
            typer.echo(f" Failed to login to {registry_domain} : {e}", err=True)
            raise typer.Exit(code=1)


@cli.command("logout")
def logout():
    old_provider = core.logout_provider()

    if old_provider:
        typer.echo(f"Dropped provider credentials successfully from {old_provider}")

    old_registry = core.logout_registry()

    if old_registry:
        typer.echo(f"Dropped provider credentials successfully from {old_registry}")

    if not old_provider and not old_registry:
        typer.echo(f"Already logout")
