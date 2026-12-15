# SECURITY-AUDIT.md — Đánh giá bảo mật (OWASP / STRIDE)

Phạm vi kiểm toán: toàn bộ `backend/profilehub/` (`security/`, `services/`, `api/`, `coordinator/`, `agent/`, `runtime/`, `engines/`, `desktop.py`, `local_mode.py`), `web/src/`, `backend/pyproject.toml` và `web/package.json`.

---

## 1. Mô hình đe dọa (STRIDE) & Ranh giới tin cậy (Trust Boundaries)

1. **Boundary A — Internet / LAN → Operator API (`/api/v1/*`)**: Dữ liệu từ trình duyệt operator (`Cookie ph_session`, `X-CSRF-Token`, `Origin`, form inputs, proxy URLs, `start_urls`).
2. **Boundary B — Private Network → Worker API (`/worker/v1/*`)**: Bearer token của worker (`phw_*` SHA-256), dữ liệu `identity`, `receipt`, `egress_ip` từ máy worker.
3. **Boundary C — Control Plane → Outbound Network (`proxy_probe.py`)**: Kết nối HTTP/SOCKS5 tới proxy do admin nhập và dịch vụ GeoIP (`ip-api.com`).
4. **Boundary D — Desktop Host (`ProxyBridge`, `LocalObjectStore`, `FileLock`, `osascript`)**: Dữ liệu cục bộ trên Windows/macOS (object keys, đường dẫn env file, loopback HTTP proxy).

### Điểm mạnh bảo mật đã kiểm chứng
- **Mã hóa Vault & Snapshot (`security/envelope.py`, `services/common.py`, `coordinator/store.py`)**: AES-256-GCM với DEK ngẫu nhiên 256-bit cho từng secret/snapshot, nonce 96-bit, gắn chặt AAD (`workspace_id|secret_id|kind` và `workspace_id|profile_id|snapshot_id|identity_version`).
- **Mật khẩu (`security/passwords.py`)**: Argon2id (`argon2-cffi`), yêu cầu tối thiểu 12 ký tự và ≥6 ký tự phân biệt, dummy-hash chống timing enumeration khi login sai email.
- **Session & CSRF (`services/auth.py`, `api/app.py`)**: Token 32-byte lưu dạng SHA-256 hash, cookie `HttpOnly` + `SameSite=Strict`, cơ chế `auth_epoch` thu hồi tức thì toàn bộ phiên khi đổi quyền/mật khẩu/khóa tài khoản.
- **SQL & Giải nén Snapshot**: Truy vấn psycopg3 tham số hóa 100%; giải nén tar dùng `filter="data"` của Python 3.12 kèm kiểm tra SHA-256.

---

## 2. Tổng hợp phát hiện & Trạng thái xử lý

### Mức độ HIGH

