# Vendored from FoxProfile

- Source: https://github.com/chienbm98/foxprofile, commit `9f5ac2e823d15ac13b5dc02a8a98b5314c396fb2` (v2.3.1).
- License: MIT, see `LICENSE` in this folder (copyright chienbm98, kept unchanged).
- Pinned checkout for diffing: `profilehub/vendor/foxprofile-upstream/`.

All imports were rewritten from `chrome_engine.*` / `src.*` to `profilehub.vendor.foxprofile.*`. `_compat.py` replaces FoxProfile's `core.logging` and `core.strings`, which this package does not vendor. That module is ProfileHub code.

## File map and changes

| Here | Upstream | Lines changed (+/−, excluding import paths) | Change |
| --- | --- | --- | --- |
| `chrome_engine/release.py` | same | 0 | none |
| `chrome_engine/fetch.py` | same | 0 | none (used at image build time only) |
| `chrome_engine/probe.py` | same | 0 | none |
| `chrome_engine/geo.py` | same | 0 | none |
| `chrome_engine/proxy_bridge.py` | same | import only | `normalize_proxy` import path |
| `chrome_engine/engine.py` | same | +14 −1 | `--password-store=basic` (cookies readable after restore on another worker, ADR-003); optional pinned `geolocation` used instead of the GeoIP lookup; optional `service_workers` passed to Playwright ("block" while an overlay is applied, REVIEW_V5) |
| `chrome_engine/persona.py` | same | +23 −5 | `load` raises `PersonaError` on an unreadable/invalid file instead of returning None; `load_or_create` refuses an OS change and never regenerates a damaged persona |
| `chrome_engine/runner.py` | same | not vendored | replaced by `profilehub/runtime/runner.py` |
| `chrome_engine/tests/*` | same | `test_persona.py`: regeneration tests now assert refusal; `test_engine_unit.py`: runner install test removed (runner replaced) | |
| `browser/cookies.py` | `src/services/browser/cookies.py` | +146 −101 | Parser kept; session cookies stay session cookies (no 365-day extension); every invalid entry is reported with its position and reason, never skipped silently; SameSite=None without Secure is an error, not rewritten; stopped-profile helper subprocess removed (M5 runs imports under a maintenance lease) |
| `browser/control.py` | `src/services/browser/control.py` | 0 | none (page control; Phase 2 through a scoped broker) |
| `browser/session.py` | `src/services/browser/session.py` | import only | logger import |
| `proxy/proxy_parser.py` | `src/utils/proxy_parser.py` | 0 | none |
| `proxy/geo_check.py` | `src/services/proxy/geo_check.py` | import only | logger/strings imports |
| `tests/test_cookies.py` | `tests/test_cookies.py` | updated to the new semantics (+ new cases) | |
| `tests/test_control.py`, `tests/test_session.py` | same | import paths | `test_session` uses `profilehub.runtime.runner` |

Counted with `diff -u` against the pinned checkout on 09/10/2026.
