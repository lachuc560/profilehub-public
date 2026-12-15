"""Stand-ins for the FoxProfile modules ProfileHub does not vendor.

FoxProfile's `src.core.logging.get_logger` and `src.core.strings.get_string`
pull in its desktop UI string table. ProfileHub keeps logging on the standard
library and renders user-facing text in its own UI, so warnings carry a code
and parameters instead of a translated sentence.
"""

import logging


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"profilehub.foxprofile.{name}")


def get_string(key: str, **params: object) -> str:
    if not params:
        return key
    return key + " " + " ".join(f"{k}={v}" for k, v in sorted(params.items()))
