

# An upgraded Windows install can hold two versions of the same distribution; clean that
# before anything imports a third-party module. Never raises (see boot.py).
from .boot import prune_once as _prune_once  # noqa: E402

try:  # pragma: no cover - depends on the install layout
    _prune_once()
except Exception:
    pass
