"""Build S1_3_S1_6_evidence_v2.zip for the V5 review (REVIEW_V4_FOLLOWUP §6).

Contents: changed source + diff against the previous evidence zip, tests and
raw outputs, V4 status, image <-> source mapping, SHA256SUMS. Refuses to
write the zip if any value from the local secret files appears in it.

    python3 scripts/pack_evidence_v2.py
"""

from __future__ import annotations

import difflib
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_ZIP = ROOT.parent / "S1_3_S1_6_evidence_v2.zip"
PREV_ZIP = ROOT.parent / "S1_3_S1_6_evidence.zip"

CODE = {
    "code/backend/profilehub/agent/": ["backend/profilehub/agent/__init__.py", "backend/profilehub/agent/fencing.py",
                                       "backend/profilehub/agent/journal.py", "backend/profilehub/agent/docker.py",
                                       "backend/profilehub/agent/clock.py"],
    "code/backend/profilehub/coordinator/": ["backend/profilehub/coordinator/__init__.py",
                                             "backend/profilehub/coordinator/core.py",
                                             "backend/profilehub/coordinator/store.py",
                                             "backend/profilehub/coordinator/pipeline.py"],
    "code/backend/profilehub/runtime/": ["backend/profilehub/runtime/runner.py", "backend/profilehub/runtime/grant.py",
                                         "backend/profilehub/runtime/snapshot.py", "backend/profilehub/runtime/ctl.py"],
    "code/backend/profilehub/migrations/": ["backend/profilehub/migrations/0003_lifecycle.sql",
                                            "backend/profilehub/migrations/0004_review_v4_followup.sql"],
    "code/backend/tests/": ["backend/tests/conftest.py", "backend/tests/test_coordinator.py", "backend/tests/test_store.py",
                            "backend/tests/test_agent.py", "backend/tests/test_runtime_grant.py"],
    "code/spikes/s1_6_fencing/": ["spikes/s1_6_fencing/fencing.py", "spikes/s1_6_fencing/backend.py",
                                  "spikes/s1_6_fencing/agent_proc.py", "spikes/s1_6_fencing/render_report.py"],
    "code/spikes/s1_3e_lifecycle/": ["spikes/s1_3e_lifecycle/lifecycle.py"],
    "code/spikes/s1_eng_slice/": ["spikes/s1_eng_slice/slice.py", "spikes/s1_eng_slice/services.py"],
    "code/runtime/": ["runtime/build.sh", "runtime/source_digest.py", "runtime/engines.lock",
                      "runtime/images/Dockerfile", "runtime/images/entrypoint.sh", "runtime/seccomp/browser-userns.json"],
    "code/scripts/": ["scripts/pack_evidence_v2.py"],
}
DOCS = {
    "docs/REVIEW_V4_STATUS.md": "docs/plan/REVIEW_V4_STATUS.md",
    "docs/REVIEW_PROMPT_V5.md": "docs/plan/REVIEW_PROMPT_V5.md",
    "docs/REVIEW_V4_FOLLOWUP.md": "docs/plan/REVIEW_V4_FOLLOWUP.md",
    "docs/ADR-003-persistent-profile-snapshot.md": "docs/adr/ADR-003-persistent-profile-snapshot.md",
    "docs/ADR-002-runtime-images.md": "docs/adr/ADR-002-runtime-images.md",
    "docs/CHANGES_FROM_REVIEW.md": "docs/plan/CHANGES_FROM_REVIEW.md",
    "docs/ENGINE_STATUS.md": "docs/ENGINE_STATUS.md",
    "REPORT.md": "spikes/s1_6_fencing/REPORT.md",
}
RAW = {
    "s1_3/": "spikes/s1_3_session/out",
    "s1_6/": "spikes/s1_6_fencing/out",
    "s1_6-fingerprint_chromium/": "spikes/s1_6_fencing/out-fingerprint_chromium",
    "s1_3e/": "spikes/s1_3e_lifecycle/out",
    "s1_3e-fingerprint_chromium/": "spikes/s1_3e_lifecycle/out-fingerprint_chromium",
}
# Previous evidence zip path -> current file, for the diff.
PREV_MAP = {
    "code/agent/fencing.py": "backend/profilehub/agent/fencing.py",
    "code/coordinator/core.py": "backend/profilehub/coordinator/core.py",
    "code/coordinator/store.py": "backend/profilehub/coordinator/store.py",
    "code/coordinator/pipeline.py": "backend/profilehub/coordinator/pipeline.py",
    "code/runner.py": "backend/profilehub/runtime/runner.py",
    "code/test_coordinator.py": "backend/tests/test_coordinator.py",
    "scripts/fencing.py": "spikes/s1_6_fencing/fencing.py",
    "scripts/services.py": "spikes/s1_eng_slice/services.py",
}
SKIP_RAW = ("quarantine", "journal", "journals", "store")  # working dirs: encrypted blobs / agent state


def secrets_to_scan() -> list[str]:
    vals = []
    for f in (ROOT / ".dev" / "profilehub.env", Path.home() / ".secrets" / "profilehub.env"):
        if f.exists():
            for line in f.read_text().splitlines():
                if "=" in line and not line.startswith("#"):
                    v = line.split("=", 1)[1].strip()
                    if len(v) >= 8:
                        vals.append(v)
                        if "://" in v and "@" in v:  # also the password inside a URL
                            cred = v.split("://", 1)[1].split("@", 1)[0]
                            if ":" in cred:
                                vals.append(cred.split(":", 1)[1])
    for f in (ROOT / ".dev").glob("*"):
        if f.is_file() and f.suffix in (".password", ".totp", ".key"):
            v = f.read_text().strip()
            if len(v) >= 8:
                vals.append(v)
    return [v for v in vals if len(v) >= 8]


