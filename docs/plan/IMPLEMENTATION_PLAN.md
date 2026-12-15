# IMPLEMENTATION_PLAN — ProfileHub (hai engine: Camoufox, fingerprint-chromium)

Trạng thái: **plan v4.3** (10/10/2026): REVIEW_V8 = **PASS DEV**, vòng review DEV kết thúc. V4-02/03, V5-01…04, V6-01, V7-01 đã đóng (bảng ở `REVIEW_V7_STATUS.md`). M2 tiếp tục; production/Gate 1 chờ S1b. Trước đó plan v4.2: REVIEW_V6, V6-01 sửa ở `REVIEW_V6_STATUS.md`. ADR-003 bản 4 có hợp đồng mất dữ liệu theo loại. Nghiệm thu worker native theo `S1B_ACCEPTANCE.md`. Trước đó plan v4.1: REVIEW_V4_FOLLOWUP, M2 code tiếp có điều kiện theo V4-01…06. Trước đó: **plan v4** (09/10/2026, theo task v3 `TASK_V3_REUSE.md`: tái sử dụng FoxProfile, hai engine trong một sản phẩm, UI mới, backend Python). Các hợp đồng vòng 1/vòng 2 giữ nguyên; phần thay đổi ghi ở CHANGES_FROM_REVIEW mục "Task v3". Bản v3 trước đó: sửa theo REVIEW_ROUND1 + REVIEW_ROUND2. Vòng 2: PASS WITH REQUIRED CHANGES, M2 mở có điều kiện khi tích hợp các sửa A-01/A-02 (đã tích hợp ở bản này) và S1 tiên quyết đạt. Phần Cloudflare (§2.0) chờ duyệt diff riêng. Bằng chứng kỹ thuật ở REPO_AUDIT; thiết kế sync/lease ở CLOUD_SYNC_DESIGN; challenge ở CHALLENGE_HANDLING.

## 1. Đầu vào đã chốt và giả định còn lại

Người dùng đã chốt ngày 09/10/2026:

- ngân sách không giới hạn;
- tool nội bộ, chưa cần domain public, **muốn dùng Cloudflare tối đa** (có domain khi cần);
- **vài nghìn profile, 10–20 nhân sự**;
- **việc đầu tiên là đăng nhập tài khoản, automation để sau**.

| ID | Giả định / đã chốt | Ảnh hưởng nếu sai |
| --- | --- | --- |
| A1 | **Đã chốt:** 2.000–5.000 profile, 10–20 nhân sự. **Giả định** đỉnh đồng thời: mỗi nhân sự mở ≤ 5 profile, tức **50–100 runtime cùng lúc**. Giới hạn mỗi người cấu hình được | Số worker (§8), giới hạn slot |
| A2 | Pool worker Linux x86_64 (Ubuntu 24.04) **ở Singapore** (gần nhân sự ở Việt Nam để màn hình từ xa mượt). Exit IP vẫn do proxy quyết định. Control plane + Postgres + object storage trên máy riêng cùng khu vực | Độ trễ remote view |
| A3 | Proxy người dùng đã có (đang dùng với Hidemium), mỗi profile một proxy riêng (HTTP/SOCKS5, có auth). Nhập hàng loạt bằng CSV | Preflight, chính sách exit |
| A4 | **Đã chốt:** Phase 1 = đăng nhập tay + giữ phiên + làm việc nhóm. Runner/lịch/batch/API token/ChallengeManager của job thuộc Phase 2 | Thứ tự milestone (§7) |
| A5 | **Đã chốt:** không public dashboard; dùng **Cloudflare Access + Tunnel** trên domain của người dùng để nhân sự vào bằng HTTPS mà không cài app; R2 cho lưu trữ; Worker cho probe (§2.0) | Phần Cloudflare cấu hình trên tài khoản người dùng |
| A6 | Một workspace (công ty), hai vai trò Admin / Nhân sự | Data model đã để `workspace_id` cho sau này |
| A7 | Một phần tài khoản hiện đang đăng nhập trong Hidemium (Chromium). Chuyển sang profile mới (Camoufox hoặc fingerprint-chromium) vẫn là **đổi thiết bị** trong mắt nền tảng, kể cả khi cùng họ Chromium: fingerprint, persona và thư mục profile đều mới | Rủi ro R-16; pilot trên vài tài khoản trước |
| A8 | **Đã chốt (task v3):** hỗ trợ cả **Camoufox** và **adryfish/fingerprint-chromium** trong cùng sản phẩm; mỗi profile một engine cố định; tái sử dụng code FoxProfile (Python); UI làm mới hoàn toàn | ADR-001…004, REUSE_MAP |

## 2. Kiến trúc

```
 Máy nhân sự (trình duyệt bất kỳ)
   │ HTTPS (dashboard React + REST)      │ WSS (remote view, ticket ngắn hạn, M3)
   ▼                                     ▼
┌──────────────────── Control plane (1 process Python, FastAPI) ─────────────────────┐
│ API · Auth/RBAC/MFA · Profile/Proxy/Identity · Lease/Sync coordinator (M2)          │
│ Việc nền (bảng Postgres + SKIP LOCKED) · Audit · Remote gateway (M3)                │
│ Probe Worker (Cloudflare) · Test site (chỉ môi trường test)                          │
└─────────┬───────────────────────┬──────────────────────────────┬───────────────────┘
          │ SQL                   │ S3 API                       │ mạng riêng
     Postgres 16           Object storage (R2)                    ▼
                                                    ┌──── Worker host (Linux x86_64, Docker) ────┐
                                                    │ worker-agent (Python, systemd)               │
                                                    │  ├─ ph-runtime-camoufox      [profile A]     │
                                                    │  │   runner + provider camoufox, Xvfb, VNC   │
                                                    │  ├─ ph-runtime-fpchromium    [profile B]     │
                                                    │  │   runner + provider fingerprint_chromium  │
                                                    │  └─ (Phase 2) runner job                     │
                                                    └──────────────────────────────────────────────┘
```

- **Modular monolith:** một service control plane (các module tách theo thư mục), một Postgres, một object store, một agent trên mỗi worker. Không Kubernetes, không microservices.
- **Pool worker:** nhiều worker host giống hệt nhau (cùng digest image của từng engine, cùng worker class). Control plane đặt runtime vào worker còn slot **và** tương thích với engine/build của profile (ADR-002/004). Không gắn profile cố định với worker, vì identity gắn với image + worker class chứ không gắn với máy. Thêm worker bằng cách cài agent và đăng ký; không cần đổi gì ở profile.
- **Giữ tài nguyên ở quy mô vài nghìn profile:**
  - giới hạn số runtime mỗi nhân sự (mặc định 5);
  - hết slot thì vào hàng chờ "Đang chờ slot";
  - runtime tương tác **không có người giữ control quá 30 phút** (cấu hình được) thì agent checkpoint rồi tự đóng;
  - profile đang đóng không tốn RAM/CPU.
- **Mạng:**
  - API điều khiển của runner và noVNC **không bao giờ publish ra Internet**. Container chỉ có cổng trong Docker network riêng của worker.
  - Agent nối ra control plane qua mạng riêng; control plane gọi agent qua kênh đó.
  - Remote view đi theo đường máy nhân sự → gateway → agent → container.
- **Vì sao chọn instance theo profile (container) thay vì một server browser nhiều user:**
  - identity ở cấp process (F-PROC);
  - proxy và GeoIP ở cấp launch (F-PROXY);
  - dọn tmp giẫm nhau (F-TMP);
  - cổng VNC cố định.

  Tradeoff: tốn RAM hơn (mỗi profile mở là một Firefox riêng) và khởi động chậm vài giây. Bù lại bằng giới hạn concurrency, chỉ chạy khi cần, và không giữ container cho profile đang đóng.

