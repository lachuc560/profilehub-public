# OPUS_TASK — giao việc triển khai ProfileHub (v2, sau REVIEW_ROUND1)

> Đọc theo thứ tự: brief V4 (phần A) → REVIEW_ROUND1 + review vòng 2 → CHANGES_FROM_REVIEW → TEAM_APP_SPEC → IMPLEMENTATION_PLAN → CLOUD_SYNC_DESIGN → CHALLENGE_HANDLING → PLATFORM_COMPATIBILITY → REPO_AUDIT → `AGENTS.md` và `CONTRIBUTING.md` của camofox-browser.
> Chỉ làm những bước review đã cho phép. Plan chưa duyệt thì không coi là được duyệt.

## 0. Tóm tắt (v4, task v3: `TASK_V3_REUSE.md`)

1. **Hai engine, một sản phẩm:** Camoufox và fingerprint-chromium. Một profile = một engine cố định + một identity + một proxy. Chung control plane, quyền, cloud sync, remote. Gate tính **theo engine, build và worker class**.
2. **Tái sử dụng FoxProfile (Python, MIT)** theo `docs/REUSE_MAP.md`. Không viết lại sang TypeScript. UI mới hoàn toàn (`web/`), không dùng UI FoxProfile.
3. Backend Python/FastAPI + Postgres (ADR-001). Runtime: một container cho mỗi profile, image theo engine, binary ghim sha256, seccomp cho sandbox (ADR-002). Provider contract (ADR-004). Lưu phiên bằng thư mục profile sau clean close (**ADR-003 chờ duyệt**).
4. Identity ghim fail-closed: hỏng thì từ chối, drift thì từ chối, không tự sinh lại. Proxy lỗi thì fail-closed, không đi thẳng.
5. Lease/fencing/deadman/death proof/maintenance/commit: **giữ nguyên hợp đồng vòng 2**.
6. Thứ tự: Bước A (rà và cập nhật plan) → B (M1 + UI) → C (chuỗi dọc từng engine, S1-ENG) → D (M2/M3 theo gate). Phase 2 (automation/API client/MCP/scheduler) sau.

## 0.1 Tóm tắt v2 (giữ để đối chiếu)

1. Control plane TypeScript (Fastify + Postgres) trên VPS + dashboard React, ra ngoài qua **Cloudflare Tunnel + Access** (HTTPS/WSS). Snapshot/backup trên **R2**, probe là **Cloudflare Worker**. Pool worker Linux x86_64, **mỗi profile đang mở một container Camofox**. *(v4: Python, hai engine.)*

## 1. Quy tắc làm việc

- **Toolchain v4:** Python 3.12 (`uv` venv `backend/.venv` hoặc container), dependency runtime ghim kèm hash (`runtime/requirements-runtime.txt`). Frontend: Node + pnpm, version ghim trong lockfile. Rule Node cũ (A-12) chỉ còn cho fork Node đóng băng.
- **Pin mọi thứ (v4):** FoxProfile `9f5ac2e`; `camoufox==0.5.8` + Camoufox `156.0.1-beta.36` (sha256 theo arch); fingerprint-chromium `148.0.7778.215` (sha256 amd64); Playwright `1.62.0`; seccomp từ moby/profiles commit ghim; lockfile; image digest; worker class.
- Ghi mọi sai khác giữa source và plan vào `docs/DEVIATIONS.md`.
- Patch upstream giữ tối thiểu, test theo style repo (jest, chỉ đọc `process.env` trong `lib/config.js`, cập nhật `openapi.json` nếu đổi route). Business logic nằm ngoài fork.
- **Container bắt buộc** (IMPLEMENTATION_PLAN §3.2):
  - managed mode; telemetry tắt;
  - key ngẫu nhiên chỉ agent giữ;
  - không publish cổng; `--restart=no`; `umask 077`; tmpfs 0700;
  - `TAB_INACTIVITY_MS=2147483647`, `SESSION_TIMEOUT_MS=0`, `BROWSER_IDLE_TIMEOUT_MS=0`;
  - cookies dir rỗng; network policy; user không phải root.
- **Nhãn evidence bắt buộc:** `LIVE` / `TEST-SITE` / `TEST-KEY` / `MOCK` / `PENDING` (thiếu môi trường hoặc proxy). Không có credential thì ghi "**chưa test live**". Mỗi báo cáo spike/gate có **manifest tự chứng thực**:
  - commit SHA;
  - image digest;
  - `uname -a`, kernel, arch, host class;
  - version Camoufox / camoufox-js / Node;
  - lệnh chạy;
  - checksum file kết quả;
  - raw log (đã lọc secret).