| ID | Lỗ hổng & Vị trí | Kịch bản khai thác | Trạng thái |
|---|---|---|---|
| **SEC-H1** | **Thiếu Rate Limiting trên MFA Verify, Confirm, Change Password, Reset MFA** (`services/auth.py:207-321`) | Kẻ tấn công có mật khẩu login lấy được phiên pre-MFA rồi brute-force mã TOTP 6 số (chấp nhận `valid_window=1`) không bị chặn. | **ĐÃ SỬA** (`mfa_limiter` 10 lần/15 phút + test trong `test_audit_fixes.py`) |
| **SEC-H2** | **SSRF, đọc body không giới hạn & giữ DB transaction trong Proxy Probe** (`services/proxy_probe.py:75-161`, `services/proxies.py:406-458`) | Admin/kẻ xâm nhập thêm proxy `127.0.0.1`, `169.254.169.254`, dải RFC1918 để dò cổng nội bộ; hoặc proxy trả về redirect / response cực lớn / lỗi non-IP gây HTTP 500 Postgres (`inet`). | **ĐÃ SỬA một phần** (chặn IP nội bộ/loopback/link-local, `allow_redirects=False`, giới hạn đọc 64 KB, kiểm tra `ipaddress.ip_address` trước khi lưu DB; **còn mở**: `check_many` vẫn giữ DB tx trong lúc probe và GeoIP mặc định vẫn dùng `http://ip-api.com`) |
| **SEC-H3** | **Cross-Workspace IDOR trên Grants, Profile Links & CLI Worker Tokens** (`services/operators.py:178-210`, `services/profiles.py:584,755`, `services/machines.py:43,183`) | Admin Workspace A xem/sửa grant hoặc thu hồi phiên của operator Workspace B, hoặc gán `group_id`/`assignee_id` khác workspace; `machines.py` cho phép admin workspace này xóa CLI worker token (`created_by IS NULL`) của worker chung/workspace khác. | **ĐÃ SỬA phần Operator & Profile** (`operators.py` & `profiles.py` kiểm tra `workspace_id`, có test regression); **còn mở**: `machines.py` cần thêm cột `workspace_id` cho `worker_credential` |
| **SEC-H4** | **OS Command Injection qua `os.system()` trên macOS** (`desktop.py:76-83`) | Đường dẫn `--env-file` hoặc `PROFILEHUB_WEB_DIR` chứa dấu nháy đơn `'` thoát khỏi chuỗi shell của `osascript`. | **ĐÃ SỬA** (chuyển sang `subprocess.run(["osascript", ...], shell=False)` truyền `argv`) |
| **SEC-H5** | **Windows Path Traversal trong `LocalObjectStore._path()`** (`coordinator/store.py:126-130`) | Key chứa `..\`, `C:\...`, `\x00` vượt qua kiểm tra `key.startswith("/")` để đọc/ghi ngoài thư mục objects trên Windows. | **ĐÃ SỬA** (chặn `\`, `:`, `\x00`, kiểm tra `resolve().is_relative_to(root)`) |

### Mức độ MEDIUM

| ID | Lỗ hổng & Vị trí | Tác động | Trạng thái |
|---|---|---|---|
| **SEC-M1** | **Thiếu CSP, HSTS, Permissions-Policy** (`api/app.py:60-74`) | Thiếu lớp phòng vệ XSS/TLS downgrade cho giao diện chứa Vault reveal. | **ĐÃ SỬA** (thêm `Content-Security-Policy`, `Permissions-Policy`, và `Strict-Transport-Security` ở `production` + `cookie_secure=True`) |
| **SEC-M2** | **Lộ Swagger/OpenAPI ở Production** (`api/app.py:48-49`) | Người chưa đăng nhập liệt kê được toàn bộ schema & endpoint `/api/v1/*`. | **ĐÃ SỬA** (`docs_url=None, openapi_url=None` khi `environment == "production"`) |
| **SEC-M3** | **Lộ mật khẩu proxy dạng plaintext trong response `POST /api/v1/proxies/bulk`** (`services/proxies.py:377-380`) | Echo nguyên văn dòng `user:pass` về HTTP JSON response. | **ĐÃ SỬA** (`_redact_proxy_line()` lọc bỏ credential trước khi trả JSON) |
| **SEC-M4** | **Không xoay Session & CSRF token khi qua MFA hoặc đổi mật khẩu** (`services/auth.py:216,246,281`) | Phiên pre-MFA bị lộ có thể được nâng cấp quyền giữ nguyên token cũ. | **ĐÃ SỬA** (`_rotate_session()` cấp `ph_session` + `ph_csrf` mới) |
| **SEC-M5** | **Nhân viên có thể tự hạ cấp MFA nếu bỏ dở `reset_mfa`** (`services/auth.py:309-315`) | `reset_mfa` tắt `mfa_enabled = false` trước khi xác nhận seed mới; staff (`mfa_required=false`) đăng nhập lại không bị hỏi TOTP. | **Còn mở (P1)** — cần migration thêm cột `pending_totp_secret_id` |
| **SEC-M6** | **`trusted_proxy_hops` / `login_rate_limit` là dead config & `_ip()` bỏ qua reverse proxy** (`config.py:59-60`, `api/app.py:85-90`) | Sau Cloudflare Tunnel/nginx, toàn bộ audit IP và rate limit ghi `127.0.0.1`; `_Limiter` nay đã dọn key khi >1000 entry. | **Sửa một phần** (đã thêm pruning bộ nhớ trong `_Limiter`; **còn mở**: nối `trusted_proxy_hops` vào `_ip()`) |
| **SEC-M7** | **Kiểm tra `Origin` bỏ qua nếu thiếu header `Origin`** (`api/app.py:63-68`) | Request không gửi `Origin` không bị chặn bởi middleware (vẫn được bảo vệ bởi `X-CSRF-Token` cho các route đã đăng nhập, nhưng `/auth/login` không có CSRF token). | **Còn mở (P2)** |
| **SEC-M8** | **`ProxyBridge` lắng nghe `127.0.0.1` không xác thực + lỗi SOCKS5 >255 / bare `\n`** (`proxy_bridge.py`) | Process khác trên cùng máy desktop có thể dùng ké proxy trả phí; hostname >255 byte gây `ValueError`, bare `\n` gây header injection, TLS upstream treo half-close. | **ĐÃ SỬA một phần** (đã chặn hostname >255 byte, bare `\r`/`\n`, drain lỗi 400/502; **còn mở**: TLS half-close & local-process auth boundary) |
| **SEC-M9** | **`start_urls` cho phép trỏ tới `localhost`/`127.0.0.1`/LAN** (`services/profiles.py:334-359`) | Staff có quyền `can_edit_config` có thể chèn URL nội bộ để trình duyệt của người khác tự mở. | **Còn mở (P2)** |

### Mức độ LOW & Phụ thuộc (Dependencies)
- **Non-ASCII cookie/CSRF header gây HTTP 500 (`services/auth.py:40-41`)**: **ĐÃ SỬA** (`encode("utf-8")`).
- **Admin tự hạ quyền hoặc hạ quyền admin cuối cùng (`services/operators.py:82-93`)**: **ĐÃ SỬA** (`cannot_demote_self`, `last_admin`).
- **Còn mở**: `local_mode.py` ghi file secret rồi mới `chmod 0600` (TOCTOU trên POSIX) và truyền password qua `psql -c`; `common.py` hardcode `KEY_VERSION = 1` (chưa xoay khóa chủ).
- **Kiểm tra lỗ hổng thư viện (`pnpm audit --prod`)**:
  - Phát hiện **2 lỗ hổng mức High** trên `react-router` (`>=7.0.0 <7.18.5`, qua `react-router-dom`): `GHSA-2rq8-3rm6-2w8f` (SSR DoS) và `GHSA-qhgm-jj2j-75wj` (turbo-stream prototype pollution). Do ProfileHub Web là **client-only SPA (không chạy React Router SSR/turbo-stream)**, rủi ro khai thác thực tế thấp nhưng vẫn nên nâng cấp `react-router` lên `>=7.18.5`.
- **Kiểm tra `backend/pyproject.toml`**:
  - `requests[socks]` nằm trong optional `[engines]` nhưng `services/proxy_probe.py` (Control Plane) import trực tiếp; `httpx` nằm trong `[dev]` nhưng `coordinator/store.py` (Worker) import trực tiếp ở runtime.