### 2.0 Phần nào chạy trên Cloudflare (người dùng yêu cầu 09/10/2026)

Người dùng muốn dùng Cloudflare tối đa. Đối chiếu tài liệu chính thức ngày 09/10/2026:

| Thành phần | Nơi chạy | Lý do |
| --- | --- | --- |
| Object storage (snapshot phiên, artifact) | **Cloudflare R2** | S3-compatible; free tier 10 GB-tháng, 1 triệu Class A, 10 triệu Class B ops/tháng; vượt thì $0.015/GB-tháng, $4.50/triệu Class A, $0.36/triệu Class B; **không phí egress** (developers.cloudflare.com/r2/pricing, đọc 09/10/2026) |
| Bucket backup | **R2, tài khoản hoặc API token riêng**, không có quyền xóa từ phía app; kiểm tính năng retention/lock của R2 ở S1.3 | A-08 |
| Đăng nhập nhân sự + HTTPS + đưa dashboard ra ngoài mà không mở cổng | **Cloudflare Access + Cloudflare Tunnel** trên domain của người dùng | Thay Tailscale: nhân sự không cài app; đăng nhập email OTP/Google. Free plan Zero Trust được Cloudflare công bố cho tối đa 50 người dùng (bài blog năm 2020; nguồn bên thứ ba 2026 cùng con số; **kiểm lại trong dashboard**) |
| Probe exit IP | **Cloudflare Worker** trên subdomain riêng | Trả IP do edge Cloudflare thấy (`CF-Connecting-IP`, do Cloudflare đặt) + header; không chứa secret |
| Dashboard tĩnh (React) | Cloudflare Pages hoặc phục vụ từ control plane qua Tunnel | Tùy chọn |
| **Browser runtime (Camoufox / fingerprint-chromium + Xvfb + VNC)** | **Linux VPS worker x86_64 (phương án chính)** | Workers không chạy được browser tùy biến. Cloudflare Browser Rendering là Chromium của Cloudflare, không phải hai engine đã ghim |
| Browser runtime trên **Cloudflare Containers** | **Spike S1.8, chưa chọn** | Có instance tới 4 vCPU/12 GiB; disk ephemeral (restore từ R2 hợp với thiết kế); request vào **phải đi qua Worker → Durable Object**; **không** chọn vùng trực tiếp; egress control, WebSocket cho noVNC, chạy phiên dài nhiều giờ, giá theo giờ chạy: **chưa kiểm**. Một Durable Object mỗi profile có thể hợp với lease, nhưng phải chứng minh. Đạt S1.8 thì có thể chuyển một phần hoặc toàn bộ worker sang |
| Control plane (API, lease/commit, gateway WS) + Postgres | **VPS** cùng khu vực worker, ra ngoài qua Cloudflare Tunnel | Thiết kế lease/commit đã review dùng transaction Postgres. Chuyển sang Workers + D1/Durable Objects là thay kiến trúc, cần review riêng (để sau) |

Lưu ý bảo mật: với Access/Tunnel, TLS kết thúc ở edge Cloudflare. Dữ liệu dashboard, kể cả thao tác vault, đi qua hạ tầng Cloudflare ở dạng giải mã trong lúc chuyển tiếp. Chấp nhận được với tool nội bộ, nhưng ghi rõ (R-24).

### 2.1 Truy cập: HTTPS/WSS bắt buộc, không public (A-03)

- Control plane và worker **không mở cổng nào ra Internet**.
- Dashboard ra ngoài qua **Cloudflare Tunnel** (kết nối chiều đi từ máy control plane) + **Cloudflare Access** (chỉ email/nhóm được cấp mới qua).
- Worker ↔ control plane đi mạng riêng (WireGuard/Tailscale chỉ giữa các máy chủ, nhân sự không cần cài).
- **HTTPS và WSS bắt buộc từ Phase 1:** chứng chỉ edge của Cloudflare + TLS từ edge về origin qua Tunnel. Không tắt TLS verification.
- Cloudflare Access **không thay** xác thực của ứng dụng: app vẫn có login riêng + MFA và kiểm JWT của Access (`Cf-Access-Jwt-Assertion`) để chặn mọi request không qua Access.
- **Bảo vệ phiên ứng dụng:**
  - cookie `Secure`, `HttpOnly`, `SameSite=Strict`;
  - CSRF token cho mọi mutation; kiểm `Origin` khi bắt tay WebSocket;
  - hạn idle 30 phút, absolute 12 giờ (cấu hình được);
  - rate limit đăng nhập và reveal secret;
  - **MFA (TOTP) bắt buộc** cho admin và mọi người có quyền vault.
- Mọi route điều khiển, checkpoint/close, paste/inject credential, ảnh xem trước, download/export đều kiểm quyền phía backend (CLOUD_SYNC_DESIGN §5.5 cho ticket, barrier, epoch).
- **Offboarding:**
  - một transaction vô hiệu hóa session/token, tăng `auth_epoch` và thu hồi control;
  - gateway cắt socket đang mở và vô hiệu hóa đường input, mục tiêu ≤ 2 giây;
  - tab hoặc ticket cũ reconnect đều thất bại;
  - gỡ người đó khỏi policy Cloudflare Access và revoke session Access chạy kèm; lỗi phía Cloudflare **không trì hoãn** thu hồi trong ứng dụng.
- **Phương án thay thế** (không muốn đi qua Cloudflare): Tailscale cho cả nhân sự (cài app) + chứng chỉ `*.ts.net`.
- **Probe exit IP:** Cloudflare Worker trên subdomain riêng (CLOUD_SYNC_DESIGN §3).
- Dashboard là web app. Muốn giống "ứng dụng" thì bọc desktop (Tauri/Electron) ở Phase 2, không đổi backend.

## 3. Tái sử dụng và ranh giới code (thay §3 v3)

Bản v3 chọn fork nhỏ `jo-inc/camofox-browser` (Node). Task v3 chuyển sang **tái sử dụng FoxProfile** (Python, MIT, commit `9f5ac2e`) và **hai engine**. Chi tiết quyết định:

- **ADR-001**: backend Python (FastAPI + Postgres), frontend React + TypeScript mới.
- **ADR-002**: một container cho mỗi profile đang mở, một image cho mỗi engine, binary ghim sha256, không tải gì lúc chạy, seccomp cho sandbox.
- **ADR-003** (**chờ duyệt**): lưu phiên bằng thư mục profile của engine, chỉ chụp sau khi đóng sạch; storage-state làm overlay checkpoint.
- **ADR-004**: hợp đồng `BrowserEngineProvider`, hai provider `camoufox` và `fingerprint_chromium`.

`docs/REUSE_MAP.md` ghi từng module FoxProfile: giữ, sửa hay thay, lý do và test liên quan.

Fork Node `vendor/camofox-browser` **đóng băng**, không nằm trên đường production. Evidence S1.1 cũ ở `docs/evidence/legacy-node-camofox/` chỉ áp dụng cho wrapper Node.

### 3.1 Cấu hình bắt buộc của container runtime (thay bảng env v3)

