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

"""CLI tests for ``qall run``'s dataloader reachability pre-flight flag."""

from types import SimpleNamespace
from unittest.mock import patch

from typer.testing import CliRunner

from qall.cli.main import cli
from qall.object import ExecutionMode

runner = CliRunner()


def _invoke(tmp_path, *extra_args):
    entrypoint = tmp_path / "workflow.py"
    entrypoint.write_text("")

    fake_run = (SimpleNamespace(id="run-1"), [])
    with patch("qall.cli.main.core.run", return_value=fake_run) as m_run:
        result = runner.invoke(cli, ["run", str(entrypoint), "--local", *extra_args])

    return result, m_run


def test_run_checks_dataloaders_by_default(tmp_path):
    result, m_run = _invoke(tmp_path)

    assert result.exit_code == 0, result.output
    assert m_run.call_args.kwargs["check_dataloaders"] is True
    assert "Workflow run ID: run-1" in result.output


def test_run_skip_dataloader_check_flag_disables_the_preflight(tmp_path):
    result, m_run = _invoke(tmp_path, "--skip-dataloader-check")

    assert result.exit_code == 0, result.output
    assert m_run.call_args.kwargs["check_dataloaders"] is False


def test_run_forwards_the_local_execution_mode(tmp_path):
    result, m_run = _invoke(tmp_path)

    assert result.exit_code == 0, result.output
    assert m_run.call_args.kwargs["execution_mode"] == ExecutionMode.local
