"""The persona pinned at create time must be the one that runs (review 20/11, item 4).

Before this, `_pick_persona` quietly fell back to another device when the pinned one was
missing, so a profile could present a different machine than the one written in its
identity request — and nothing noticed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from profilehub.engines.contract import IdentityInvalid, IdentityRequest
from profilehub.engines.shardx_chromium import ShardxChromiumProvider, library_dir, personas_for

LIBRARY = library_dir().is_dir()
pytestmark = pytest.mark.skipif(not LIBRARY, reason="persona library not vendored")


def _request(**kw) -> IdentityRequest:
    base = dict(target_os="windows", locale="en-US", timezone="America/New_York", seed=4242,
                device={"screen": {"width": 1920, "height": 1080}, "cores": 8, "arch": "amd64"})
    base.update(kw)
    return IdentityRequest(**base)


def test_a_pinned_persona_is_the_one_that_runs():
    provider = ShardxChromiumProvider()
    pinned = personas_for("windows")[3]
    identity = provider.generate_identity(_request(persona=pinned))
    assert identity.payload["_meta"]["library"] == pinned


def test_a_pinned_persona_that_is_not_in_the_library_is_refused():
    with pytest.raises(IdentityInvalid) as exc:
        ShardxChromiumProvider().generate_identity(_request(persona="win-does-not-exist"))
    assert "persona" in str(exc.value).lower()


def test_the_identity_check_reads_the_pinned_persona_back():
    from profilehub.coordinator.initial import _matches_request

    identity = ShardxChromiumProvider().generate_identity(_request(persona="win-uhd630"))
    profile = {"engine": identity.engine, "engine_build_id": identity.engine_build_id,
               "identity_request": {"target_os": "windows", "locale": "en-US", "timezone": "America/New_York",
                                    "persona": "win-uhd630", "device": {"screen": {"width": 1920, "height": 1080},
                                                                        "cores": 8}}}
    assert _matches_request(identity, profile) is None
    profile["identity_request"] = {**profile["identity_request"], "persona": "win-rtx4090"}
    assert _matches_request(identity, profile) == "persona"


def test_the_identity_cli_carries_the_persona(tmp_path):
    """runtime/gen_identity.py is what the agent actually runs; it must accept --persona."""
    out = subprocess.run([sys.executable, "-m", "profilehub.runtime.gen_identity", "shardx_chromium",
                          "windows", "en-US", "America/New_York", "--seed", "99", "--persona", "win-uhd630",
                          "--device", json.dumps({"screen": {"width": 1920, "height": 1080}, "cores": 8,
                                                  "arch": "amd64"})],
                         capture_output=True, text=True, timeout=120,
                         env={"PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stderr[-500:]
    identity = json.loads(out.stdout)
    assert identity["payload"]["_meta"]["library"] == "win-uhd630"