| Mục | Giá trị |
| --- | --- |
| Launch spec | Một JSON qua **stdin** của container: identity, proxy kèm mật khẩu, token điều khiển, grant. Không ghi ra đĩa, không đưa vào env |
| User / file | uid 10001, `umask 077`, root filesystem read-only, `/run/ph` là tmpfs 0700, profile là volume riêng của runtime |
| Bảo mật | `--security-opt no-new-privileges`, `--security-opt seccomp=runtime/seccomp/browser-userns.json` (profile mặc định của Docker cộng user namespace cho sandbox browser), `--restart=no`, giới hạn `--memory` theo benchmark |
| Mạng | Không publish cổng. Agent gọi runner qua mạng bridge nội bộ hoặc `docker exec` (`profilehub.runtime.ctl`). Egress chỉ tới proxy đã bind (iptables, CLOUD_SYNC_DESIGN §3) |
| Không tải lúc chạy | Binary browser, model fpgen của Camoufox nằm sẵn trong image. Addon uBlock Origin mặc định bị loại. Không có GeoIP lúc chạy |
| Engine | `CAMOUFOX_EXECUTABLE_PATH` hoặc `FPCHROMIUM_EXECUTABLE_PATH` trỏ binary đã ghim |

### 3.2 Cập nhật upstream

1. Hằng tháng rà bản mới của FoxProfile, Camoufox (lib + browser), fingerprint-chromium, Playwright.
2. Đổi pin ở `runtime/engines.lock` và `runtime/requirements-runtime.txt` (hash). Build image mới.
3. Chạy lại: test vendored FoxProfile, test hợp đồng provider, S1-ENG trên đúng worker class. Với fingerprint-chromium, phải chạy test emoji canvas trước khi bỏ bản 148 (FoxProfile ghi bản 150 crash khoảng 50% số lần mở).
4. Build mới chỉ thêm vào allowlist sau canary. Giữ image cũ để rollback (CLOUD_SYNC_DESIGN §2.4).
5. Diff với FoxProfile upstream: `vendor/foxprofile-upstream` (checkout ghim) so với `backend/profilehub/vendor/foxprofile` (bản đã sửa, `UPSTREAM.md`).

## 4. Data model (Postgres 16; migration SQL đánh số trong `backend/profilehub/migrations/`, truy vấn psycopg 3)

Gộp vật lý còn khoảng 26 bảng. Mọi bảng có `workspace_id` (một workspace trong MVP). **Đã có trong migration `0001_m1_core.sql`:** workspace, key_version, secret, operator, operator_session, profile_group, engine_build, proxy, proxy_check, browser_profile, permission_grant, identity_version, audit_event. Bảng vòng đời M2 (lease, runtime, snapshot, revision, operation) ở `0003_lifecycle.sql`; data state theo runtime, snapshot bất biến một-mỗi-operation, lineage overlay ở `0004_review_v4_followup.sql`.

| Bảng | Cột chính | Ràng buộc / ghi chú |
| --- | --- | --- |
| `workspace` | id, name | 1 hàng |
| `operator` | id, email, name, role(`admin`/`staff`), password_hash(argon2id), totp_secret_ref, mfa_required bool, auth_epoch, disabled_at | email unique. MFA bắt buộc với admin và người có quyền vault (A-03/A-09). Revoke hoặc đổi quyền thì `auth_epoch += 1` |
| `operator_session` | id, operator_id, auth_epoch, created_at, last_seen_at, idle_expires_at, absolute_expires_at, revoked_at, ip, user_agent | Cookie Secure/HttpOnly/SameSite=Strict. Session có `auth_epoch` cũ thì vô hiệu |
| `api_token` | id, operator_id, name, token_hash, scopes[], profile_scope(group ids / all-permitted), expires_at, revoked_at | Token chỉ hiện một lần. Quyền ≤ quyền của operator |
| `profile_group` | id, name, parent_id? | |
| `permission_grant` | id, operator_id, target_kind(`group`/`profile`), target_id, can_run, can_view_credentials, can_edit_identity_proxy, can_export_session, can_manage_scripts | Admin có toàn quyền ngầm định |
| `browser_profile` | id, name, group_id, tags text[], note, assignee_id, **engine** (`camoufox`/`fingerprint_chromium`, trigger chặn đổi), **engine_build_id**, **target_os**, **identity_request** jsonb, current_identity_version, proxy_id, head_session_rev, last_commit_at, **engine_locked_at**, lease_seq, lifecycle_state, **pending_operation**, **state_reason**, **fixture** (dữ liệu mẫu), created_at, deleted_at, deleted_by | `proxy_id` **unique where deleted_at is null**. `lifecycle_state` theo CLOUD_SYNC_DESIGN §4.4 (gồm `maintenance`; profile mới bắt đầu ở `maintenance` cho tới khi r0 commit). `head_session_rev` null trước r0. Không xóa khi không ở `ready` |
| `account_ref` | id, profile_id, platform, handle, display_label, created_at, unbound_at | **unique(platform, lower(handle)) where unbound_at is null**. **unique(profile_id, platform) where unbound_at is null** |
| `account_ref_history` | profile_id, platform, handle, bound_at, unbound_at | Trigger: không cho gắn handle **khác** cùng platform vào profile đã từng có handle của platform đó (chống dùng luân phiên) |
| `account_credential` | account_ref_id, login_id, password_secret_ref, totp_secret_ref?, recovery_secret_ref?, updated_by, updated_at | Phase 1 vault. Truy cập **chỉ** qua 3 endpoint nghiệp vụ ở §4.1 (A-09). Không dùng `note` tự do để chứa mật khẩu |
| `login_status` | profile_id, platform, state(`not_logged_in`/`logged_in_by_operator`/`verified_logged_in`/`needs_relogin`/`locked_or_restricted`), set_by, set_at, evidence | `logged_in_by_operator` là nhãn do người đặt. `verified_*` chỉ khi có detector của nền tảng (module) kiểm được |
| `identity_version` | profile_id, version, **engine**, **engine_build_id**, **config_schema_version**, target_os, locale, timezone, geolocation, **payload** jsonb theo engine (Camoufox: `fpgen` + `camou_config` + `firefox_prefs`; fingerprint-chromium: `persona` + `screen`), checksum, identity_hash, is_current, reason, created_by, created_at. Trigger: bất biến | PK(profile_id, version). **Unique(identity_hash)** trên version hiện hành của profile chưa xóa: chỉ chống clone cấu hình do lỗi (A-14) |
| `proxy` | id, label, protocol, host, port, username, secret_ref, exit_policy(`static_ip`/`country`/`sticky_unpinned`), expected_ip?, expected_country?, exclusive bool, created_at, deleted_at | Password chỉ nằm trong `secret` |
| `proxy_check` | id, proxy_id, profile_id?, via(`preflight`/`browser`/`manual`), ok, exit_ip, country, asn, latency_ms, error_code, checked_at | Không lưu credential |
| `secret` | id, kind(`proxy_password`/`account_password`/`account_totp_seed`/`account_recovery`/`operator_totp_seed`/`script_secret`), owner_ref, envelope_version, alg, nonce, tag, ciphertext, wrapped_dek, wrapping_key_version, created_at, rotated_at | AAD = `workspace_id\|secret_id\|kind`. Master key không vào DB hay worker; worker chỉ nhận secret tối thiểu cho runtime được phép (proxy password) |
| `key_version` | version, created_at, retired_at, status | Xoay khóa; không hủy key còn được dữ liệu hoặc backup tham chiếu |
| `session_snapshot` | snapshot_id PK, operation_id, profile_id, runtime_id **nullable**, fencing_token, expected_base_rev **nullable (initial)**, kind(`initial`/`checkpoint`/`close`/`import`/`restore`/`recovery`), **format** (`camoufox-profile/v1`, `chromium-user-data/v1`, `storage-state/v1` overlay; ADR-003), **engine**, **engine_build_id**, object_key, envelope meta (format, nonce, tag, wrapped_dek, key version, AAD fields), ciphertext_sha256, size, identity_version, status(`uploading`/`uploaded`/`committed`/`orphan`/`quarantined`), created_at | Không chiếm `rev` (A-02) |
| `session_revision` | profile_id, rev, snapshot_id, operation_id **unique** (= operation dữ liệu gốc), kind, committed_at, committed_by | PK(profile_id, rev); rev đầu = 0 (`initial`). Retry thường hoặc recovery của cùng operation gốc trả đúng rev cũ |
| `checkpoint_operation` | operation_id PK, profile_id, runtime_id **nullable**, worker_boot_id **nullable**, kind(`initial`/`checkpoint`/`close`/`import`/`restore`/`recovery`), source_operation_id (bắt buộc khi kind=`recovery`), snapshot_id, expected_base_rev **nullable**, fencing_token, state(`pending`/`committed`/`resolved_already_committed`/`orphaned`/`abandoned`), created_at, finished_at | Coordinator cấp. Recovery attempt liên kết operation gốc, không tạo thao tác dữ liệu mới (CLOUD_SYNC_DESIGN §4.3) |
| `profile_lease` | xem CLOUD_SYNC_DESIGN §5.2: `lease_kind`(`runtime`/`maintenance`), token, runtime/boot_id (null với maintenance), operation_id/purpose (maintenance), renew_sequence, `start_revoked_at`, control epoch/state, stop evidence | PK profile_id. CHECK: runtime ⇒ runtime_id/boot_id not null; maintenance ⇒ operation_id not null, runtime_id null. Thứ tự khóa `browser_profile` → `profile_lease` |
| `engine_build` | id (`engine@browser_version+aN`), engine, browser_version, archive_sha256 theo arch, adapter_version, config_schema_version, snapshot_format, readiness (`experimental`/`dev_verified`/`qualified`), enabled_for_new | Đã có (M1). Mức sẵn sàng theo engine/build; qualify theo worker class ở bảng `engine_qualification` (M2) |
| `worker` | id, name, host, arch, worker_class, boot_id, image_digests theo engine, capacity_slots, last_heartbeat_at, state | Chỉ nhận worker class đã qualify cho đúng engine/build |
| `runtime` | id, profile_id, worker_id, worker_boot_id, container_id, fencing_token, state(`starting`/`running`/`closing`/`fenced`/`stopped`/`unknown`), started_at, stopped_at, stop_reason, stop_confirmed_at, stop_evidence, base_session_rev | Partial unique: tối đa một runtime chưa `stop_confirmed` mỗi profile |
| `backup_set` | id, started_at, finished_at, db_snapshot_id, manifest_object_key, manifest_sha256, key_versions[], status(`in_progress`/`usable`/`failed`/`expired`), retention_until | GC không xóa object có trong manifest của bộ chưa hết hạn (CLOUD_SYNC_DESIGN §7) |
| (Phase 2) `script` / `script_version` | id, name, description / script_id, version, runner_type(`js-sdk-v1`), source text, sha256, input_schema jsonb, capabilities[], secret_refs[], timeout_s, retry_policy jsonb, approved_by, created_at | Chỉ admin hoặc người có `can_manage_scripts` tạo. Version bất biến |
| `job` | id, script_version_id, profile_id, batch_id?, schedule_id?, params jsonb, idempotency_key, state, attempt_count, next_attempt_at, deadline_at, created_by, created_at, finished_at, result jsonb, error_class, error_detail | **unique(idempotency_key)** |
| `job_step` | job_id, seq, name, side_effect bool, state, started_at, finished_at, output jsonb, reconcile_result, idempotency_key | PK(job_id, seq) |
| `job_batch` | id, script_version_id, profile_ids[], concurrency, busy_policy(`skip`/`wait`), state | |
| `schedule` | id, script_version_id, target(profile_ids[] / group_id), cron, timezone(IANA), misfire_policy(`skip`/`run_once_within_min`), misfire_window_min, enabled, next_run_at | |
| `challenge_attempt` | id, job_id?, profile_id, url_host, kind, state, detected_at, resolved_at, resolution(`auto_wait`/`operator`/`none`), operator_id?, budget_used | |
| `platform_compat_result` | id, platform, flow, engine_build, image_digest, profile_id, proxy_id, challenge_kinds[], resolution, attempts, result, duration_s, notes, tested_by, tested_at, evidence_ref | |
| `audit_event` | id, at, actor_kind/id, client_session_id, action, target_kind/id, profile_id?, job_id?, session_rev?, fencing_token?, details jsonb (đã lọc secret) | Chỉ insert |

