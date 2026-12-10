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
from __future__ import annotations

import base58
import multibase

from dag import Block
from dag.codecs import dag_cbor

from abc import ABC, abstractmethod
from typing import Any, Tuple

# Canonical multibase encoding of every CID string qall stores as a block
# hash. Never use str(cid): py-cid >= 0.6 changed its default representation
# from base58btc ("zdpu…") to base32 ("bafy…"), which would make hashes float
# with the installed library version and break verification of blocks written
# by another environment (the daemon's task images resolve their own
# dependency versions).
_CID_ENCODING = "base58btc"


def _cid_to_string(cid: Any) -> str:
    """Stringify a CID in qall's canonical multibase (base58btc)."""
    return multibase.encode(_CID_ENCODING, bytes(cid.buffer)).decode("ascii")


def _hash_to_cid_bytes(hash_str: str) -> bytes | None:
    """Decode a hash string to raw CID bytes, accepting any multibase.

    Handles the canonical base58btc form ("zdpu…"), the py-cid 0.6+ base32
    form ("bafy…") and prefix-less CIDv0 base58 ("Qm…"). Returns None when
    the string is not a recognizable CID encoding.
    """
    try:
        return bytes(multibase.decode(hash_str))
    except Exception:
        pass

    try:
        return bytes(base58.b58decode(hash_str))
    except Exception:
        return None


class Codec(ABC):
    """
    Deterministic codec: encodes a dict to bytes and computes its hash.
    Implementations must guarantee that the same input always produces
    the same bytes — i.e. map keys must be sorted.
    """

    @abstractmethod
    def encode(self, value: dict[str, Any]) -> Tuple[str, bytes]:
        """Encode a dict to bytes deterministically."""
        raise NotImplementedError

    @abstractmethod
    def decode(self, data: bytes) -> dict[str, Any]:
        """Decode bytes back to a dict."""
        raise NotImplementedError

    @abstractmethod
    def check(self, data: bytes, expected_hash: str) -> bool:
        """Check that the hash of the decoded data matches the expected hash."""
        raise NotImplementedError


class DagCborCodec(Codec):
    """
    IPLD DAG-CBOR codec via py-ipld-dag.
    Provides deterministic CBOR encoding with CID link support.

    Hashes are canonical base58btc CID strings, but verification compares the
    raw CID bytes so a block written under one multibase representation is
    still recognized under another (see _cid_to_string).
    """

    def encode(self, value: dict[str, Any]) -> Tuple[str, bytes]:
        block = Block.encode(value=value, codec=dag_cbor.codec, version=1)
        return _cid_to_string(block.cid), block.bytes

    def decode(self, data: bytes) -> dict[str, Any]:
        block = Block.decode(data=data, codec=dag_cbor.codec, version=1)
        return block.value

    def check(self, data: bytes, expected_hash: str) -> bool:
        expected = _hash_to_cid_bytes(expected_hash)
        if expected is None:
            return False

        try:
            # Block.decode hashes the raw bytes, so the recomputed CID is
            # exact. Comparing bytes (not strings) makes the check
            # independent of the multibase representation any library
            # version happens to emit. Data that cannot be decoded at all
            # fails verification by definition.
            block = Block.decode(data=data, codec=dag_cbor.codec, version=1)
        except Exception:
            return False

        return bytes(block.cid.buffer) == expected


def get_default_codec() -> Codec:
    return DagCborCodec()


DEFAULT_CODEC: Codec = get_default_codec()
