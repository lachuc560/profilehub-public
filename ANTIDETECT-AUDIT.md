# ANTIDETECT-AUDIT.md — Báo cáo kiểm toán tổng thể hệ thống ProfileHub

**Ngày kiểm toán:** `2026-12-03`  
**Vai trò thực hiện:** Senior Software Architect · Chromium Engineer · Security Engineer · QA Engineer  
**Phạm vi:** Toàn bộ mã nguồn `profilehub/` (Backend FastAPI, Coordinator/PostgreSQL 20 migrations, Desktop/Docker Agents, Browser Engines `fingerprint-chromium` / `shardx_chromium` / `camoufox`, ProxyBridge, React/TS Frontend, Packaging/Installer, Tests).

---

## 1. Kết luận nhanh & Mức độ sẵn sàng triển khai (Deployment Readiness)

| Mô hình triển khai | Mức độ sẵn sàng | Đánh giá cụ thể |
|---|---|---|
| **Vận hành nội bộ Windows Desktop (`fingerprint-chromium` + Control Plane Postgres/S3)** | **Sẵn sàng vận hành thử nghiệm / nhóm nhỏ (1–5 nhân sự)** | Đã chạy thực tế trên Windows với `win-sabo`, proxy SOCKS5/HTTP, lưu phiên Facebook, và **đã vá toàn bộ lỗi P0/P1** phát hiện trong đợt kiểm toán này (386/386 pytest cốt lõi pass, Vite/TSC build sạch). |
| **Vận hành Team lớn (10–20 nhân sự, >500 profile) / VPS Production** | **Chưa sẵn sàng — Cần làm P0/P1 ở `IMPLEMENTATION-PLAN.md`** | Cần bổ sung DB index tải cao (`0021`), giảm tần suất ghi DB của worker poll (`0.5s` loop), tách network I/O ra khỏi DB transaction (`proxies.check_many`), sửa `close_idle` không tắt nhầm desktop, và nối `trusted_proxy_hops`. |
| **Sử dụng `shardx_chromium` trên Windows & bản cài đặt độc lập `--local`** | **Chưa sẵn sàng (Bị chặn / Blocker)** | Upstream `ShardX-Windows.zip` lệch SHA-256 so với mã ghim; `ShardX` vẫn còn lỗi cấu hình `noise=false` và `persona=None`; bản `--local` thiếu `worker_app` + `playwright`/`aiohttp`/`httpx`. |

---

## 2. Điểm mạnh kiến trúc đã xác minh

1. **Bảo mật dữ liệu nghỉ & Chống giả mạo phiên rất bài bản**:
   - Vault mật khẩu/proxy/cookie và snapshot dùng **AES-256-GCM envelope** với DEK riêng từng bản ghi và AAD ràng buộc ngữ cảnh (`security/envelope.py`).
   - Mật khẩu operator hash bằng **Argon2id**; session token lưu dạng SHA-256; có `auth_epoch` thu hồi phiên tức thì.
   - Cơ chế **Fencing Token + Lease + Boot-clock Deadman Watchdog + Clean-Close Receipt + Write-once S3 (`If-None-Match: *`) + Quarantine** ngăn chặn hiệu quả tình trạng 2 máy cùng mở 1 profile làm hỏng dữ liệu.
2. **Cách ly trình duyệt & Chống rò rỉ WebRTC/DNS chuẩn**:
   - Mỗi profile dùng `user_data_dir` riêng, khởi chạy `--remote-debugging-pipe`, `ProxyBridge` chuyển tiếp tên miền tới upstream (không rò DNS máy thật), và ép `webrtc.ip_handling_policy` qua `Default/Preferences`.
3. **Audit Log bất biến**:
   - Bảng `audit_event` bị khóa `UPDATE`/`DELETE`/`TRUNCATE` bằng trigger PostgreSQL và tự động che khóa bí mật trước khi ghi.

---

## 3. Tổng hợp lỗi trọng yếu đã phát hiện & xử lý trong đợt kiểm toán