**Cho quy mô vài nghìn profile:**

- bảng profile phân trang, lọc và sắp xếp **phía server**;
- index: `(workspace_id, deleted_at, group_id)`, GIN trên `tags` và `platform_labels`, `assignee_id`, `lifecycle_state`, trigram trên `name`;
- proxy lọc theo trạng thái gắn và lần check cuối;
- bulk thao tác chạy thành job nền có kết quả từng dòng, không chạy trong một request HTTP dài.

**Ranh giới transaction:**

- giành / chuyển control (barrier) / nhả lease; xác nhận runtime dừng;
- commit revision idempotent theo `operation_id` (CLOUD_SYNC_DESIGN §4.3); mọi thao tác khóa theo thứ tự `browser_profile` → `profile_lease`;
- tạo job theo idempotency key;
- chuyển trạng thái job/step;
- soft-delete/restore: kiểm trùng proxy/account trong cùng transaction; trùng thì `binding_conflict`, không runnable.

**Layout lưu trữ:**

```
object store:
  ws/<ws>/profiles/<pid>/snapshots/<snapshot_id>.enc
  ws/<ws>/backups/<backup_set_id>/manifest.json(.sig)
  ws/<ws>/jobs/<job>/artifacts/<name>
  ws/<ws>/uploads/<file-id>
worker:
  /run/ph/<runtime-id>/{state,uploads,traces}   tmpfs, xóa khi đóng
  /var/lib/ph/quarantine/<profile>/<snapshot_id>.{enc,manifest.json}   0700/0600, khi upload/commit chưa xong
```

Không thư mục nào dùng chung giữa hai profile.

### 4.1 Hợp đồng vault (A-09)

- API secret tổng quát **không bao giờ** trả plaintext. Ngoại lệ là 3 endpoint nghiệp vụ:
  - `POST /vault/accounts/:id/reveal-password`;
  - `GET /vault/accounts/:id/current-totp` (chỉ mã hiện tại, không trả seed);
  - `POST /runtimes/:id/inject-credential {account_id, field}`.
- **Điều kiện chung** cho cả 3:
  - session còn hiệu lực đúng `auth_epoch`, MFA đã qua;
  - quyền `can_view_credentials` trên **đúng profile**;
  - rate limit;
  - `Cache-Control: no-store`;
  - audit actor/client/profile/account/action/result, **không ghi giá trị**.
- **Reveal password:** coi như operator có thể giữ bản đã xem; revoke không thu hồi được bản đã copy. UI nói rõ "Copy" là clipboard cục bộ; không hứa xóa lịch sử clipboard.
- **Inject credential**, thêm điều kiện:
  - đang giữ control đúng `runtime_id + fencing_token + control_epoch`;
  - người dùng xác nhận đang focus đúng ô trên remote, UI hiện hostname đích (agent đọc URL tab hiện tại qua runner);
  - request hết epoch, bị revoke, hoặc hostname đổi trước khi inject thì bị từ chối;
  - agent gõ qua kênh remote (XTEST vào display của container), **không** đi qua clipboard OS của máy operator.
