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

"""
Unit tests for the pre-run dataloader reachability pre-flight
(``qall.core.dataloader.ensure_dataloaders_reachable``) and the shared probe
behind it (``qall.runtime.dataloader.describe_reachability``).

No object storage and no network: the probe is patched in the pre-flight tests,
and exercised against a fake filesystem (or a missing local directory) in the
probe tests.
"""

from unittest.mock import patch

import pytest

from qall.core.dataloader import ensure_dataloaders_reachable
from qall.core.exceptions import DataloaderUnreachableError
from qall.runtime.dataloader import check_reachable, describe_reachability


def _entry(name, src, credentials=None, task_hash="h"):
    """A dataloader entry shaped like ``resolve_dataloaders_by_task`` output."""
    return {
        "task_hash": task_hash,
        "name": name,
        "src": src,
        "dst": "data",
        "credentials": credentials or {},
    }


# --- pre-flight ------------------------------------------------------------


def test_no_dataloaders_is_a_noop():
    with patch("qall.core.dataloader.describe_reachability") as m_probe:
        ensure_dataloaders_reachable(None)
        ensure_dataloaders_reachable([])

    m_probe.assert_not_called()


def test_one_probe_per_distinct_dataloader():
    """A dataloader used by several tasks is probed once, not once per task."""
    entries = [
        _entry("shared", "s3://bucket/prefix", task_hash="a"),
        _entry("shared", "s3://bucket/prefix", task_hash="b"),
        _entry("other", "file:///data/other", task_hash="c"),
    ]

    with patch(
        "qall.core.dataloader.describe_reachability", return_value=None
    ) as m_probe:
        ensure_dataloaders_reachable(entries)

    assert [call.args[0] for call in m_probe.call_args_list] == [
        "s3://bucket/prefix",
        "file:///data/other",
    ]


def test_reachable_dataloaders_do_not_raise():
    entries = [_entry("bucket", "s3://bucket/prefix")]

    with patch("qall.core.dataloader.describe_reachability", return_value=None):
        ensure_dataloaders_reachable(entries)


def test_unreachable_dataloader_is_reported_with_name_src_and_hint():
    entries = [_entry("bucket", "s3://bucket/prefix")]

    with patch(
        "qall.core.dataloader.describe_reachability",
        return_value="Forbidden (HTTP 403)",
    ):
        with pytest.raises(DataloaderUnreachableError) as excinfo:
            ensure_dataloaders_reachable(entries)

    message = str(excinfo.value)
    assert "1 dataloader(s)" in message
    assert "'bucket'" in message
    assert "s3://bucket/prefix" in message
    assert "Forbidden (HTTP 403)" in message
    # The hint must tell the user how to fix it and how to opt out.
    assert "qall dataloader validate" in message
    assert "--skip-dataloader-check" in message


def test_every_unreachable_dataloader_is_reported_at_once():
    """One pass fixes them all: failures are collected, not raised one by one."""
    entries = [
        _entry("bucket", "s3://bucket/prefix", task_hash="a"),
        _entry("local", "file:///does/not/exist", task_hash="b"),
        _entry("fine", "s3://other/prefix", task_hash="c"),
    ]

    def fake_probe(src, secrets=None):
        return None if src.startswith("s3://other") else f"{src} is down"

    with patch("qall.core.dataloader.describe_reachability", side_effect=fake_probe):
        with pytest.raises(DataloaderUnreachableError) as excinfo:
            ensure_dataloaders_reachable(entries)

    message = str(excinfo.value)
    assert "2 dataloader(s)" in message
    assert "'bucket'" in message
    assert "'local'" in message
    assert "'fine'" not in message


def test_credentials_are_forwarded_to_the_probe():
    credentials = {"key": "access-key", "secret": "secret-key"}

    with patch(
        "qall.core.dataloader.describe_reachability", return_value=None
    ) as m_probe:
        ensure_dataloaders_reachable([_entry("bucket", "s3://bucket", credentials)])

    assert m_probe.call_args.args == ("s3://bucket", credentials)


