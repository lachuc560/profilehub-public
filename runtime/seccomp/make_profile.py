"""Build runtime/seccomp/browser-userns.json from Docker's default profile.

Docker's default seccomp profile (moby/profiles, commit in docker-default.source)
only lets a container create namespaces with CAP_SYS_ADMIN. Chromium's sandbox
(and the namespace layer of Firefox's sandbox) needs an unprivileged process to
create a user namespace and chroot inside it. Measured in S1-ENG on DEV:
fingerprint-chromium refuses to start with the default profile ("Chromium
sandboxing failed"); with namespaces allowed it starts with its sandbox on.

The derived profile adds exactly one rule: allow clone, unshare, setns and
chroot without capability conditions. Everything else is Docker's default. The
alternative, --no-sandbox, removes the renderer sandbox and is not used.

    python3 runtime/seccomp/make_profile.py   # rewrites browser-userns.json
"""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent
EXPECTED_SHA256 = "6416b47770785a41ac59073cdc77d9fe98517df2799dc83ef207e622de3053f6"

raw = (HERE / "docker-default.json").read_bytes()
if hashlib.sha256(raw).hexdigest() != EXPECTED_SHA256:
    raise SystemExit("docker-default.json does not match the pinned sha256")
profile = json.loads(raw)
profile["syscalls"].append(
    {
        "names": ["clone", "unshare", "setns", "chroot"],
        "action": "SCMP_ACT_ALLOW",
        "comment": "ProfileHub: browser sandbox needs unprivileged user namespaces (see make_profile.py)",
    }
)
(HERE / "browser-userns.json").write_text(json.dumps(profile, indent=2) + "\n")
print("wrote browser-userns.json")