- **Không log, không record** request body, trace hay screenshot trong các luồng reveal/import/inject.
- **Import CSV tài khoản:**
  - chỉ admin; giới hạn dung lượng và schema;
  - preview **mask** mật khẩu/seed;
  - staging mã hóa hoặc chỉ trong bộ nhớ có giới hạn, có hạn và được dọn kể cả khi job lỗi.
- Secret không nằm trong localStorage, URL, analytics hay error report.
- Admin reset và recovery đều có audit.
- Gate 4A kiểm **trực tiếp API** với: thiếu quyền, profile khác, session đã revoke, epoch cũ.

## 5. Interface chính

### 5.1 BrowserRuntime (control plane ↔ agent)

Viết bằng Python (ADR-001); khối dưới giữ dạng chữ ký để đối chiếu với review. Bên trong container, agent gọi runner theo hợp đồng `BrowserEngineProvider` (ADR-004, `backend/profilehub/engines/contract.py`). Request `start` mang thêm `engine`, `engine_build_id` và `snapshot.format`; agent từ chối nếu worker class không tương thích (`check_compat`).

```ts
interface BrowserRuntimeAgent {
  // grant đầu tiên: renewal cho lease 'starting' TRƯỚC khi tạo container (CLOUD_SYNC_DESIGN §5.3 bước 4)
  firstGrant(req: { runtimeId; fencingToken; workerBootId; renewSequence: 0 }): Promise<RenewAck>;
  // start/stop serialize theo runtimeId; start kiểm grant còn hạn LÚC THỰC THI; start trùng trả runtime hiện có
  start(req: { runtimeId; profileId; fencingToken; workerBootId; imageDigest; identity: IdentityFile;
               proxy: ProxyEnv; profileOptions: { indexedDB: boolean };
               session: { snapshotId; objectKey; ciphertextSha256; envelope; dek } }): Promise<StartResult>; // preflight + health + probe trong context
  checkpoint(runtimeId, fencingToken, operationId, kind: 'checkpoint'|'close'): Promise<{ snapshotId; ciphertextSha256; size }>;
  switchControl(runtimeId, fromEpoch, toEpoch): Promise<{ barrierConfirmed: boolean; closedConnections: number }>;
  injectCredential(runtimeId, fencingToken, controlEpoch, secretValue, expectedHost): Promise<'typed'|'rejected'>;
  revokeStart(runtimeId, fencingToken): Promise<void>;                  // hủy start đang queue, chặn start tới muộn
  stop(runtimeId, fencingToken, operationId): Promise<StopEvidence>;   // stop evidence chỉ phát sau revokeStart + container không chạy
  kill(runtimeId, reason): Promise<StopEvidence>;                      // bỏ qua checkpoint
  renew(req: { runtimeId; fencingToken; workerBootId; renewSequence }): Promise<RenewAck>; // một request đang bay mỗi runtime
  reconcile(): Promise<{ bootId; runtimes: RuntimeReport[]; quarantine: QuarantineManifest[] }>; // khi agent hoặc coordinator khởi động lại
  openRemote(runtimeId, ticket): WebSocketStream;                      // bridge noVNC, kiểm epoch liên tục
}
```

### 5.2 (Phase 2) SDK cho script: chỉ bọc endpoint đã kiểm, đi qua broker có scope/audit

Ghi chú v4: SDK Phase 2 sẽ là Python (ADR-001), dựa trên `PageController` của FoxProfile qua broker. Ví dụ JS dưới đây giữ để mô tả hợp đồng step/reconcile, không phải ngôn ngữ chốt.

```ts
export default async function run(ctx) {
  const tab = await ctx.browser.open('https://site.example/login');      // POST /tabs
  await ctx.step('đọc tiêu đề', { sideEffect: false }, async () => {
    const snap = await tab.snapshot();                                    // GET /tabs/:id/snapshot
    return { title: snap.title };
  });
  await ctx.step('gửi form', { sideEffect: true,
    idempotencyKey: `order-${ctx.input.ref}`,
    reconcile: async () => lookupOrder(ctx.input.ref) // 'confirmed_done' | 'confirmed_not_done' | 'unknown' + evidence
  }, async () => {
    await tab.type({ selector: '#ref', text: ctx.input.ref });            // POST /tabs/:id/type
    await tab.click({ selector: 'button[type=submit]' });                 // POST /tabs/:id/click
  });
  ctx.result({ ok: true });
}
```

Bề mặt SDK:

| Nhóm | Hàm |
| --- | --- |
| Tab | `open/close`, `navigate`, `snapshot({offset, includeScreenshot})`, `wait` |
| Nhập liệu | `click/type/press/scroll/select`, `back/forward/refresh` |
| Đọc dữ liệu | `links`, `images({includeData, limit≤20})`, `downloads({includeData, consume})`, `screenshot`, `extract(schema)`, `evaluate(expr)` (isolated world, chỉ trả JSON) |
| File | `upload({selector\|ref, fileId})`: agent tải file từ object store vào `/run/ph/uploads` trước |
| Runner | `ctx.secret(name)` (chỉ secret khai báo trong `secret_refs`), `ctx.log`, `ctx.checkpoint()`, `ctx.result` |

**Không có** CDP, `page.route`, truy cập file hệ thống hay mạng tùy ý.

**Bảo mật runner (A-11):**

- Runner script **không** nhận token điều khiển của runtime và không gọi API browser trực tiếp. Mọi lệnh đi qua **agent broker**.
- Broker cấp token ngắn hạn bind job, script version, profile, runtime, fencing token, control epoch và **allowlist capability**.
- Mỗi lệnh kiểm lease/control và trạng thái job. Pause/handoff/revoke vô hiệu hóa token và queue cũ.
- Broker giới hạn export/reset session, evaluate, upload/download theo capability. Chỉ nhận file ID và secret ref đã cấp, không nhận đường dẫn tùy ý.
- Lớp cô lập: container riêng `ph-runner`, network chỉ tới broker, filesystem/resource limit. Node `--permission` chỉ là phòng thủ thêm, **không** phải sandbox đủ cho code không tin cậy. Script chỉ do người có `can_manage_scripts` đăng ký và duyệt.

### 5.3 ChallengeManager

Xem CHALLENGE_HANDLING. Interface: `detect(tab) → ChallengeSignal|null`, `handle(signal, policy) → resolved|needs_action|failed`, `verifyResume(tab, expectation)`.

## 6. State machine, idempotency, reconcile

**Runtime:**

```
granted → starting → preflight → launching → verifying → running → checkpointing ⇄ running → closing → stopped
  lỗi ở bất kỳ bước (error_proxy | error_identity | error_launch):
    → stopping (start_revoked) → stop proof hợp lệ → nhả lease → profile ready (nếu chưa từng có thay đổi phiên)
                               → thiếu stop proof → recovery_required
  running → fenced (self-fence / lease mất) → recovery_required (chờ stop proof + quyết định dữ liệu, CLOUD_SYNC_DESIGN §4.4)
  runtime_incompatible: chặn ngay ở placement, chưa cấp grant
```

**Job:**

```
queued → waiting_lock → starting_runtime → running ⇄ waiting_challenge
running → paused (handoff / operator) → running
running → needs_action (2FA, xác minh, hết phiên, challenge vượt ngân sách)
running → succeeded | failed | cancelled
running → unknown (step side-effect bị gián đoạn) → reconciling → succeeded | failed | needs_action
```

