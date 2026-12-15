"""Generate one identity inside the runtime image of its engine.

    python -m profilehub.runtime.gen_identity <engine> <target_os> <locale> <timezone> \
        [--lat=.. --lon=.. --accuracy=..] [--seed=..] [--brand=Chrome] [--device=<json>]

Prints the canonical identity JSON on stdout. Used by the control plane when a
profile is created (or by an audited migration), never at launch.
"""

from __future__ import annotations

import argparse
import json
import sys

from ..engines import get_provider
from ..engines.contract import EngineError, Geolocation, IdentityRequest


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gen_identity")
    parser.add_argument("engine")
    parser.add_argument("target_os", choices=("windows", "macos", "linux"))
    parser.add_argument("locale")
    parser.add_argument("timezone")
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lon", type=float)
    parser.add_argument("--accuracy", type=float, default=50.0)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--brand")
    parser.add_argument("--device", type=json.loads, help="device preset (engines/devices.py), JSON")
    parser.add_argument("--persona", help="ShardX: the captured device pinned at create time")
    args = parser.parse_args(argv)
    geo = Geolocation(args.lat, args.lon, args.accuracy) if args.lat is not None and args.lon is not None else None
    request = IdentityRequest(
        target_os=args.target_os,
        locale=args.locale,
        timezone=args.timezone,
        geolocation=geo,
        seed=args.seed,
        brand=args.brand,
        device=args.device,
        persona=args.persona,
    )
    try:
        identity = get_provider(args.engine).generate_identity(request)
    except EngineError as e:
        print(json.dumps({"error": e.code, "message": str(e)}), file=sys.stderr)
        return 2
    print(json.dumps({**identity.canonical(), "checksum": identity.checksum}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