- **Cấm:**
  - đăng bài/listing production; tạo tài khoản;
  - đổi account/proxy để né hạn chế;
  - tích hợp dịch vụ giải CAPTCHA bên thứ ba;
  - tắt TLS verification; log secret;
  - dùng tài khoản thật trước khi gate safety tương ứng đạt;
  - tự đổi engine/scope/mức tự động hóa.
- **Gate thất bại:** viết `docs/acceptance/GATE_x.md` (evidence + nguyên nhân + đề xuất), dừng phần phụ thuộc, tiếp tục phần độc lập (§4). Lỗi thiết kế sửa bằng plan/code, **không** đổi tên thành "rủi ro đã chấp nhận".

## 2. Spike S1 (được làm ngay theo review vòng 1, trong phạm vi spike, theo contract v2)

- **S1a** chạy trên Docker máy Mac: container Linux **arm64**, là môi trường **phát triển, không qualify production**.
- **S1b** chạy trên VPS Linux **x86_64** Singapore khi người dùng cấp.
- Proxy, tài khoản test và domain probe: người dùng đặt vào file secret trên máy (vd. `~/.secrets/profilehub.env`, mode 600), **không gửi qua chat**.

| Spike | Việc | Đạt khi | Môi trường |
| --- | --- | --- | --- |
| **S1-ENG** (v4) | Chuỗi dọc theo engine: identity trong image → proxy có mật khẩu → mở → đo → ghi dữ liệu → đóng sạch → snapshot → khôi phục → mở lại; từ chối khi proxy sai/chết, identity hỏng/drift, kill cứng, khôi phục khác engine | Mỗi engine: mọi bước đạt, 0 trường cam kết đổi qua ≥3 container mới, 0 lệch kỳ vọng, 0 request tới site khi proxy lỗi | S1a (DEV đã chạy cả hai engine, 09/10/2026), **S1b quyết định** |
| S1.1 Identity | Build image `ph-camofox` (Xvfb). P1 managed mode. Sinh identity cho `linux`/`windows`/`macos`. Mở 3 lần mỗi loại **qua server đã vá**. Probe mở rộng theo ma trận CLOUD_SYNC_DESIGN §2.2 (WebGL1/2 caps hash, fonts, geolocation; audio nếu có cách đo ngoài isolated world). Kiểm `launch_prefs` thực tế. Identity file thiếu/lỗi thì start thất bại | Mọi trường "Output phải kiểm" giống nhau qua 3 lần; UA HTTP = navigator; timezone = identity; canvas ghi riêng. Báo target OS nào nhất quán | S1a (dev), **S1b quyết định** |
| S1.2 Proxy/egress | 2 proxy thật cùng loại dự kiến (auth đúng protocol). Probe service trên domain người dùng. Kiểm: exit IP trong context; DNS/IPv4/IPv6/WebRTC; proxy chết, sai mật khẩu, mất giữa phiên; egress log của worker chứng minh không đi trực tiếp; provider đổi IP và policy phản ứng | Không có gói tin nào ra ngoài trừ tới proxy; fail-closed ở mọi trường hợp | S1b. Thiếu proxy/domain thì `PENDING` |
| S1.3 Phiên/commit | Restore path + thứ tự hook (một owner); cookie + localStorage + IndexedDB trên test site. Checkpoint định kỳ/đóng/import/recovery. Thử: hai checkpoint đồng thời, mất ACK commit, lặp `operation_id`, upload hỏng/dở, S3 sập, crash ở từng ranh giới transaction, quarantine retry sau khi agent restart. **Vòng 2 thêm:** mất ACK của close **rồi** agent restart **rồi** recovery → trả **cùng revision**; profile mới r0 (`initial`); import/restore dưới maintenance lease; commit thành công nhưng mất ACK cleanup/release; checkpoint lỗi liên tiếp rồi reboot → **không** Ready giả | Không mất revision đã commit; retry cùng `operation_id` trả cùng rev; không có Ready giả; quarantine được commit lại hoặc chuyển admin | S1a (+ MinIO cục bộ) |
| S1.4 Remote | HTTPS secure context qua **Cloudflare Tunnel + Access** (kiểm WebSocket noVNC qua Tunnel, kiểm JWT Access ở app); dự phòng Tailscale. noVNC qua bridge của agent. Inject credential (XTEST), Unicode. Hai client đang mở rồi handoff/revoke: epoch cũ, WS cũ, REST, paste, reconnect đều bị chặn; thử vượt bridge vào thẳng container (phải thất bại). Đo băng thông 1 và 10 luồng | Barrier đúng như CLOUD_SYNC_DESIGN §5.5; cắt transport ≤ 2 giây; có số liệu băng thông | S1a (dev) + S1b |
| S1.5 Capacity | RAM PSS/RSS, CPU, thời gian mở/đóng, I/O snapshot, nhiều tab theo workload thật; 1/3/5/8 instance; soak ở số slot định dùng | Đề xuất `--memory`, slot/worker, quota ban đầu. **Không** cam kết 50–100 runtime khi chưa đo | S1b |
| S1.6 Fencing | Fault theo CLOUD_SYNC_DESIGN §5.6: partition; mất request renew; mất ACK; ACK trễ/đảo thứ tự; `kill -9` / `SIGSTOP` agent; `docker pause`; suspend/resume hoặc mô phỏng host restart; coordinator/DB restart. **Vòng 2 thêm:** khởi động lâu hơn 1 TTL; grant đầu tiên thiếu/trễ; start tới sau stop proof; start trùng; agent restart giữa start/stop; host chỉ mất đường control vs fencing toàn egress; resume sau fencing. Test site ghi `runtime_id` và thời điểm từng request | Không bao giờ có 2 runtime cùng hoạt động; không tự cấp runtime mới khi chưa có bằng chứng dừng. Đo bằng log test site, **không** chỉ dựa log "đã gửi kill" | S1a + S1b |
| S1.8 Cloudflare Containers | Chạy image `ph-camofox` (linux/amd64) trên Cloudflare Containers qua Worker + Durable Object mỗi profile. Đo: RAM/CPU so với giới hạn instance, thời gian khởi động, WebSocket noVNC qua Worker/DO, phiên dài nhiều giờ (sleepAfter/inactivity), **có chặn được egress chỉ còn proxy không**, vị trí chạy thực tế, restore từ R2, giá theo giờ chạy | Đạt hết các điều kiện bảo mật (đặc biệt egress fail-closed) thì đề xuất ADR chuyển worker; không đạt thì giữ VPS. **Không tự chuyển** | Tài khoản Cloudflare người dùng (Workers Paid). Thiếu thì `PENDING` |
| S1.7 Import cookie | Netscape / JSON mảng cookie / file export từ **một profile Hidemium test** (nếu người dùng cấp). Domain/path/expiry/session cookie/SameSite/httpOnly/secure, field không hỗ trợ, dòng lỗi. Quyền, isolation, chỉ khi profile `ready` | Cookie đúng; lỗi báo theo dòng; không ghi đè live. Ghi rõ không mang theo localStorage/IndexedDB/fingerprint Chromium | S1a |