**Step:** `pending → running → done | failed | unknown → confirmed_done | confirmed_not_done | needs_action`.

**Quy tắc retry:**

- Step `sideEffect:false`: retry tối đa N lần (mặc định 2, backoff 5/30 giây) trong cùng runtime. Lỗi proxy/identity/runtime **không** retry trong script; job chuyển `failed` với `error_class=profile|proxy|runtime`.
- Step `sideEffect:true` có lỗi hoặc timeout thì **không chạy lại**. Đặt `unknown` rồi gọi `reconcile()`, nhận một trong ba kết quả kèm evidence (A-11):
  - `confirmed_done` → đi tiếp, dùng output reconcile.
  - `confirmed_not_done` → chỉ retry (tối đa theo policy) khi đây là **bằng chứng có thẩm quyền** rằng thao tác chưa xảy ra **và** không còn request cũ có thể hoàn tất muộn; hoặc website hỗ trợ cùng idempotency key. "Không thấy trên UI lúc này" **không đủ**: chờ hữu hạn rồi `needs_action`.
  - `unknown` → `needs_action`.
- Không submit lại vì challenge detector hay vì operator bấm resume.
- **Resume:** bỏ step đã hoàn tất bằng durable output. Script phải tuân replay contract: mọi side-effect nằm trong `ctx.step`.
- **Không hứa** exactly-once hay at-most-once tổng quát cho website không hỗ trợ.
- **Idempotency key:**
  - job thủ công: `manual:<operator>:<client-uuid>`;
  - job theo lịch: `sched:<schedule_id>:<scheduled_for_utc>:<profile_id>`;
  - job theo batch: `batch:<batch_id>:<profile_id>`.

  pg-boss giao trùng thì INSERT vi phạm unique, bỏ qua.
- **Scheduler:**
  - cron tính theo timezone IANA của schedule (Luxon);
  - giờ không tồn tại lúc DST tiến thì dời sang phút hợp lệ kế tiếp;
  - giờ lặp lúc DST lùi thì chạy **một lần** ở lần xuất hiện đầu;
  - sau downtime: `misfire_policy=skip` (mặc định) hoặc chạy **một lần** nếu còn trong `misfire_window_min`. Không chạy bù hàng loạt.
- **Batch:** concurrency theo batch và tổng slot worker. Profile đang bị operator giữ thì `skip` (ghi `skipped_busy`) hoặc `wait` (tối đa X phút). Không bao giờ chiếm quyền của operator.

## 7. Thứ tự triển khai: một bảng phụ thuộc duy nhất (A-10)

"Done" chỉ tính khi có evidence của gate. Spike chưa chạy = gate chưa chạy. Lỗi thiết kế A-xx sửa bằng plan hoặc code, **không** đổi tên thành "rủi ro đã chấp nhận" để pass.

| Bước | Nội dung | Điều kiện bắt đầu | Module/file | Acceptance |
| --- | --- | --- | --- | --- |
| R2 | Review vòng 2 | **Xong 09/10/2026: PASS WITH REQUIRED CHANGES.** Sửa bổ sung A-01/A-02/A-08/A-13 đã tích hợp (v3). Diff Cloudflare chờ duyệt riêng | `docs/` | Không cần vòng kiến trúc 3 nếu giữ invariant |
| S1-ENG | Chuỗi dọc **theo từng engine** (task v3 Bước C): identity sinh trong image → proxy có mật khẩu → mở → đo identity → ghi dữ liệu test → đóng sạch → snapshot mã hóa → khôi phục → mở lại; cùng các trường hợp từ chối. Coordinator/store MOCK | **DEV đã chạy 09/10/2026** cho cả hai engine (Camoufox arm64 native, fingerprint-chromium amd64 giả lập) | `spikes/s1_eng_slice/`, `runtime/images/`, `backend/profilehub/{engines,runtime}` | `spikes/s1_eng_slice/out/REPORT.md`. Production: chạy lại trên worker x86_64 (S1b) |
| S1.3/S1.6 (v4) | Coordinator thật (`backend/profilehub/coordinator`: lease, fencing token, renew, stop proof a/b/c, revision/operation idempotent, maintenance lease, quarantine) + agent prototype (`backend/profilehub/agent/fencing.py`) + deadman trong runner | **DEV đã chạy 10/10/2026:** S1.3 14/14 (Postgres + S3 SeaweedFS), S1.6 11/11 với container Camoufox thật | `backend/profilehub/{coordinator,agent}`, `migrations/0003_lifecycle.sql`, `spikes/s1_6_fencing/` | `spikes/s1_6_fencing/out/REPORT.md`. Còn: DB/coordinator restart, kill -9 agent + reconcile, reboot thật, network fencing (S1b) |
| S1 | Spike prototype trên TEST-SITE, dữ liệu giả, theo **contract đã sửa**: S1.1 identity, S1.3 phiên, S1.4 remote/barrier, S1.6 fencing, S1.7 import cookie trên Docker Mac arm64 (**môi trường dev, không qualify production**); S1.1 lặp lại + S1.2 proxy + S1.5 capacity trên VPS x86_64. Spike code không phải sản phẩm | **Làm ngay** (review vòng 1 cho phép) | `spikes/`, `runtime/ph-camofox/`, `vendor/camofox-browser` | Báo cáo S1 theo OPUS_TASK §2; mục thiếu môi trường/proxy ghi `pending` |
| M1 | Auth/RBAC/MFA, schema + migration, CRUD profile/proxy/identity/secret, vault API, audit, test site, **UI mới** (Profiles, chi tiết, tạo profile theo engine, Proxies, Nhân sự, Hoạt động) | Làm ngay. Schema lifecycle theo A-02 vòng 2 (maintenance, initial r0). Không dùng tài khoản thật. **Đang làm:** đã xong auth/MFA/RBAC/profile/proxy/audit + vault (account ref, credential mã hóa, reveal password, current TOTP, nhãn đăng nhập; inject chờ M3), có test API. Sinh identity qua worker chờ M2; UI đang làm | `backend/profilehub/{api,services,security,migrations}`, `web/` | Test API: quyền, MFA, unique proxy/account, identity bất biến, vault theo §4.1 |
| M2 | worker-agent: lifecycle, snapshot/commit idempotent, lease/renew/deadman, xác nhận dừng, quarantine, pool + quota + tự đóng; **theo engine** | **Đang code** (REVIEW_V6 xác nhận, không cần xin mở lại). **Nghiệm thu** khi các gate trong `S1B_ACCEPTANCE.md` đạt **cho engine tương ứng** trên môi trường phù hợp (x86_64, S1b). Một engine đạt không nghiệm thu cho engine kia | `backend/profilehub/{agent,coordinator}`, `runtime/images/*`, `backend/profilehub/runtime/*` | **Gate 1**. Thiếu proxy thật: chỉ pass mục TEST-SITE; mục proxy production ở trạng thái blocked |
| M3 | Gateway HTTPS/WSS, ticket, barrier/handoff, revoke active input, inject credential | Gate 1 | `apps/control-plane/src/gateway`, `apps/worker-agent/src/vnc-bridge`, `apps/dashboard` (remote) | **Gate 1B**: 2 worker + 2 client, revoke input đang mở, token cũ, recovery upload/commit |
| P1 | Pilot nhỏ: 2–3 tài khoản test mỗi nền tảng, cohort login tay và cohort import Hidemium tách riêng; close/reopen/cross-worker/24 giờ/7 ngày | Gate 1 + 1B + quyền/secret của luồng pilot đã test; cohort import cần **M5 xong trước**. **Không chờ** dashboard/bulk hoàn chỉnh | `apps/control-plane/src/session-import` (M5) | PLATFORM_COMPATIBILITY có evidence; pilot là phát hiện lỗi, không phải thống kê tỷ lệ pass |
| M4 | Dashboard bảng (phân trang phía server), bulk tạo profile + identity, import CSV proxy/tài khoản (mask), ghép proxy, check proxy hàng loạt, thùng rác/binding_conflict, nhãn đăng nhập | M1–M3 | `apps/dashboard/src/pages/*`, `apps/control-plane/src/bulk` | **Gate 4A** |
| M5 | Import cookie khi profile `ready` (Netscape/JSON/Hidemium), quyền riêng, cảnh báo đổi thiết bị | M2 | `apps/control-plane/src/session-import` | S1.7 + pilot |
| M6 | Vận hành Phase 1: backup set + manifest + GC bảo vệ, restore drill (bản mới + bản cũ sau GC), key rotation, nâng/rollback image, chaos fencing, giám sát slot, operator guide | M2–M5 | `ops/`, `docs/operator-guide.md` | **Gate 4-P1** |
| Rollout | Chuyển tài khoản thật theo đợt nhỏ, **từng nền tảng sau khi nền tảng đó qualified** | Gate 4-P1 + pilot của nền tảng | — | Nền tảng chưa qualified ghi "chưa hỗ trợ vận hành" |
| Phase 2 | M7 runner broker + SDK (**Gate 2**); M8 scheduler/batch/API token/reconcile (**Gate 3**); M9 ChallengeManager cho job (**Gate 1A**); **Gate 4-P2** (DST, side-effect timeout + request cũ hoàn tất muộn, duplicate delivery, challenge budget, cancel/resume) | Phase 1 xong; sửa A-11 trước khi code runner | `packages/sdk`, `apps/worker-agent/src/{runner,broker}`, `apps/control-plane/src/{jobs,scheduler,batch,tokens,challenge}` | Không là dependency của Phase 1 |
| Opt | Bọc desktop; module nền tảng (vd. Facebook Page qua Graph API, nguyên mẫu `tools/photo_engine/publish_fb.py`) | Core + brief riêng | `apps/desktop`, `modules/<platform>/` | Acceptance riêng |

