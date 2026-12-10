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
Codec determinism and representation-stability tests.

Task images resolve qall's dependencies at image build time, so the
installed DAG-stack version can differ from the client's. These tests pin
the contract that makes that safe:

* ``encode()`` always emits the canonical base58btc CID string ("z…"),
  never whatever multibase the installed py-cid happens to default to;
* ``check()`` compares raw CID bytes, so a block verified under one
  representation (py-cid < 0.6, base58 "zdpu…") still verifies under another
  (py-cid >= 0.6, base32 "bafy…").
"""

import base58
import multibase

from dag import Block
from dag.codecs import dag_cbor

from qall.codec import DEFAULT_CODEC, DagCborCodec

VALUE = {
    "code": "def add(a, b):\n    return a + b\n",
    "code_format": "raw",
    "environment": {"image": "python:3.13"},
    "type": "task_payload",
}

# A real task-node block captured from a task container failing verification
# during the 2026-12-07 incident (py-cid 0.6.0 in the image, py-cid 0.5.0 on
# the client): the two hashes are the same CID (identical bytes and sha2-256
# digest) in its base58btc and base32 representations.
INCIDENT_BLOCK_HEX = (
    "a56474797065697461736b5f6e6f6465686368696c6472656ea0686d65746164617461a7"
    "646e616d65636164646470757265f564747970656d7461736b5f6d6574616461746165"
    "7265747279006a656e747279706f696e74f56b646174616c6f6164657273806c6d6178"
    "5f6475726174696f6ef6697265736f7572636573a364747970656d7461736b5f726573"
    "6f75726365677175616e74756df669636c6173736963616cf66c7061796c6f61645f68"
    "61736878317a647075417665426e55796165427a6b6f41526b5a476b46674846457067"
    "64445262583366595677675a62426d62656865"
)
INCIDENT_HASH_BASE58 = "zdpuAzVBNafaeHHwpvdKXfAMt3wK7gyd7hJzJhfbQNDncXkPM"
INCIDENT_HASH_BASE32 = "bafyreigq7dnshz2iq7abwlwhrjk3am5l3ivmtjmwvnaljmo3dzynz2m3tq"


class TestDagCborCodec:
    def test_encode_emits_canonical_base58btc(self):
        block_hash, _ = DEFAULT_CODEC.encode(VALUE)

        assert block_hash.startswith("z")
        assert len(block_hash) > 1

        # The string must decode back to the CID bytes of the block, and the
        # encoding must be exactly base58btc of those bytes (not whatever
        # multibase the installed py-cid defaults to).
        cid_bytes = multibase.decode(block_hash)
        assert cid_bytes[:4] == bytes.fromhex("01711220")  # CIDv1, dag-cbor, sha2-256
        assert block_hash == "z" + base58.b58encode(cid_bytes).decode("ascii")

    def test_encode_is_deterministic(self):
        first = DEFAULT_CODEC.encode(VALUE)
        second = DEFAULT_CODEC.encode(VALUE)

        assert first == second

    def test_encode_is_independent_of_cid_stringification(self):
        # The canonical hash must never follow str(cid): under py-cid >= 0.6
        # that is base32 ("bafy…"), under py-cid < 0.6 base58 ("zdpu…"). Both
        # must yield the same qall hash.
        block = Block.encode(value=VALUE, codec=dag_cbor.codec, version=1)
        expected = "z" + base58.b58encode(bytes(block.cid.buffer)).decode("ascii")

        assert DEFAULT_CODEC.encode(VALUE)[0] == expected

    def test_check_accepts_both_representations(self):
        _, data = DEFAULT_CODEC.encode(VALUE)
        block = Block.encode(value=VALUE, codec=dag_cbor.codec, version=1)
        cid_bytes = bytes(block.cid.buffer)

        hash58 = multibase.encode("base58btc", cid_bytes).decode("ascii")
        hash32 = multibase.encode("base32", cid_bytes).decode("ascii")

        assert DEFAULT_CODEC.check(data, hash58)
        assert DEFAULT_CODEC.check(data, hash32)

    def test_incident_block_verifies_under_both_representations(self):
        data = bytes.fromhex(INCIDENT_BLOCK_HEX)

        assert DEFAULT_CODEC.check(data, INCIDENT_HASH_BASE58)
        assert DEFAULT_CODEC.check(data, INCIDENT_HASH_BASE32)

    def test_check_rejects_mismatches(self):
        hash_a, data_a = DEFAULT_CODEC.encode(VALUE)
        hash_b, data_b = DEFAULT_CODEC.encode(
            dict(VALUE, code="def sub(a, b): return a - b\n")
        )

        assert not DEFAULT_CODEC.check(data_a, hash_b)
        assert not DEFAULT_CODEC.check(data_b, hash_a)
        assert not DEFAULT_CODEC.check(b"tampered" + data_a, hash_a)

    def test_check_returns_false_on_unparseable_hash(self):
        _, data = DEFAULT_CODEC.encode(VALUE)

        # Never raise on garbage: an unreadable hash is a failed check.
        assert not DEFAULT_CODEC.check(data, "")
        assert not DEFAULT_CODEC.check(data, "not-a-cid")
        assert not DEFAULT_CODEC.check(data, "z")  # truncated multibase
        assert not DEFAULT_CODEC.check(
            data, "QmZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ"
        )

    def test_round_trip_write_and_check(self, tmp_path):
        block_hash, data = DEFAULT_CODEC.encode(VALUE)

        block_file = tmp_path / f"{block_hash}.cbor"
        block_file.write_bytes(data)

        assert DEFAULT_CODEC.check(block_file.read_bytes(), block_hash)
        assert DEFAULT_CODEC.decode(block_file.read_bytes()) == VALUE

    def test_decode_round_trips_value(self):
        _, data = DEFAULT_CODEC.encode(VALUE)

        assert DEFAULT_CODEC.decode(data) == VALUE

    def test_default_codec_is_dag_cbor(self):
        assert isinstance(DEFAULT_CODEC, DagCborCodec)