## 3. Gate và acceptance (báo cáo `docs/acceptance/GATE_x.md`)

### Gate 0: audit/toolchain

- CI cài full dependencies trên Node đúng engine.
- Manifest source/tag/digest.
- Unit test P1/P3, regression P2.
- REPO_AUDIT đã sửa ngày commit và các claim source.

### Gate 1: profile (sau R2 + S1.1/S1.3/S1.6)

- **G1.1** Hai profile mở/đóng ≥ 3 lần mỗi profile trên Linux x86_64 production host class. Ma trận identity §2.2 đạt; khác biệt quan sát được giữa hai profile.
- **G1.2** Isolation cookie/localStorage/IndexedDB. Phiên còn sau restart container và restart worker.
- **G1.3** Exit IP đúng proxy (probe trong context). **G1.5** Proxy hỏng ở mọi biến thể thì fail-closed, có egress log. **G1.6** WebRTC chặn. Thiếu proxy thật thì G1.3/1.5/1.6 ở trạng thái blocked, phần TEST-SITE vẫn pass được.
- **G1.4** UA HTTP = navigator; Accept-Language = languages; timezone = identity.
- **G1.7** Commit idempotent, Ready chỉ sau final commit + browser dừng, quarantine.
- **G1.8** Remote không động 15 phút: tab/context còn (F-REAP), sau đó `idle` và tự đóng theo policy, có checkpoint.
- **G1.9** Không kết nối tới `askjo.workers.dev`. Plugin bắt buộc thiếu thì start thất bại.

### Gate 1B: cloud / multi-user / fencing (sau Gate 1)

- Kịch bản CLOUD_SYNC_DESIGN §8 với hai máy operator khác OS, timezone, ngôn ngữ UI, và **hai worker**.
- Tranh lock: một bên thắng, bên kia nhận 409.
- Revoke và handoff cắt input đang mở (WS / paste / REST / reconnect).
- Token và epoch cũ bị từ chối.
- Upload/commit lỗi khi đóng → quarantine → recovery operation.
- Toàn bộ fault S1.6 chạy lại trên x86_64.
- Hai UI cùng thấy metadata là **chưa đủ**: phải có evidence về phiên, identity và quyền điều khiển.

