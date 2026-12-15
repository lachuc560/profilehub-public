"""Engine providers (ADR-004). Import a provider through `get_provider` so the
control plane does not load browser libraries it does not need."""

from __future__ import annotations

from .contract import ENGINES, BrowserEngineProvider, EngineBuild

DEFAULT_ENGINE = "aliasmode_chromium"

ENGINE_LABELS = {"fingerprint_chromium": "fingerprint-chromium",
                 "shardx_chromium": "ShardX Chromium 158",
                 "aliasmode_chromium": "Aliasmode Chromium 159",
                 "aliasmode_firefox": "Aliasmode Firefox 159",
                 "chromaphore_chromium": "Chromaphore Chromium 158"}

ENGINE_ROLES = {"fingerprint_chromium": "profiles", "shardx_chromium": "profiles",
                "aliasmode_chromium": "profiles", "aliasmode_firefox": "profiles",
                "chromaphore_chromium": "profiles"}
ROLE_LABELS = {"profiles": "Profile tài khoản"}


def get_provider(engine: str) -> BrowserEngineProvider:
    if engine == "fingerprint_chromium":
        from .fingerprint_chromium import FingerprintChromiumProvider

        return FingerprintChromiumProvider()
    if engine == "shardx_chromium":
        from .shardx_chromium import ShardxChromiumProvider

        return ShardxChromiumProvider()
    if engine == "aliasmode_chromium":
        from .aliasmode_chromium import AliasmodeChromiumProvider

        return AliasmodeChromiumProvider()
    if engine == "aliasmode_firefox":
        from .aliasmode_firefox import AliasmodeFirefoxProvider

        return AliasmodeFirefoxProvider()
    if engine == "chromaphore_chromium":
        from .chromaphore_chromium import ChromaphoreChromiumProvider

        return ChromaphoreChromiumProvider()
    raise ValueError(f"unknown engine {engine!r}; known: {', '.join(ENGINES)}")


def builds() -> dict[str, EngineBuild]:
    from .aliasmode_chromium import BUILD as ALIASMODE
    from .aliasmode_firefox import BUILD as ALIASMODE_FF
    from .chromaphore_chromium import BUILD as CHROMAPHORE
    from .fingerprint_chromium import BUILD as FPCHROMIUM
    from .shardx_chromium import BUILD as SHARDX

    return {FPCHROMIUM.engine: FPCHROMIUM, SHARDX.engine: SHARDX,
            ALIASMODE.engine: ALIASMODE, ALIASMODE_FF.engine: ALIASMODE_FF,
            CHROMAPHORE.engine: CHROMAPHORE}
