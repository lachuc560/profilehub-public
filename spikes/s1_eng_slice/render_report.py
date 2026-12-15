"""Render out/REPORT.md (Vietnamese) from out/report.json. No claim is made
that report.json does not support; every verdict is computed here."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
r = json.loads((OUT / "report.json").read_text())
sha = (OUT / "report.json.sha256").read_text().split()[0]


def esc(v) -> str:
    s = "—" if v is None else (json.dumps(v, ensure_ascii=False) if isinstance(v, dict | list) else str(v))
    return s.replace("|", "\\|")


def yn(v: bool | None) -> str:
    return "—" if v is None else ("✓" if v else "✗")


L: list[str] = []
L += [
    "# S1-ENG: chuỗi dọc theo engine (Camoufox, fingerprint-chromium)",
    "",
    f"Nhãn: **{r['label']}**. Thời điểm `{r['generated_at']}`, thời gian chạy {r['duration_s']} s. "
    f"Checksum `report.json`: `{sha}`.",
    "",
    "Phạm vi: coordinator, lease và object store là **MOCK**: file cục bộ, phong bì AES-256-GCM với khóa sinh cho từng lần chạy. "
    "Proxy và trang test là **TEST-SITE** trong mạng Docker, không có proxy thật, không có tài khoản thật. "
    "Đây là bằng chứng môi trường DEV, **không qualify production x86_64** (S1b).",
    "",
    "## Kết quả theo engine",
    "",
]
engines = r["engines"]
cols = list(engines)
L.append("| Bước | " + " | ".join(cols) + " |")
L.append("| --- | " + " | ".join("---" for _ in cols) + " |")


def row(label, fn):
    L.append(f"| {label} | " + " | ".join(esc(fn(engines[c])) for c in cols) + " |")


row("Image / platform", lambda e: f"{e.get('image')} ({e.get('platform')})")
row("Build", lambda e: r["builds"].get(e["engine"]))
row("Mở lần 1 (proxy HTTP có mật khẩu)", lambda e: f"{e['steps']['open1']['event']} {e['steps']['open1'].get('seconds')} s")
row("Ghi cookie/localStorage/IndexedDB trên TEST-SITE", lambda e: e["steps"]["write"]["title"])
row("Mọi request tới site đi qua IP proxy", lambda e: yn(e["steps"]["write"]["via_proxy_only"]))
row("Overlay storage-state có IndexedDB", lambda e: yn(e["steps"]["overlay"]["has_indexeddb"]))
row("Đóng sạch (không còn process browser)", lambda e: yn(e["steps"]["close1"]["result"]["clean"]))
row("Đóng gói + mã hóa (file / byte)", lambda e: f"{e['steps']['pack']['manifest'].get('files')} / {e['steps']['pack']['manifest'].get('bytes')}")
row("Khôi phục vào volume mới", lambda e: yn(e["steps"]["restore"]["ok"]))
row("Mở lần 2 (SOCKS5 có mật khẩu)", lambda e: f"{e['steps']['open2']['event']} {e['steps']['open2'].get('seconds')} s")
row("Tab mở lại sau khôi phục", lambda e: (e["steps"]["open2"].get("payload") or {}).get("restored_tabs"))
row("Cookie lâu dài còn", lambda e: yn(e["steps"]["read"]["persistent_cookie"]))
row("Cookie phiên (session) còn", lambda e: yn(e["steps"]["read"]["session_cookie_present"]))
row("localStorage còn", lambda e: yn(e["steps"]["read"]["localStorage"]))
row("IndexedDB còn", lambda e: yn(e["steps"]["read"]["indexedDB"]))
row("Đóng sạch lần 2", lambda e: yn(e["steps"]["close2"]["result"]["clean"]))
row("Số lần đo identity (container mới)", lambda e: e.get("observations"))
row("Trường cam kết bị đổi giữa các lần", lambda e: ", ".join(e.get("unstable_committed") or []) or "0")
row("Lệch kỳ vọng/thực tế", lambda e: len([x for x in e["expected_vs_actual"] if not x["match"]]))
row("Số giá trị canvas khác nhau", lambda e: e.get("canvas_distinct_values"))
row("Cửa sổ ngoài lúc tải trang / sau 1 s", lambda e: f"{e['observed1'].get('outer')} / {e['observed1'].get('outerAfter1s')}")
row("Bộ nhớ container (1 mẫu mỗi lần)", lambda e: f"{e.get('memory_run1')} · {e.get('memory_run2')}")
L.append("")

L += ["## Kỳ vọng / thực tế (lần đo 1)", ""]
for c in cols:
    L += [f"**{c}**", "", "| Trường | Kỳ vọng (identity) | Thực tế (browser) | Khớp |", "| --- | --- | --- | --- |"]
    for x in engines[c]["expected_vs_actual"]:
        L.append(f"| {x['field']} | {esc(x['expected'])} | {esc(x['actual'])} | {yn(x['match'])} |")
    L.append("")

L += ["## Kiểm tra từ chối (fail-closed)", "", "| Kịch bản | " + " | ".join(cols) + " |",
      "| --- | " + " | ".join("---" for _ in cols) + " |"]


def neg(label, fn):
    L.append(f"| {label} | " + " | ".join(esc(fn(engines[c]) if engines[c].get("negative") else None) for c in cols) + " |")


neg("Sai mật khẩu proxy: request tới site", lambda e: e["negative"]["wrong_proxy_password"]["site_hits"])
neg("Sai mật khẩu proxy: lỗi điều hướng", lambda e: e["negative"]["wrong_proxy_password"]["navigate_error"] or "trang lỗi của bridge")
neg("Kill cứng rồi đóng gói", lambda e: "từ chối" if e["negative"]["hard_kill_then_pack"]["pack_refused"] else "ĐÓNG GÓI ĐƯỢC")
neg("Browser chết khi runner còn sống, rồi đóng gói", lambda e: ("từ chối" if e["negative"]["browser_crash_then_pack"]["pack_refused"] else "ĐÓNG GÓI ĐƯỢC") + f" (runner báo clean={((e['negative']['browser_crash_then_pack'].get('runner_reported') or {}).get('clean'))})")
neg("Identity hỏng", lambda e: e["negative"]["damaged_identity"]["code"])
neg("Identity drift (bỏ danh sách font)", lambda e: (e["negative"].get("identity_drift") or {}).get("code") or "n/a")
L.append("| Proxy chết: request tới site | " + " | ".join(esc((r['dead_proxy'].get(c) or {}).get('site_hits')) for c in cols) + " |")
cross = r["cross_engine_restore"]
L += ["", f"Khôi phục snapshot Camoufox vào runtime fingerprint-chromium: **{'bị từ chối' if cross.get('camoufox_snapshot_into_fingerprint_chromium_refused') else 'KHÔNG bị từ chối'}** ({esc(cross.get('reason'))}).", ""]

L += ["## Font đo được (tập 49 tên trong probe, cách đo độ rộng chữ)", ""]
for c in cols:
    fonts = engines[c].get("fonts_detected") or []
    L.append(f"- **{c}** ({len(fonts)}): {', '.join(fonts)}")
L.append("")

L += [
    "## Phát hiện trong lúc làm",
    "",
    "1. **Camoufox: identity phải ghim cả fingerprint gốc của fpgen.** Nếu chỉ ghim config đã resolve, thư viện vẫn sinh thêm một fingerprint ngẫu nhiên mỗi lần mở và chèn key còn thiếu (đo được: `navigator.maxTouchPoints`). Bước kiểm drift bắt được và từ chối mở; sửa bằng cách ghim `fpgen`.",
    "2. **Camoufox tải uBlock Origin bản mới nhất từ addons.mozilla.org lúc mở** nếu không loại trừ, và **tải model fpgen lúc dùng lần đầu**. Provider loại UBO; image nạp sẵn model, đã kiểm sha256. Identity sinh được trong container `--network none`.",
    "3. **Firefox qua Playwright không hỗ trợ SOCKS5 có mật khẩu** (\"Browser does not support socks5 proxy authentication\"). Camoufox dùng proxy bridge của FoxProfile cho trường hợp này.",
    "4. **File `lock` của Firefox còn lại sau khi thoát sạch** (exit code 0, cơ chế fast shutdown). \"Đóng sạch\" vì vậy được xác định bằng: context đóng không lỗi và không còn process browser. Runner ghi marker; đóng gói bắt buộc phải có marker. Kill cứng không có marker nên bị từ chối.",
    "5. **Môi trường browser rỗng làm Firefox treo lúc khởi động.** Provider dùng danh sách biến môi trường cho phép, không truyền toàn bộ env của host.",
    "6. **Sandbox Chromium cần user namespace.** Profile seccomp mặc định của Docker làm fingerprint-chromium từ chối chạy. Dùng `runtime/seccomp/browser-userns.json`: profile mặc định cộng `clone/unshare/setns/chroot`, kèm `no-new-privileges`, không dùng `--no-sandbox`. Firefox với profile mặc định chạy được nhưng mất lớp namespace của sandbox (log `CanCreateUserNamespace() ... EPERM`). Production Ubuntu 24.04 còn có hạn chế AppArmor cho user namespace, phải kiểm ở S1b.",
    "7. **Proxy test (code test của FoxProfile) trả 407 thiếu `Proxy-Authenticate`.** Chromium không bị ảnh hưởng vì bridge gửi sẵn credential, Firefox thì cần header này. Đã sửa proxy test cho đúng chuẩn.",
    "8. **fingerprint-chromium báo `window.outerWidth/outerHeight = 0x0` khi script trang chạy ngay lúc tải**, trong tab do automation mở thêm. Bảng trên có thêm số đo lại sau 1 s. Nếu giá trị sau 1 s khác 0 thì đây là hiện tượng của tab vừa mở qua giao thức điều khiển, không phải của tab người dùng mở. Vẫn cần kiểm lại khi có remote view (M3).",
    "",
    "## Giới hạn",
    "",
    "- DEV trên Docker Desktop macOS. Camoufox chạy **arm64 native**. fingerprint-chromium chạy **amd64 qua giả lập Rosetta** vì upstream không có bản Linux arm64. Không phải worker x86_64 production.",
    "- Proxy và trang test nằm trong mạng Docker (TEST-SITE); chưa có proxy thật, chưa có probe HTTPS trên domain thật (S1.2).",
    "- Coordinator/lease/store là MOCK: không có fencing, mất ACK hay commit thật (S1.3/S1.6 theo hợp đồng A-01/A-02).",
    "- Geolocation đo trên origin loopback `http://127.0.0.1` (secure context theo W3C).",
    "- Bộ nhớ là một mẫu `docker stats`, không dùng để tính slot.",
    "- Cách dò font bằng độ rộng chữ có thể bỏ sót font trùng font nền mặc định. Danh sách trên là kết quả phép đo, không phải toàn bộ font.",
    "- Cookie phiên (session) còn lại sau khi đóng và khôi phục là quan sát trên TEST-SITE. Không suy ra mọi nền tảng giữ được đăng nhập.",
    "",
    "## Manifest",
    "",
    f"- Host: `{r['host']['platform']}` · Docker `{r['host']['docker']}`",
    f"- Container runtime: {esc(r.get('runtime_container'))}",
    f"- Mạng: {esc(r['network'])}",
]
for c in cols:
    e = engines[c]
    L.append(f"- {c}: image `{e.get('image')}` id `{e.get('image_id')}`, identity checksum `{e.get('identity_checksum')}`")
L += ["- Lệnh: `PYTHONPATH=backend backend/.venv/bin/python spikes/s1_eng_slice/slice.py` rồi `python3 spikes/s1_eng_slice/render_report.py`", ""]

(OUT / "REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
print("wrote REPORT.md", hashlib.sha256((OUT / "REPORT.md").read_bytes()).hexdigest()[:12])
