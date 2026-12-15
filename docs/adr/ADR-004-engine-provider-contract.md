# ADR-004 — Hợp đồng `BrowserEngineProvider`, hai provider `camoufox` và `fingerprint_chromium`

Trạng thái: **Chấp nhận** (09/10/2026, task v3 §3).

## Hợp đồng

Code: `backend/profilehub/engines/contract.py`. Bảng dưới khớp interface **thực tế** (REVIEW_V4 V4-04 yêu cầu đồng bộ). Cột "Chủ sở hữu" cho biết phần nào thuộc provider, phần nào thuộc runner.

| Nhóm | Method / thành phần | Chủ sở hữu | Ghi chú |
| --- | --- | --- | --- |
| Khai báo | `engine_id`, `build` (id, archive sha256 theo arch, `snapshot_format`, `config_schema_version`), `capabilities()` | Provider | Capability không hỗ trợ thì raise `CapabilityNotSupported` |
| Kiểm trước launch | `validate_identity(identity)` (engine, **build ghim của identity = build đang chạy**, schema, nội dung); `check_compat(identity, WorkerClass(arch))`; `display_geometry(identity)` | Provider; runner gọi trong `_preconditions` | Sai build/schema/arch thì từ chối, không migrate ngầm. Managed launch còn kiểm `PH_SCREEN` = hình học của identity |
| Sinh identity | `generate_identity(request)` | Provider, trong image của engine | Chỉ khi tạo profile hoặc migration có audit |
| Vòng đời | `start(identity, profile_dir, proxy, display, service_workers="allow")` → context; `stop()` → `StopResult{clean, browser_exited, lock_files, detail}` | Provider | `stop()` sau một start bị hủy phải chặn mọi launch còn dở (close barrier V5-01) |
| Phiên trên đĩa | `session_exclusions()`, `lock_files(dir)`, `reset_web_storage(dir)`, `web_storage_origins(dir)` | Provider | Hai hàm sau dùng cho apply overlay (ADR-003 v3) |
| Quan sát | `expected_observation(identity)` | Provider | Số đo thật do runner lấy (`/ph/observe`) |
| Overlay | export `/ph/overlay` (`storage_state(indexed_db=True)`); apply + verify `apply_overlay` | **Runner** | Engine-agnostic qua Playwright; phần engine-specific là reset/scan ở trên |
| Grant, deadman, cổng mạng, preflight, receipt | `runtime/grant.py`, `runtime/runner.py` | **Runner** | `STARTED` = browser_started; `READY` = operational_ready (sau cổng mạng + preflight proxy) |
| Chẩn đoán | `diagnostics()` (provider, đã lọc secret); `/ph/sandbox` (runner: seccomp, no_new_privs, capability, namespace từng tiến trình browser) | Provider + runner | Chẩn đoán sandbox là bằng chứng cho gate, không tự là pass |

Chưa implement (khai báo rõ, không giả): `health()` riêng của provider (runner có `/ph/health`); migration build trong cùng engine.

"Ghim cấu hình đầy đủ" nghĩa là đầu vào được ghim, **không** có nghĩa mọi số đo fingerprint đều bất biến. Ví dụ, canvas của Camoufox đã được ghi là không cam kết.

**Coordinator chung** sở hữu lease, fencing, revision, quyền và audit. Provider **không** tự cấp quyền launch, không ghi head snapshot, không đọc DB.

## Chính sách engine

- `browser_profile.engine` cố định sau khi profile được khởi tạo dữ liệu (r0).
- Không fallback sang engine kia khi crash, timeout, proxy lỗi hay mất file identity.
- UI không có thao tác đổi engine trên profile đã có phiên. Cross-engine migration nằm ngoài MVP.
- Metadata lưu cho mỗi identity version:
  - `engine`;
  - `engine_build`: version browser + sha256 archive;
  - `adapter_version`, `config_schema_version`;
  - `snapshot_format`;
  - `compatible_worker_classes`.
- Mức sẵn sàng tính **theo engine, build và worker class**: `experimental` → `dev_verified` → `qualified`.
  - Chỉ `qualified` mới được dùng cho tài khoản vận hành.
  - Engine chưa qualify vẫn nằm trong backlog và hiện trong UI với nhãn "Thử nghiệm".
  - Một engine pass không chứng minh engine kia pass.

## Khác biệt đã biết giữa hai engine (mức khai báo, chưa phải kết quả đo)

| Capability | camoufox | fingerprint_chromium |
| --- | --- | --- |
| Ghim identity | Config Camoufox đầy đủ đã resolve (UA, screen, WebGL, font, voice, audio seed…) | Persona: seed + platform + platform version + brand + số nhân + timezone/locale (fork tự sinh phần còn lại từ seed) |
| Font theo target OS | Camoufox nạp bộ font theo OS đích | Font của **máy chủ**; persona Windows/macOS trên worker Linux bị lộ qua đo font (FoxProfile ghi WARN) |
| Proxy có mật khẩu | Playwright `proxy` trực tiếp | Proxy bridge trên loopback (Chromium không nhận mật khẩu proxy) |
| Geolocation | Config `geolocation:*` + pref cho phép | `context.set_geolocation` + quyền theo origin |
| Kiến trúc Linux | amd64, arm64 | Chỉ amd64 |
