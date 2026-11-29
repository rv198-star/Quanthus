from hashlib import sha256
from pathlib import Path

import pytest

from quanthus.sentiment.shadow_input import _admit


def test_shadow_member_must_match_manifest_and_checksum(tmp_path: Path):
    member = tmp_path / "record.md"
    member.write_bytes(b"local fixture")
    checksum = sha256(member.read_bytes()).hexdigest()
    assert _admit(tmp_path, member, {"record.md": checksum}, checksum)[0] == b"local fixture"
    with pytest.raises(ValueError, match="MEMBER_DIGEST_UNBOUND"):
        _admit(tmp_path, member, {"record.md": checksum}, "0" * 64)
    member.write_bytes(b"truncated")
    with pytest.raises(ValueError, match="MEMBER_SHA256_MISMATCH"):
        _admit(tmp_path, member, {"record.md": checksum}, checksum)