def image_map() -> dict:
    current = subprocess.run([sys.executable, str(ROOT / "runtime" / "source_digest.py")], capture_output=True,
                             text=True, check=True).stdout.strip()
    out = {"current_source_sha256": current, "images": {}}
    for image in ("ph-runtime-camoufox:dev-arm64", "ph-runtime-fpchromium:dev-amd64"):
        r = subprocess.run(["docker", "image", "inspect", "-f",
                            '{{.Id}}|{{.Architecture}}|{{index .Config.Labels "ph.source_sha256"}}', image],
                           capture_output=True, text=True)
        if r.returncode == 0:
            iid, arch, src = r.stdout.strip().split("|")
            out["images"][image] = {"id": iid, "arch": arch, "source_sha256": src, "matches_current_source": src == current}
    runs = {}
    for prefix, d in RAW.items():
        rep = ROOT / d / "report.json"
        if rep.exists():
            j = json.loads(rep.read_text())
            runs[prefix.rstrip("/")] = {"image": j.get("image"), "image_id": j.get("image_id"),
                                        "image_source_sha256": j.get("image_source_sha256")}
    out["runs"] = runs
    return out


def main() -> int:
    files: dict[str, bytes] = {}
    for prefix, paths in CODE.items():
        for p in paths:
            files[prefix + Path(p).name] = (ROOT / p).read_bytes()
    for arc, p in DOCS.items():
        if (ROOT / p).exists():
            files[arc] = (ROOT / p).read_bytes()
    for prefix, d in RAW.items():
        base = ROOT / d
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            rel = f.relative_to(base)
            if f.is_file() and rel.parts[0] not in SKIP_RAW and f.name != ".DS_Store":
                files[prefix + rel.as_posix()] = f.read_bytes()
    if PREV_ZIP.exists():
        with zipfile.ZipFile(PREV_ZIP) as z:
            for old, new in PREV_MAP.items():
                a = z.read(old).decode().splitlines(keepends=True)
                b = (ROOT / new).read_text().splitlines(keepends=True)
                files[f"diff/{new.replace('/', '__')}.diff"] = "".join(
                    difflib.unified_diff(a, b, f"previous/{old}", f"current/{new}")).encode()
    files["image-map.json"] = json.dumps(image_map(), indent=2).encode()
    files["README.md"] = README.encode()
    leaks = [arc for arc, data in files.items() for v in secrets_to_scan() if v.encode() in data]
    if leaks:
        print("REFUSED: secret values found in", sorted(set(leaks)))
        return 1
    sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {arc}\n" for arc, data in sorted(files.items()))
    files["SHA256SUMS"] = sums.encode()
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, data in sorted(files.items()):
            z.writestr(arc, data)
    print(f"wrote {OUT_ZIP} ({len(files)} files)")
    return 0


README = """# S1.3 + S1.3E + S1.6 evidence v2 (sau REVIEW_V4_FOLLOWUP)

Nhãn: DEV · TEST-SITE. Không qualify production (S1b trên x86_64 còn chờ).

| Thư mục | Nội dung |
| --- | --- |
| `REPORT.md` | Báo cáo gộp (tiếng Việt) dựng từ raw output |
| `docs/REVIEW_V4_STATUS.md` | Lỗi reviewer → sửa → tên test → còn lại; trạng thái V4-01…06 |
| `docs/REVIEW_PROMPT_V5.md` | Câu hỏi cho vòng review này |
| `s1_3/` | pytest đầy đủ (Postgres + SeaweedFS thật): `pytest.txt`, `junit.xml` |
| `s1_6/`, `s1_6-fingerprint_chromium/` | Fencing với container thật + tiến trình agent thật: `report.json`, `report.json.sha256`, log từng runtime |
| `s1_3e/`, `s1_3e-fingerprint_chromium/` | Vòng đời phiên đầu-cuối từng engine (overlay, full, receipt, handoff, crash, khôi phục full + overlay) |
| `code/` | File đã đổi/thêm, theo đường dẫn repo |
| `diff/` | Unified diff so với `S1_3_S1_6_evidence.zip` (vòng trước) cho các file có trong gói cũ |
| `image-map.json` | Image đã chạy: id, arch, nhãn `ph.source_sha256`, so với digest source hiện tại (`code/runtime/source_digest.py`) |
| `SHA256SUMS` | Checksum mọi file trong gói |

Chạy lại (cần Docker, Postgres dev, SeaweedFS dev, hai image runtime):

    PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests -v
    PH_S16_ENGINE=camoufox PYTHONPATH=backend backend/.venv/bin/python spikes/s1_6_fencing/fencing.py
    PH_S16_ENGINE=fingerprint_chromium PYTHONPATH=backend backend/.venv/bin/python spikes/s1_6_fencing/fencing.py
    PH_S17_ENGINE=camoufox PYTHONPATH=backend backend/.venv/bin/python spikes/s1_3e_lifecycle/lifecycle.py   (biến môi trường giữ tên cũ PH_S17_ENGINE như lúc chạy)
    PH_S17_ENGINE=fingerprint_chromium PYTHONPATH=backend backend/.venv/bin/python spikes/s1_3e_lifecycle/lifecycle.py

Không có mật khẩu, khóa hay cookie thật trong gói: mật khẩu proxy test sinh theo lần chạy và bị che trong log,
khóa bọc snapshot sinh theo lần chạy và không ghi ra; script đóng gói từ chối nếu thấy giá trị từ file bí mật cục bộ.
"""

if __name__ == "__main__":
    sys.exit(main())
