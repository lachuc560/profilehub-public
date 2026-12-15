# FEATURE-MATRIX.md — Ma trận tính năng thực tế (Không đánh giá theo giao diện)

Bảng dưới đây phân loại **đúng năng lực chạy thực tế** sau khi đọc source code backend, agent, runner, database và kiểm tra trực tiếp các nút trên UI.

| Lĩnh vực | Chức năng | Trạng thái | Bằng chứng & Ghi chú thực tế |
|---|---|---|---|
| **1. Kiến trúc & Triển khai** | Control Plane + Worker API tách biệt | **Hoàn thiện** | `api/app.py` (61+ routes), `api/worker_app.py` (18 routes), Postgres 16 + S3/SeaweedFS. |
| | Desktop Agent Windows / macOS (`NativeRuntimeBackend`) | **Hoàn thiện (có giới hạn)** | Chạy thực tế trên Windows (`win-sabo` + `fpc-148`) với proxy SOCKS5 và snapshot r0→r19. Thiếu giới hạn RAM/CPU trên desktop và thiếu thu hồi `kept-volumes`. |
| | Linux Docker Worker (`DockerRuntimeBackend`) | **Một phần** | Đầy đủ isolation (`seccomp`, `cap-drop=ALL`, Xvfb), **đã sửa** lỗi crash `allow_direct_egress`. Chưa nghiệm thu S1b trên Ubuntu 24.04 thực tế. |
| | Bản cài đặt độc lập `--local` (`ProfileHub.exe` / `.app`) | **Đang lỗi / Thiếu** | `desktop.py` chỉ bật `api.app`, không có `worker_app`, scheduler, `LocalObjectStore.presign()` hay wheel `playwright`/`aiohttp`/`httpx`. |
| **2. Profile Manager & Vòng đời** | CRUD, lọc, tìm kiếm, thư mục (Groups), batch create, bulk | **Hoàn thiện** | `services/profiles.py`, `Sidebar.tsx`, `ProfilesPage.tsx`. Đã sửa lỗi `purge` (500 `CheckViolation`) và `binding_conflict` kẹt vĩnh viễn. |
| | Lease, Fencing Token, Clean-Close Receipt, Checkpoint tự động | **Hoàn thiện (có lỗi nhỏ)** | `coordinator/core.py`, `agent/fencing.py`. Đã sửa lỗi maintenance lease kẹt khi `base_mismatch` và thiếu check `expires_at` ở `activate`/`begin_snapshot_operation`. Vẫn thiếu auto stop-proof khi bị fence. |
| | Hàng đợi & Idle Auto-Close (`placement.py`) | **Một phần (còn lỗi)** | Server queue bị head-of-line starvation; `close_idle` có thể tắt nhầm profile desktop đang mở nếu tab web đóng >30 phút. |
| | Xóa vĩnh viễn (`purge`) & Khôi phục (`restore`) | **Hoàn thiện** | Đã sửa `purge` với committed `r0` và `restore` khi proxy bị xóa. Giữ nguyên bảo vệ bất biến `operation_artifact`. |
| **3. Chromium Engine & Launcher** | `fingerprint-chromium` 148 | **Hoàn thiện** | Chạy thật trên Windows với `--fingerprint=<seed>`, `Default/Preferences` WebRTC policy, proxy bridge. Đã bổ sung `"lockfile"` cho Windows và bỏ qua cookie hết hạn khi mở lại. |
| | `shardx_chromium` 157/158 | **Đang lỗi ở nhiều điểm** | **Đã sửa** thiếu `start`/`stop`/`diagnostics`/`reset_web_storage`/`web_storage_origins`, sửa trùng lặp `en-US`, sửa `_identity_summary`. **Còn mở**: upstream `ShardX-Windows.zip` lệch SHA-256; noise `enabled=false`; `persona=None` gọi vào `ChromeEngine` làm rò `chrome_persona.json`. |
| | `camoufox` 156 | **Tạm dừng tạo mới** | Có provider đầy đủ cho Linux container (`cli.py:39` đặt paused cho profile mới). |
| **4. Fingerprint & Quyền riêng tư** | WebRTC leak policy & Remote DNS (`socks5h` / `ProxyBridge`) | **Hoàn thiện** | `disable_non_proxied_udp` qua proxy, `ProxyBridge` gửi domain tới upstream. |
| | Độ khớp múi giờ / ngôn ngữ (`align_geo` & cảnh báo lệch) | **Hoàn thiện** | `proxies.geo_warnings()`, `profiles.align_geo()` (đã sửa lưu `exit_ip` vào audit). |
| | Bảng chẩn đoán Fingerprint trực tiếp trên UI (`QuickPanel`) | **UI Stub / Thiếu** | `QuickPanel.tsx:722-731` ("Số đo kiểm tra gần nhất") là EmptyState cứng; runner có `/ph/observe` nhưng chưa nối ra API/UI. |
| | Chống Seed trùng sau khi redraw Linux font | **Một phần** | `fingerprint_chromium.py` redraw seed nhưng `initial.py` chưa cập nhật lại `browser_profile.fingerprint_seed`. |
| **5. Proxy Manager** | HTTP / HTTPS / SOCKS5 + Auth + ProxyBridge | **Hoàn thiện** | Hỗ trợ đủ 3 giao thức. Đã sửa IPv6 bracket `[host]` và lỗi `ProxyBridge` domain >255 / bare `\n`. |
| | Nhập hàng loạt (`bulk`), gán 1-1, kiểm tra IP thực tế (`proxy_probe`) | **Hoàn thiện** | Đã sửa lộ password ở `/proxies/bulk`, SSRF nội bộ, lỗi 500 captive portal, race `SKIP LOCKED`, và xung đột `allow_direct_egress`. **Còn mở**: UI chưa nối `PATCH /proxies/{id}`, chưa dùng `/proxies/bulk` (đang lặp gọi lẻ), thiếu trường `expires_at` trên form. |
| **6. Cách ly dữ liệu giữa Profile** | `user_data_dir` riêng, mã hóa AES-256-GCM từng snapshot | **Hoàn thiện** | Mỗi profile một thư mục/volume tách biệt hoàn toàn. |
| | Cookie, localStorage, IndexedDB, Portable Cookies (D3) | **Hoàn thiện (có giới hạn)** | Đã sửa lỗi cookie hết hạn không mở lại được. Giới hạn: IndexedDB encoded values bị chặn; transfer Windows/macOS làm mất `Login Data`/`Web Data` do bỏ `os_crypt`; CHIPS `partitionKey` chưa tách khóa khi verify. |
| | Cache API / Service Worker CacheStorage | **Cố ý loại trừ** | `CacheStorage` không pack; `WebStorage` bị reset khi áp overlay. |
| | Extension Manager (cài đặt / đồng bộ / phân phối CRX) | **Chưa có** | Không có API/UI quản lý extension; chỉ giữ lại extension cài tay trong full snapshot. |
| **7. Tiến trình, RAM, CPU, Crash, Lock** | Deadman & Hard Watchdog | **Hoàn thiện** | `runner.py:827-848` tự giết process nếu mất gia hạn grant. |
| | Quản lý RAM/CPU & Thu dọn tiến trình con trên Windows | **Một phần / Yếu** | Docker có `--memory`/`--cpuset-cpus` (thiếu `--pids-limit`, `--memory-swap`). Desktop Windows **không có** giới hạn RAM/CPU, `_native_browser_processes` có thể bỏ sót renderer/GPU con không mang `--user-data-dir`, và không có Job Object. |
| | File Lock (`FileLock` & Chromium `lockfile`) | **Hoàn thiện** | Đã sửa `lockfile` Windows và `os.write` race trong `platform_ops.py`. |
| **8. Local API / WebSocket / SignalR** | WebSocket / SSE / SignalR / Local CDP Automation API | **Chưa có** | Toàn hệ thống dùng HTTP polling. |
| **9. Bảo mật, Token, Phiên, Quyền** | Argon2id, TOTP MFA, CSRF, RBAC, Vault AES-256-GCM | **Hoàn thiện** | Đã vá rate-limit MFA, rotation session, IDOR workspace, self-demote, CSP/HSTS/Permissions-Policy, ẩn OpenAPI ở prod, và lỗi `isAdminOperator` ở `QuickPanel`. |
| | Tự động bơm credential vào trình duyệt (`inject-credential`) | **UI Stub / Chưa có** | Nút `"Dán vào remote"` bị khóa vĩnh viễn; API trả `503 runtime_unavailable` (để dành M3). |
| **10. UI/UX, Responsive, Trạng thái** | Bảng Profile, QuickPanel, BulkBar, CommandPalette, Settings | **Hoàn thiện (có lỗi vừa sửa)** | Đã sửa lỗi mất QR khi đặt lại 2FA (`ResetMfaModal`), spinner revoke session, nhãn ShardX, token CSS preset, và bổ sung responsive `<960px`/`<768px` + touch hover. |
| | Trang Điều khiển từ xa (`/remote` - `RemotePage.tsx`) | **UI Stub / Placeholder** | Chỉ là trang giới thiệu lộ trình M3 tĩnh. |
| | Lọc Audit theo `actor_id` / `profile_id` trên UI (`AuditPage`) | **Chưa nối UI** | Backend `GET /api/v1/audit` hỗ trợ sẵn, UI chưa có ô chọn. |
| **11. DB Schema & Migrations** | 20 migrations chuẩn hóa, triggers bất biến | **Hoàn thiện (thiếu index tải cao)** | Xem danh sách thiếu index & `CHECK` constraint ở `ARCHITECTURE.md`. |
| **12. Testing (Unit, Integration, E2E)** | Pytest suite (40 files) + TypeScript + Vite build | **Hoàn thiện (có 6 test cần sửa cho Windows)** | Chi tiết đầy đủ trong `TEST-REPORT.md`. |
| **13. Cập nhật trình duyệt & Extension** | Nâng cấp bản build engine không mất profile | **Chưa có** | Build cũ bị từ chối sau khi retire (`cli.py:44-49`), chưa có flow migration identity. |
| **14. Audit, Backup & Recovery** | Nhật ký thao tác bất biến (`audit_event`) | **Hoàn thiện** | Cấm `UPDATE/DELETE/TRUNCATE` ở DB, tự động redact secret. Cần nối `trusted_proxy_hops` và ghi `egress_ip` của direct egress vào `audit_event`. |
| | Backup tự động, Snapshot GC, Xoay Master Key, `kept-volumes` | **Chưa có** | Chưa có công cụ/CLI/script vận hành. |