def test_missing_local_source_is_unreachable(tmp_path):
    """A typo in a file:// source fails the pre-flight instead of mounting an
    empty directory (Docker silently creates a missing bind source)."""
    missing = tmp_path / "does-not-exist"

    with pytest.raises(DataloaderUnreachableError) as excinfo:
        ensure_dataloaders_reachable([_entry("local", f"file://{missing}")])

    message = str(excinfo.value)
    assert "'local'" in message
    assert str(missing) in message


# --- probe -----------------------------------------------------------------


class _FakeFS:
    """Just enough of an fsspec filesystem for the reachability probe."""

    def __init__(self, entries, payload=b"x", error=None, errors=None):
        self.entries = entries
        self.payload = payload
        self.error = error
        self.errors = errors or {}
        self.reads = []

    def ls(self, path, detail=True):
        assert path == ""
        assert detail is True
        return [dict(entry) for entry in self.entries]

    def cat_file(self, path, start=None, end=None):
        self.reads.append((path, start, end))
        if path in self.errors:
            raise self.errors[path]
        if self.error is not None:
            raise self.error
        return self.payload


def _probe(fs):
    """Runs describe_reachability against ``fs`` instead of a real backend."""
    with patch("qall.runtime.dataloader.build_fs", return_value=fs):
        return describe_reachability("s3://bucket/prefix", {})


def test_probe_reads_one_byte_of_the_first_object():
    """Listing is not enough: a 1-byte read proves GetObject is allowed."""
    fs = _FakeFS([{"name": "data.csv", "type": "file", "size": 10}])

    assert _probe(fs) is None
    assert fs.reads == [("data.csv", 0, 1)]


def test_probe_skips_directories():
    fs = _FakeFS(
        [
            {"name": "sub", "type": "directory", "size": 0},
            {"name": "data.csv", "type": "file", "size": 10},
        ]
    )

    assert _probe(fs) is None
    assert fs.reads == [("data.csv", 0, 1)]


def test_probe_stays_on_listing_when_no_object_is_available():
    """An empty (or directory-only) prefix has nothing to read: list-only."""
    for entries in ([], [{"name": "sub", "type": "directory", "size": 0}]):
        fs = _FakeFS(entries)

        assert _probe(fs) is None
        assert fs.reads == []


def test_probe_tolerates_an_untagged_directory():
    """A backend that does not tag entries must not fail on a directory."""
    fs = _FakeFS(
        [{"name": "sub", "size": 0}, {"name": "data.csv", "type": "file"}],
        errors={"sub": IsADirectoryError("is a directory")},
    )

    assert _probe(fs) is None
    assert fs.reads == [("sub", 0, 1), ("data.csv", 0, 1)]


def test_probe_reports_a_denied_read():
    """ListObjectsV2 may be allowed while GetObject is denied (403)."""
    fs = _FakeFS(
        [{"name": "data.csv", "type": "file", "size": 10}],
        error=PermissionError("Forbidden"),
    )

    assert _probe(fs) == "Forbidden"


def test_probe_reason_is_single_line_and_bounded():
    fs = _FakeFS(
        [{"name": "data.csv", "type": "file", "size": 10}],
        error=RuntimeError("first line\nsecond line " + "x" * 1000),
    )

    reason = _probe(fs)

    assert "\n" not in reason
    assert len(reason) <= 300
    assert reason.endswith("...")


def test_check_reachable_is_the_boolean_probe():
    fs = _FakeFS(
        [{"name": "data.csv", "type": "file", "size": 10}],
        error=PermissionError("Forbidden"),
    )

    with patch("qall.runtime.dataloader.build_fs", return_value=fs):
        assert check_reachable("s3://bucket/prefix", {}) is False

    with patch("qall.runtime.dataloader.build_fs", return_value=_FakeFS([])):
        assert check_reachable("s3://bucket/prefix", {}) is True