**Gate thất bại:** dừng phần phụ thuộc, tiếp tục đúng phần độc lập trong bảng. **Fencing fail thì không mở failover production, kể cả khi chỉ có một operator.**

Cấu trúc repo (đã tạo):

```
profilehub/
  backend/profilehub/   api · services · security · migrations · engines · runtime · vendor/foxprofile (MIT)
  backend/tests/        test API (Postgres thật) + test hợp đồng engine
  web/                  dashboard React + TypeScript (UI mới)
  runtime/              images/ (Dockerfile 2 target) · engines.lock · requirements-runtime.txt · seccomp/
  spikes/               s1_eng_slice/ (mới) · s1_1_identity/ (Node, lịch sử)
  docs/                 adr/ · plan/ · REUSE_MAP.md · CODE_MAP.md · ENGINE_STATUS.md · evidence/
  vendor/               foxprofile-upstream (checkout ghim, không ship) · camofox-browser (đóng băng)
```

## 8. Chi phí và kích thước theo workload

Người dùng cho ngân sách không giới hạn. Mục tiêu ở đây là **đủ tài nguyên và dư phòng**, không phải tiết kiệm tối đa. Vẫn ghi công thức để dự trù.

```
slot_mỗi_worker = floor((RAM_worker − 4 GB dự phòng hệ thống) / RAM_p95_mỗi_runtime)
                  (cũng giới hạn theo CPU: vCPU / CPU_p95_mỗi_runtime)
số_worker       = ceil(đỉnh_runtime_đồng_thời / slot_mỗi_worker) + 1 (dự phòng / bảo trì)

Chi phí/tháng   = số_worker × giá_worker
                + máy control plane (+ Postgres; có thể dùng Postgres managed)
                + object storage (GB snapshot × số revision giữ + request)
                + bucket backup thứ 2
                + proxy (số profile × giá/proxy; đã có sẵn)
                + Cloudflare: R2 (theo GB + ops, egress miễn phí), Access (free ≤ 50 người theo công bố; kiểm lại), Workers probe (free tier), Tunnel
                + [nếu chọn sau S1.8] Cloudflare Containers (theo vCPU/GiB/giờ chạy; chưa có giá đã kiểm trong plan)
                + bảo trì (giờ công rebase/nâng engine/xử lý sự cố)
```

Ví dụ **chưa có số đo**, chỉ để thấy cách tính: RAM_p95 = 1.5 GB/runtime, worker 64 GB → slot = floor(60/1.5) = 40.

**Không mua worker theo công thức hay theo RSS đo trên macOS** (A-14):

1. Đặt quota thấp lấy từ benchmark S1.5.
2. Chạy soak test ở đúng số slot định dùng.
3. Tăng dần theo giám sát thực tế (RAM/CPU p95, thời gian mở, hàng chờ).

Chưa có bằng chứng cho 50–100 runtime đồng thời; đó là mục tiêu cần đo.

Tham số phải đo:

- **RAM/CPU mỗi runtime trên Linux x86_64 với trang thật** (S1.5). Mẫu duy nhất hiện có: macOS, trang tĩnh, tổng RSS cây browser 1.05–1.29 GB. Không dùng để tính.
- **Dung lượng snapshot** (S1.3). Với 5.000 profile × 10 revision thì đó là số object cần tính.
- **Băng thông remote view** cho 10–20 người xem cùng lúc (S1.4).
- **Đỉnh runtime đồng thời** thực tế (A1). Đo từ log sau 2 tuần chạy.

Giá R2 ở §2.0 đã kiểm ngày 09/10/2026 trên trang chính thức. Giá VPS, Cloudflare Containers, gói Zero Trust: tra **tại thời điểm chọn**, ghi nguồn và ngày. Tài liệu này không đưa giá chưa kiểm. Bảo trì ước tính 2–6 giờ/tháng (ước tính, không phải số đo).

## 9. Risk / blocker register

