"""Build S1_3_S1_6_evidence_v4.zip after REVIEW_V6 (§8: relevant diff, new raw regression, short status).

Contents: diffs against the v3 zip's src/ for every changed or added file;
the V6-01 raw regression (before/after the fix) and the DEV database audit;
the full backend pytest; the re-run browser suites (the runner changed);
build logs; status + S1b acceptance + ADR-003; the complete image source tree
under src/ with its manifest (so `cd src && python3 runtime/source_digest.py`
still recomputes the image label); image map; SHA256SUMS. Refuses to write
the zip if any value from the local secret files appears.

    python3 scripts/pack_evidence_v4.py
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
OUT_ZIP = ROOT.parent / "S1_3_S1_6_evidence_v4.zip"
PREV_ZIP = ROOT.parent / "S1_3_S1_6_evidence_v3.zip"

EXTRA_SRC = ["spikes/s1_6_fencing/fencing.py", "spikes/s1_6_fencing/backend.py", "spikes/s1_6_fencing/agent_proc.py",
             "spikes/s1_6_fencing/render_report.py", "spikes/s1_3e_lifecycle/lifecycle.py",
             "spikes/s1_eng_slice/slice.py", "spikes/s1_eng_slice/services.py", "runtime/build.sh", "runtime/source_digest.py",
             "runtime/seccomp/browser-userns.json", "runtime/seccomp/make_profile.py", "scripts/pack_evidence_v4.py",
             "backend/tests/conftest.py", "backend/tests/test_coordinator.py", "backend/tests/test_store.py",
             "backend/tests/test_agent.py", "backend/tests/test_runtime_grant.py", "backend/tests/test_snapshot.py",
             "backend/tests/test_engines.py", "backend/tests/test_api_m1.py", "backend/tests/test_preflight.py",
             "backend/tests/test_migration_upgrade.py", "backend/profilehub/db.py", "backend/profilehub/cli.py"]
DOCS = {
    "docs/REVIEW_V6_STATUS.md": "docs/plan/REVIEW_V6_STATUS.md",
    "docs/S1B_ACCEPTANCE.md": "docs/plan/S1B_ACCEPTANCE.md",
    "docs/REVIEW_PROMPT_V7.md": "docs/plan/REVIEW_PROMPT_V7.md",
    "docs/ADR-003-persistent-profile-snapshot.md": "docs/adr/ADR-003-persistent-profile-snapshot.md",
    "docs/REVIEW_V5_STATUS.md": "docs/plan/REVIEW_V5_STATUS.md",
    "docs/CHANGES_FROM_REVIEW.md": "docs/plan/CHANGES_FROM_REVIEW.md",
    "docs/ENGINE_STATUS.md": "docs/ENGINE_STATUS.md",
    "REPORT.md": "spikes/s1_6_fencing/REPORT.md",
}
RAW = {
    "v6_01/": "spikes/v6_01_migration/out",
    "s1_3/": "spikes/s1_3_session/out",
    "s1_6/": "spikes/s1_6_fencing/out",
    "s1_6-fingerprint_chromium/": "spikes/s1_6_fencing/out-fingerprint_chromium",
    "s1_3e/": "spikes/s1_3e_lifecycle/out",
    "s1_3e-fingerprint_chromium/": "spikes/s1_3e_lifecycle/out-fingerprint_chromium",
    "s1_3e-camoufox-first-run/": "spikes/s1_3e_lifecycle/out-camoufox-first-run",
    "build/": "spikes/build_logs",
}
SKIP_RAW = ("quarantine", "journal", "journals", "store")  # working dirs: encrypted blobs / agent state
DIFF_SUFFIXES = (".py", ".sql", ".sh", ".json")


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
                                        "image_source_sha256": j.get("image_source_sha256"),
                                        "generated_at": j.get("generated_at")}
    out["runs"] = runs
    return out


def diffs(src_now: dict[str, bytes]) -> dict[str, bytes]:
    """src/<path> in the v3 zip -> the same path now; added files diff against /dev/null."""
    out: dict[str, bytes] = {}
    with zipfile.ZipFile(PREV_ZIP) as z:
        before = {n: z.read(n) for n in z.namelist() if n.startswith("src/")}
    for arc in sorted(set(before) | set(src_now)):
        if not arc.endswith(DIFF_SUFFIXES) or arc.endswith("pack_evidence_v4.py") or arc.endswith("pack_evidence_v3.py"):
            continue
        a, b = before.get(arc), src_now.get(arc)
        if a == b:
            continue
        rel = arc[len("src/"):]
        text = "".join(difflib.unified_diff(
            (a or b"").decode().splitlines(keepends=True), (b or b"").decode().splitlines(keepends=True),
            f"v3/{rel}" if a is not None else "/dev/null", f"v4/{rel}" if b is not None else "/dev/null"))
        out[f"diff/{rel.replace('/', '__')}.diff"] = text.encode()
    return out


def main() -> int:
    files: dict[str, bytes] = {}
    sys.path.insert(0, str(ROOT / "runtime"))
    import source_digest  # noqa: E402

    inputs = source_digest.files()
    for f in inputs:
        files["src/" + f.relative_to(ROOT).as_posix()] = f.read_bytes()
    for rel in EXTRA_SRC:
        files["src/" + rel] = (ROOT / rel).read_bytes()
    manifest_lines = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(ROOT).as_posix()}" for f in inputs]
    files["source-manifest.txt"] = ("\n".join(manifest_lines) + f"\naggregate  {source_digest.digest()}\n").encode()
    files.update(diffs({k: v for k, v in files.items() if k.startswith("src/")}))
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
    print(f"wrote {OUT_ZIP} ({len(files)} files, {sum(1 for a in files if a.startswith('diff/'))} diffs)")
    return 0


README = """# Evidence v4 (sau REVIEW_V6)