### Đã sửa & Kiểm chứng trực tiếp trong phiên này (20+ lỗi P0/P1/P2)
- **Data-Bricking & Lifecycle**: Sửa `profiles.purge` bị 500 `CheckViolation` trên committed `r0`; sửa `binding_conflict` kẹt vĩnh viễn; sửa kẹt maintenance lease khi `base_mismatch`; thêm kiểm tra `expires_at` ở `activate`/`begin_snapshot_operation`; sửa lỗi `runner.py` không mở lại được profile khi có cookie hết hạn và thêm retry preflight proxy; sửa `DockerRuntimeBackend` crash khi `allow_direct_egress=True`; bổ sung `"lockfile"` cho Windows Chromium.
- **Bảo mật**: Vá Windows Path Traversal ở `LocalObjectStore._path`; vá `os.system` command injection trên macOS (`desktop.py`); thêm `mfa_limiter` và xoay token sau MFA/đổi mật khẩu; chặn SSRF nội bộ & non-IP crash (`inet`) ở `proxy_probe.py`; che mật khẩu ở `/proxies/bulk`; khóa IDOR đa workspace ở `operators.py` & `profiles.py`; chặn tự hạ quyền admin cuối; bật CSP, HSTS, Permissions-Policy và ẩn OpenAPI ở production; sửa non-ASCII session header gây 500.
- **Engine & Proxy**: Bổ sung các hàm vòng đời cho `ShardxChromiumProvider`, khử trùng lặp `en-US`, sửa `_identity_summary`; sửa IPv6 `[host]` và lỗi `ProxyBridge` (hostname >255 byte, bare `\r`/`\n`, drain lỗi).
- **Frontend UI/UX**: Sửa `isAdminOperator` bị hở control admin cho `staff` ở `QuickPanel`; sửa nút gỡ proxy biến mất khi hết proxy trống; sửa `ResetMfaModal` bị phá hủy giữa chừng sau 5s; sửa nhãn ShardX, spinner thu hồi phiên, token CSS và responsive `<960px`/`<768px`.

### Blocker & Tồn đọng lớn còn lại (Chi tiết trong `IMPLEMENTATION-PLAN.md`)
1. **Upstream `ShardX-Windows.zip` lệch SHA-256** (hệ thống từ chối cài theo chính sách fail-closed).
2. **`ShardX` persona**: `ChromeEngine` vẫn tự tạo `chrome_persona.json` khi `persona=None`, các trường `noise` trong thư viện persona đều `enabled=false`.
3. **Bản cài đặt `--local`** chưa đóng gói đủ worker/scheduler/wheel để chạy độc lập không cần server.
4. **Hiệu năng ở quy mô lớn**: thiếu ~10 index DB quan trọng, `poll` lặp 0.5s gây ghi DB liên tục, `check_many`/`cookies.export` giữ DB transaction trong khi gọi mạng/đọc tar lớn.
5. **Tính năng chưa có (đã lên lộ trình M3+)**: WebSocket/SSE/SignalR, Local CDP API, Extension Manager, `kept-volumes` recovery CLI, Backup/S3 GC/Master-Key rotation, M3 Remote Streaming (`/remote` và `inject-credential` hiện đang là UI stub).

---

## 4. Bộ 6 tài liệu đầu ra đính kèm

1. [ANTIDETECT-AUDIT.md](file:///D:/Download2/auto/ProfileHub-dev-handoff-2026-12-01/profilehub/ANTIDETECT-AUDIT.md) — Báo cáo tổng quan & đánh giá sẵn sàng triển khai
2. [ARCHITECTURE.md](file:///D:/Download2/auto/ProfileHub-dev-handoff-2026-12-01/profilehub/ARCHITECTURE.md) — Sơ đồ kiến trúc, luồng dữ liệu, DB schema & khoảng trống index
3. [SECURITY-AUDIT.md](file:///D:/Download2/auto/ProfileHub-dev-handoff-2026-12-01/profilehub/SECURITY-AUDIT.md) — Đánh giá bảo mật OWASP/STRIDE, dependency audit & trạng thái vá lỗi
4. [FEATURE-MATRIX.md](file:///D:/Download2/auto/ProfileHub-dev-handoff-2026-12-01/profilehub/FEATURE-MATRIX.md) — Ma trận phân loại chức năng thực tế (14 lĩnh vực)
5. [IMPLEMENTATION-PLAN.md](file:///D:/Download2/auto/ProfileHub-dev-handoff-2026-12-01/profilehub/IMPLEMENTATION-PLAN.md) — Kế hoạch xử lý theo P0 / P1 / P2 / P3
6. [TEST-REPORT.md](file:///D:/Download2/auto/ProfileHub-dev-handoff-2026-12-01/profilehub/TEST-REPORT.md) — Kết quả build, lint, pytest (386 passed) & kiểm chứng vận hành thực tế
