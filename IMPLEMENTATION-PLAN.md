# IMPLEMENTATION-PLAN.md — Kế hoạch xử lý theo mức độ ưu tiên (P0 → P3)

Tài liệu phân tách rõ **những gì đã sửa và kiểm chứng trong phiên kiểm toán này** với **các hạng mục kỹ thuật còn lại** để hệ thống sẵn sàng vận hành production.

---

## Phần A — Đã hoàn thành & Kiểm chứng trong phiên kiểm toán này

### P0 — Đã sửa
1. **`LocalObjectStore._path` Windows Path Traversal** (`coordinator/store.py`): chặn `\`, `:`, `\x00`, kiểm tra `resolve().is_relative_to(root)`.
2. **`profiles.purge` / `empty_trash` lỗi 500 `CheckViolation`** (`services/profiles.py`): chỉ clear `source_operation_id` trên dòng `pending`, xóa `checkpoint_operation` theo thứ tự ngược phụ thuộc.
3. **`binding_conflict` kẹt vĩnh viễn** (`coordinator/core.py`, `services/proxies.py`, `services/profiles.py`): cho phép cập nhật `proxy_id` khi `binding_conflict` và tự động `recompute_state()`, đồng thời bắt luôn trường hợp proxy bị xóa mềm trong `restore()`.
4. **Kẹt maintenance lease khi `base_mismatch`** (`coordinator/core.py:572-579`): giải phóng maintenance lease khi `commit()` orphan thao tác bảo trì.
5. **`ShardxChromiumProvider` thiếu phương thức vòng đời** (`engines/shardx_chromium.py`): bổ sung `start()`, `stop()`, `diagnostics()`, `reset_web_storage()`, `web_storage_origins()` và `"lockfile"`.
6. **`DockerRuntimeBackend` crash khi `allow_direct_egress=True`** (`agent/runtime_backend.py:232-236`): xử lý `proxy=None` và `preflight` trực tiếp.
7. **Cookie hết hạn làm hỏng khôi phục overlay & proxy timeout khi mở** (`runtime/runner.py`): bỏ qua cookie hết hạn khi verify overlay (`_cookie_expired`), tự thử lại 1 lần khi preflight gặp `probe_error` thoáng qua.

### P1 — Đã sửa
8. **Bảo mật Auth & API (`services/auth.py`, `api/app.py`)**: thêm `mfa_limiter` cho `verify_mfa`/`confirm_enrollment`/`change_password`/`reset_mfa`, xoay `ph_session`+`ph_csrf` sau MFA/đổi mật khẩu, sửa `encode("utf-8")` chống 500, ẩn `/docs` & `/openapi.json` ở `production`, thêm `CSP`, `Permissions-Policy`, `HSTS`.
9. **SSRF, rò mật khẩu & race trong Proxy (`services/proxy_probe.py`, `services/proxies.py`)**: chặn private/loopback/link-local host, tắt redirect, giới hạn đọc 64 KB, kiểm tra `ipaddress` chống 500 `inet`, redact password ở `/proxies/bulk`, khóa `FOR UPDATE SKIP LOCKED` ở `_free_proxy()`, chặn gán proxy đè lên `allow_direct_egress`.
10. **IDOR đa workspace & tự hạ quyền admin (`services/operators.py`, `services/profiles.py`)**: kiểm tra `workspace_id` cho `list_grants`, `upsert_grant`, `group_id`, `assignee_id`; chặn tự hạ quyền và hạ quyền admin cuối cùng.
11. **macOS `osascript` Command Injection & Windows Lock (`desktop.py`, `platform_ops.py`, `fingerprint_chromium.py`, `native_backend.py`)**: bỏ `os.system`, chuyển `os.write` vào khối `try/except` của `FileLock`, thêm `"lockfile"` vào `fingerprint_chromium`, bắt `psutil.AccessDenied`.
12. **ProxyBridge & IPv6 (`proxy_bridge.py`, `contract.py`, `camoufox.py`)**: chặn hostname SOCKS5 >255 byte, chặn bare `\r`/`\n`, `drain()` lỗi 400/502, bọc `[host]` cho IPv6.
13. **UI/UX & RBAC Frontend (`QuickPanel.tsx`, `SettingsPage.tsx`, `main.tsx`, `CreateProfileSheet.tsx`, `CommandPalette.tsx`, `OperatorsPage.tsx`, `profiles.css`, `shell.css`)**: sửa `isAdminOperator` cho `LaunchFlags`/`AssignProxy`/`CheckProxyButton`/`align-geo`, luôn hiện nút gỡ proxy khi hết proxy trống, chống mất `ResetMfaModal` khi polling nền 5s, sửa spinner thu hồi phiên, sửa nhãn ShardX, bổ sung `/machines` vào `⌘K`, sửa token CSS và responsive `<960px`/`<768px`.

---

## Phần B — Kế hoạch xử lý tiếp theo (Chưa làm — Theo mức độ P0 → P3)

### P0 — Chặn triển khai Production / Cài đặt độc lập
1. **Xác minh & cập nhật bản dựng `shardx_chromium` Windows (`engines/shardx_chromium.py`, `engines/provision.py`)**:
   - Upstream `ShardX-Windows.zip` hiện trả về SHA-256 `a8efba3a2e086e1f...` khác mã ghim `4194a699d70dfcc5...`. Cần kiểm tra chữ ký/nguồn phát hành chính thức của tác giả ShardX trước khi cập nhật hash mới.
   - Truyền `persona` chuẩn của ShardX vào `ChromeEngine` (tránh `ChromeEngine` tạo nhầm `chrome_persona.json` và gắn cờ `--fingerprint=<random>`), đồng thời bật/truyền cấu hình `noise` hợp lệ và chỉnh sửa `arch` đúng cho macOS arm64.
2. **Hoàn thiện bản đóng gói `--local` (`desktop.py`, `local_mode.py`, `scripts/build_app_windows.py`, `installer/ProfileHub.iss`)**:
   - Nếu vẫn giữ chế độ 1 máy độc lập (`--local`), cần khởi chạy kèm `worker_app` + `agent.worker`, bỏ qua bước presign S3 hoặc dùng local stream/endpoint nội bộ thay cho `LocalObjectStore.presign()`, bổ sung `playwright`/`aiohttp`/`httpx` vào `windows-wheels.lock`, và đóng quy trình `ProfileHub.exe` khi upgrade installer. (Nếu chỉ chạy mô hình Server VPS + Desktop Agent, tắt hẳn cờ `--local` trên installer để tránh người dùng mở nhầm bản chưa chạy được.)
3. **Bật `CHECK` constraint DB & Index tải cao (Migration `0021_*.sql`)**:
   - Thêm `CHECK (NOT (allow_direct_egress AND proxy_id IS NOT NULL))`, `CHECK` cho `roaming`/`allow_host_drift`.
   - Thêm index cho `runtime`, `checkpoint_operation`, `session_snapshot(object_key)`, `profile_lease`, `worker_command((payload->>'profile_id'))`, `audit_event`.

### P1 — Cần xử lý trước khi mở rộng nhiều người dùng (10–20 nhân sự, >500 profile)
4. **Khắc phục nút thắt DB Polling & Transaction giữ kết nối**:
   - Chuyển `POST /worker/v1/poll` từ lặp DB 0.5s sang `LISTEN/NOTIFY` của PostgreSQL (hoặc tăng chu kỳ + giãn `touch()` worker lên mỗi 10–15s) và tăng `db._pool` hợp lý.
   - Tách network I/O ra khỏi `db.tx()` trong `proxies.check` / `proxies.check_many` và `cookies.export_cookies` (stream/temp file thay vì load toàn bộ tar vào RAM).
5. **Chống hạ cấp MFA & Hoàn thiện bảo mật Reverse Proxy**:
   - Thêm cột `pending_totp_secret_id` (Migration `0021`) để giữ nguyên `mfa_enabled = true` cho tới khi người dùng nhập đúng mã mới trong `confirm_enrollment`.
   - Nối `Settings.trusted_proxy_hops` vào `_ip()` của `api/app.py` để ghi đúng IP thật sau Cloudflare Tunnel / nginx.
   - Thêm cột `workspace_id` cho `worker_credential` để khóa chặt phạm vi workspace trong `services/machines.py`.
6. **Sửa lỗi vận hành Desktop & Scheduler**:
   - Loại trừ `runtime_mode = 'desktop'` khỏi `placement.close_idle()` để không tự đóng trình duyệt nhân viên đang làm việc.
   - Sửa head-of-line starvation trong `placement.place_queued()` (bỏ `break` sớm khi profile đầu hàng đợi chưa có máy khớp tài nguyên).
   - Sửa `placement.py` và `cookies.transfer()` tôn trọng `allow_host_drift = true`.
   - Bổ sung vòng lặp nền trong `WorkerDaemon` tự gửi `stop-proof` và giải phóng slot khi runtime bị fence.
   - Cập nhật `initial.py` đồng bộ lại `browser_profile.fingerprint_seed` khi Linux font check redraw seed, và truyền `egress_ip` của direct-egress về `audit_event` trên control plane.
7. **Sửa 6 test phụ thuộc POSIX trên Windows + điều tra `test_runtime_grant.py[sigterm]` (`EXIT=15`)**:
   - Xem chi tiết trong `TEST-REPORT.md`.

### P2 — Tính năng còn thiếu & Trải nghiệm vận hành
8. **Công cụ Recovery `kept-volumes`, Sao lưu & GC S3**:
   - Thêm lệnh CLI/API phục hồi dữ liệu từ `state_dir/kept-volumes/*.json`.
   - Viết script backup tự động PostgreSQL + `master.key` + S3/R2, hỗ trợ xoay khóa chủ (`KEY_VERSION` động trong `envelope.py`), và job GC dọn `session_snapshot` trạng thái `orphan`.
9. **Hoàn thiện quản lý Proxy & Audit trên UI (`ProxiesPage.tsx`, `AuditPage.tsx`, `QuickPanel.tsx`)**:
   - Nối UI gọi `PATCH /api/v1/proxies/{id}` (sửa/đổi mật khẩu proxy đang gán), dùng `POST /api/v1/proxies/bulk` thay vì lặp 200 request lẻ, thêm trường `expires_at` vào form tạo/nhập proxy.
   - Nối bộ lọc `actor_id` / `profile_id` vào `AuditPage.tsx`.
   - Nối dữ liệu kiểm tra `/ph/observe` thật vào mục "Số đo kiểm tra gần nhất" trên `QuickPanel.tsx` (hoặc gỡ bỏ khối stub).
10. **Nâng cấp `react-router` lên `>=7.18.5`** và đưa `requests[socks]`, `httpx` vào `dependencies` chính của `backend/pyproject.toml`.
11. **Nghiệm thu S1b trên Linux Docker Host (`Ubuntu 24.04`)** và xây dựng Dockerfile/systemd/healthcheck DB thật (`/api/v1/health` kiểm tra `SELECT 1`) cho Control Plane.

### P3 — Mở rộng dài hạn (M3+)
12. **M3 Remote Streaming (`/remote`) & `inject-credential`** (WebRTC/noVNC hoặc kênh điều khiển từ xa an toàn).
13. **WebSocket / SSE** thay thế HTTP polling trên Dashboard nếu quy mô >50 nhân sự đồng thời.
14. **Quản lý Extension tập trung** (nạp CRX/unpacked an toàn theo danh mục cho phép) & **Migration nâng cấp Engine Build** (chuyển đổi/re-seal profile khi nâng cấp Chromium).
15. **Bảo vệ vòng đời Windows Desktop nâng cao**: Windows Job Object giới hạn RAM/CPU cho từng profile, theo dõi RAM/CPU hiển thị lên trang `/machines`.