Nhãn: DEV · TEST-SITE. Không qualify production (S1b trên x86_64 còn chờ, xem `docs/S1B_ACCEPTANCE.md`).
Theo REVIEW_V6 §8: diff liên quan, raw regression mới, status ngắn. Đọc trước: `docs/REVIEW_V6_STATUS.md`.

| Thư mục | Nội dung |
| --- | --- |
| `docs/REVIEW_V6_STATUS.md` | V6-01 → sửa → regression; ADR/status đã sửa; preflight; S1b |
| `diff/` | Diff mọi file source đổi hoặc thêm so với `src/` của gói v3 |
| `v6_01/` | Regression nâng Postgres thật: **trước sửa** (6 fail, tái hiện lỗi) và **sau sửa** (9 pass); audit DB DEV trước/sau migration 0006 |
| `s1_3/` | pytest đầy đủ backend (Postgres + SeaweedFS thật): `pytest.txt`, `junit.xml` |
| `s1_6*/`, `s1_3e*/` | Chạy lại hai bộ browser vì runner đổi (preflight bắt buộc): `report.json`, `.sha256`, log từng runtime |
| `s1_3e-camoufox-first-run/` | Lần chạy S1.3E Camoufox đầu tiên (25/26, lỗi đo cửa sổ cổng mạng), giữ nguyên kèm `NOTE.md` |
| `build/` | Log build hai image runtime của lần chạy này |
| `src/`, `source-manifest.txt` | Toàn bộ cây source của image + manifest (tính lại nhãn: `cd src && python3 runtime/source_digest.py`) |
| `image-map.json` | Image đã chạy: id, arch, nhãn source, so với aggregate hiện tại |
| `REPORT.md` | Báo cáo gộp dựng từ raw output |
| `SHA256SUMS` | Checksum mọi file trong gói |

Chạy lại:

    PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests/test_migration_upgrade.py -v
    PYTHONPATH=backend backend/.venv/bin/python -m pytest backend/tests -v
    PH_S16_ENGINE=camoufox|fingerprint_chromium PYTHONPATH=backend backend/.venv/bin/python spikes/s1_6_fencing/fencing.py
    PH_S13E_ENGINE=camoufox|fingerprint_chromium PYTHONPATH=backend backend/.venv/bin/python spikes/s1_3e_lifecycle/lifecycle.py

Không có mật khẩu, khóa hay cookie thật trong gói: mật khẩu proxy test sinh theo lần chạy và bị che trong log;
khóa bọc snapshot sinh theo lần chạy và không ghi ra; script đóng gói từ chối nếu thấy giá trị từ file bí mật cục bộ.
"""

if __name__ == "__main__":
    sys.exit(main())
