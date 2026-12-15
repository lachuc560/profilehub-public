"""A desktop profile's cookies in a form that moves between machines (D3, ADR-006).

Windows encrypts the cookie store on disk with a key bound to the machine and
user that wrote it (DPAPI), so a profile directory restored on another
Windows PC opens logged out. At each clean close the runner also writes the
decrypted cookies here, inside the profile directory, which the snapshot seals
like the rest of it. On a different machine the runner drops the on-disk
store (and the machine-bound key in Local State) and loads these instead.
"""

from __future__ import annotations

FILE = "ph-cookies.json"
FORMAT = "ph-cookies/v1"
# Chromium's cookie store (Network/Cookies since M96; the old path too) and its journal.
COOKIE_STORE = ("Default/Network/Cookies", "Default/Network/Cookies-journal", "Default/Cookies",
                "Default/Cookies-journal")