### Pilot nhỏ (sau Gate 1 + 1B + vault/quyền của luồng pilot đã test)

- 2–3 tài khoản test mỗi nền tảng; cohort login tay và cohort import Hidemium tách riêng.
- close/reopen/cross-worker/24 giờ, theo dõi 7 ngày. Nhãn `LIVE`.
- Pilot để phát hiện lỗi, không phải tỷ lệ pass đại diện.
- Thiếu tài khoản thì ghi "chưa test live"; không chặn core.

### Gate 4A: sản phẩm và team

- Lọc group/tag/assignee đúng quyền.
- Bulk có preview + kết quả từng dòng.
- CSV lỗi/trùng không ghi đè; mật khẩu trong preview bị che.
- Soft-delete/restore giữ identity/revision; restore trùng binding thì `binding_conflict` và **không mở được**.
- Không xóa được profile không ở `ready`.
- **Vault qua API trực tiếp:** thiếu quyền, profile khác, session revoke, epoch cũ, thiếu MFA đều bị chặn; mỗi lần reveal/TOTP/inject có audit không chứa giá trị; inject cần control + đúng hostname.
- Thu hồi nhân sự chặn UI/API/remote đang mở (thử bằng tab cũ).
- Không Ready giả.
- Tải thử 5.000 profile + 5.000 proxy giả: lọc/sắp xếp phía server < 1 giây, bulk 500 profile thành job nền.
- Quota 5 runtime/người + hàng chờ + tự đóng sau 30 phút.

### Gate 4-P1: vận hành Phase 1

- Worker crash, stale lock / `recovery_required`, browser treo, proxy lỗi giữa phiên, hết phiên, thiếu file download, sync conflict, network partition.
- Grep log/trace/audit/import staging: không có password, cookie, token, seed.
- Backup set + manifest; restore **bản mới nhất và một bản cũ sau GC mô phỏng**; key thiếu/sai; xoay khóa.
- Nâng image trên canary + rollback (bộ image/identity/snapshot cũ).
- Dọn process/tmpfs không xóa dữ liệu bền vững hay quarantine.
- Báo cáo core tách khỏi nền tảng chưa qualified.

### Phase 2: Gate 2, Gate 3, Gate 1A, Gate 4-P2

- Gate 2 runner qua broker; Gate 3 lịch/batch/API token/reconcile ba trạng thái; Gate 1A challenge với `TEST-KEY`.
- Gate 4-P2: DST, side-effect timeout rồi request cũ hoàn tất muộn, duplicate delivery, challenge budget, cancel/resume.
- **Không** là dependency của Phase 1.

## 4. Gate thất bại thì làm gì

| Thất bại | Dừng | Vẫn làm |
| --- | --- | --- |
| R2 chưa đạt | M2/M3 | S1 (spike), M1 phần độc lập |
| S1.1 / Gate 1 identity | M2 phần runtime, Gate 1B, pilot | M1, test site, UI khung. Báo lựa chọn: giới hạn target OS, hoặc ADR cho phương án khác (IMPLEMENTATION_PLAN §3.1). **Không tự đổi** |
| S1.2 proxy | Mục proxy của Gate 1, mọi chạy LIVE | Phần TEST-SITE, ghi `PENDING` / "chưa test live" |
| S1.3 phiên/commit | Gate 1B, pilot | M1, remote spike |
| S1.6 fencing | Gate 1B, pilot, **mọi failover production kể cả khi chỉ một operator** | Test cô lập không failover, không mở runtime thứ hai |
| Pilot của một nền tảng | Rollout nền tảng đó | Core và các nền tảng khác |
| Gate 4A / 4-P1 | Rollout | Sửa lỗi; Phase 2 chưa bắt đầu |

## 5. Giao nộp

- Source theo cấu trúc IMPLEMENTATION_PLAN §7.
- Migration SQL.
- Cấu hình mẫu **không chứa secret**.
- Lệnh setup/run (`make dev`, `make worker`, `make spike-s1`, `make test-gates`).
- Test tập trung rủi ro thật: fencing, commit idempotent, barrier, vault, proxy fail-closed, backup/GC.
- `docs/acceptance/GATE_*.md` + manifest.
- `docs/operator-guide.md` (tiếng Việt).
- `docs/DEVIATIONS.md`.
- `docs/LIMITATIONS.md`.
- `docs/UPGRADE_ROLLBACK.md`.
- Danh sách thông tin người dùng cần cấu hình.

Hoàn thành công việc đã duyệt, không dừng ở scaffolding.