| ID | Rủi ro | Cách kiểm chứng | Owner | Fallback | Ảnh hưởng |
| --- | --- | --- | --- | --- | --- |
| R-01 | Identity ghim không đủ: thư viện vẫn sinh lại giá trị lúc mở (đã gặp với Camoufox: fingerprint fpgen ngẫu nhiên chèn `maxTouchPoints`) | Kiểm drift bắt buộc trước mỗi lần mở (provider) + S1-ENG đo 4 container | Opus | Ghim thêm nguồn sinh; drift thì từ chối mở, không tự sửa | Core |
| R-02 | Font/WebGL của target OS Windows/macOS lộ không nhất quán trên worker Linux; với fingerprint-chromium font đến từ máy chủ (FoxProfile WARN) | S1-ENG/S1.1 theo engine + so sánh font | Opus | Ưu tiên persona Linux cho fingerprint-chromium hoặc gói font; ghi rõ theo engine | Core |
| R-03 | Canvas đổi mỗi lần mở bị nền tảng coi là bất thường | Không đo được trực tiếp; theo dõi tỷ lệ challenge trong PLATFORM_COMPATIBILITY | Admin | Ghi là giới hạn engine; theo dõi upstream Camoufox | Nền tảng |
| R-04 | Proxy sticky đổi IP giữa phiên | S1.2; log `proxy_check` | Opus / Admin | Chính sách: dừng + báo khi IP đổi với `static_ip`; chỉ cảnh báo với `country` | Core |
| R-05 | Thư mục profile (ADR-003) hoặc overlay storage-state không đủ giữ đăng nhập trên nền tảng nào đó; restore giữa worker làm nền tảng hỏi lại | S1.3 theo engine + PLATFORM_COMPATIBILITY | Opus | Đo theo engine; nền tảng nào không giữ được thì ghi chưa qualified cho engine đó | Core / nền tảng |
| R-06 | RAM mỗi instance cao, ít profile chạy đồng thời | S1.5 | Opus | Giới hạn concurrency, worker thứ 2, giảm độ phân giải Xvfb | Chi phí |
| R-07 | Remote view noVNC chậm hoặc mất nét với nhân sự ở xa | S1.4 | Opus | Giảm độ phân giải/chất lượng; đặt worker gần nhân sự | UX |
| R-08 | Nâng engine làm lệch identity hoặc vỡ API | M6 smoke + canary | Admin kỹ thuật | Rollback image + identity version | Core |
| R-09 | Upstream đổi cấu trúc `launchBrowserInstance`, patch rebase khó | Rebase hằng tháng | Opus / Admin | Giữ tag cũ; gửi PR upstream | Bảo trì |
| R-10 | Split-brain: 2 browser cùng thao tác một profile (ACK trễ, pause container/VM, partition) | S1.6 + Gate 1B theo danh sách fault của CLOUD_SYNC_DESIGN §5.6 | Opus | Deadline tính từ lúc gửi, deadman theo token/deadline, **không tự failover**: `recovery_required` tới khi có bằng chứng dừng | Core |
| R-11 | Lộ secret qua log/trace/screenshot | Test grep log ở Gate 4-P1; trace tắt mặc định | Opus | Redaction, retention ngắn, quyền xem | Bảo mật |
| R-12 | Thư viện engine tự tải thứ chưa ghim lúc chạy (đã gặp: uBlock Origin bản mới nhất, model fpgen) | Identity sinh và runtime chạy được trong container `--network none` (S1-ENG); smoke test egress | Opus | Loại UBO, nạp sẵn model đã kiểm sha256, firewall egress | Bảo mật |
| R-13 | Điều khoản nền tảng: tự động hóa hoặc nhiều tài khoản có thể vi phạm ToS từng nền tảng | Admin đọc ToS của nền tảng trước khi bật module | Người dùng | Ưu tiên API chính thức (vd. Graph API cho Page); không làm luồng tạo tài khoản hàng loạt hay né hạn chế | Nền tảng |
| R-14 | Lỗi license khi phân phối image ra ngoài công ty | Rà license trước khi phân phối | Người dùng | Giữ nội bộ; nếu phân phối thì công bố file MPL đã sửa (hiện không sửa file MPL) | Pháp lý |
| R-15 | Mất master key, không khôi phục được snapshot | Diễn tập Gate 4-P1 | Admin | 2 bản offline; quy trình xoay khóa | Core |
| R-16 | Chuyển tài khoản đang dùng trên Hidemium (Chromium) sang ProfileHub: nền tảng thấy thiết bị mới (kể cả khi chọn fingerprint-chromium, vì persona và thư mục profile mới), có thể đòi xác minh lại hoặc hạn chế | Pilot M5/P1 trên **vài tài khoản test**, theo dõi 7 ngày, theo từng engine | Người dùng + Admin | Chuyển dần theo đợt nhỏ; tài khoản quan trọng chuyển sau cùng. Cookie import là chuyển dữ liệu có giới hạn, không chứng minh cùng thiết bị | Nền tảng |
| R-17 | Quy mô vài nghìn profile: bảng chậm, bulk timeout, check proxy hàng loạt làm nghẽn | Test tải với 5.000 profile giả + 5.000 proxy giả ở Gate 4A | Opus | Phân trang/lọc phía server, bulk thành job nền, giới hạn đồng thời khi check proxy | Core |
| R-18 | Bulk sinh identity tạo ra nhiều profile giống nhau ở các trường phổ biến (BrowserForge chọn theo phân bố thực tế) | Báo cáo phân bố sau khi bulk tạo; unique `identity_hash` | Opus | Chặn trùng hash; cảnh báo nếu một tổ hợp (UA + screen + WebGL) chiếm quá X% | Core |
| R-19 | Runtime bị bỏ quên chiếm hết slot giờ cao điểm | Giám sát slot; test tự đóng sau 30 phút không có control | Opus | Giới hạn mỗi người, hàng chờ, tự đóng có checkpoint, thêm worker | Core |
| R-21 | `recovery_required` khóa profile khi host mất liên lạc (giá của việc không tự failover) | Đo tần suất ở Gate 4-P1 | Admin | Quy trình admin xác nhận host tắt qua console nhà cung cấp; external fencing để sau | Vận hành |
| R-22 | Lộ mật khẩu hoặc mã 2FA qua vault (reveal, inject sai ô, clipboard) | Gate 4A test API + audit | Opus / Admin | MFA bắt buộc, quyền theo profile, inject bind control + hostname, no-store, không log | Bảo mật |
| R-23 | Probe (Cloudflare Worker) lỗi thì không mở được profile | Giám sát probe | Admin | Probe dự phòng ở nhà cung cấp thứ hai; lỗi probe thì fail-closed (không mở), không bỏ qua kiểm tra | Core |
| R-24 | TLS của dashboard kết thúc ở edge Cloudflare (Access/Tunnel), dữ liệu kể cả vault đi qua hạ tầng Cloudflare | Rà chính sách nội bộ | Người dùng | Phương án Tailscale end-to-end (§2.1) nếu không chấp nhận | Bảo mật |
| R-25 | Cloudflare Containers không đáp ứng (egress control, WS noVNC, phiên dài, giá) | S1.8 | Opus | Giữ worker VPS (phương án chính) | Chi phí / vận hành |
| R-26 | fingerprint-chromium là Chromium do bên thứ ba sửa, chỉ có bản Linux amd64; FoxProfile ghi phần Chromium là thử nghiệm, Linux chưa xác minh; bản 150 crash renderer khi vẽ emoji | S1-ENG (DEV), S1b, test emoji trước khi đổi pin | Opus | Giữ 148 đã ghim; engine giữ nhãn Thử nghiệm tới khi qualify trên worker x86_64 | Engine |
| R-27 | Sandbox browser cần user namespace: profile seccomp mặc định của Docker chặn (Chromium không chạy, Firefox mất một lớp sandbox); Ubuntu 24.04 có thêm hạn chế AppArmor | S1-ENG (DEV đã đo), S1b trên Ubuntu 24.04 | Opus | Profile seccomp riêng + AppArmor profile cho container; **không** dùng `--no-sandbox` âm thầm | Bảo mật |
| R-28 | fingerprint-chromium báo `outerWidth/outerHeight = 0` lúc trang tải trong tab do automation mở (sau 1 s bình thường) | S1-ENG đo được; kiểm lại với tab người dùng khi có remote view | Opus | Nếu xuất hiện ở tab thường: window manager tối giản hoặc kích thước cửa sổ cố định | Engine |
| R-29 | Hai engine làm tăng công bảo trì và kiểm thử gấp đôi | Theo dõi giờ công | Admin | Hợp đồng provider chung, harness chung, gate theo engine | Bảo trì |
| R-20 | Phụ thuộc Cloudflare Access/Tunnel cho truy cập nhân sự | Thử offboarding: gỡ khỏi policy Access thì mất truy cập ngay; thử Tunnel mất kết nối | Admin | Tailscale cho nhân sự (§2.1) làm đường dự phòng | Vận hành |
