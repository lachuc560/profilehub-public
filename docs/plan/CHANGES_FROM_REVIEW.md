# CHANGES_FROM_REVIEW — phản hồi REVIEW_ROUND1

Ngày: 09/10/2026. Review đầu vào: `REVIEW_ROUND1.md`, kết luận PASS WITH REQUIRED CHANGES.

Claude đã đối chiếu lại các trích dẫn source của reviewer trên clone tại `39c8209` và `camoufox-js@0.11.5`. Các trích dẫn sau **đúng**:

| Trích dẫn | Nội dung |
| --- | --- |
| `lib/plugins.js:194-205` | `Object.create(ctx)` cho mỗi plugin |
| `lib/plugins.js:131-133` | Hook async chạy song song |
| `lib/plugins.js:211-213` | Plugin load lỗi chỉ log |
| `server.js:1110-1123` | Fallback GeoIP chỉ khi `geoip` bật |
| `package-lock.json:7042` | Engine của OpenClaw |
| `git log -1 --format=%cI` | Commit time `2026-10-04T19:30:55-07:00` = `2026-10-05T02:30:55Z` |
| camoufox-js `utils.js` | Pref `webgl.enable-webgl2` lấy từ row WebGL |

Không mục nào bị từ chối. Một mục giữ lập trường của Claude ở mức câu chữ (A-15).

| ID | Mức | Trạng thái | Sửa ở đâu | Tóm tắt thay đổi |
| --- | --- | --- | --- | --- |
| A-01 | Blocker | **Đã sửa** | CLOUD_SYNC_DESIGN §1, §5.1–5.3, §5.6, §6; OPUS_TASK S1.6, §4; IMPLEMENTATION_PLAN R-10/R-21, `runtime`/`worker` | Renewal mang token/boot_id/sequence, một request đang bay; deadline tính từ **lúc gửi** theo `CLOCK_BOOTTIME`; ACK trễ không gia hạn. Deadman đọc token + deadline đã xác nhận; container `--restart=no`. **Phase 1 không tự failover:** lease hết hạn thì `recovery_required` tới khi có bằng chứng dừng (a)/(b)/(c); không có force-unlock bỏ qua bằng chứng. S1.6 thêm ACK trễ, `docker pause`, suspend, coordinator restart, kiểm phủ định. Fencing fail thì không failover kể cả một operator |
| A-02 | Blocker | **Đã sửa** | CLOUD_SYNC_DESIGN §4.2–4.4, §5.3–5.4, §6; IMPLEMENTATION_PLAN §4 (`session_snapshot`, `session_revision.operation_id unique`, `checkpoint_operation`, `lifecycle_state`) | Tách `snapshot_id` khỏi `rev`; rev chỉ cấp khi commit; `operation_id` idempotent (mất ACK thì nhận lại cùng rev); thứ tự khóa cố định profile → lease; expected base không bị rebase mù. Ready = final commit + browser đã dừng + không recovery, do backend kiểm. Quarantine bền vững có manifest, recovery operation không giả token cũ. Acquire chặn **mọi** lease/recovery/conflict/binding_conflict. Restore trùng binding thì `binding_conflict`, không runnable |
| A-03 | Major | **Đã sửa** | IMPLEMENTATION_PLAN §2.1; CLOUD_SYNC_DESIGN §5.5; TEAM_APP_SPEC §3, §5.3, §5.5 | HTTPS/WSS bắt buộc (Tailscale cert hoặc CA nội bộ), cookie Secure/HttpOnly/SameSite, CSRF, kiểm Origin WS, hạn session, MFA. Một đường input duy nhất qua bridge của agent. Barrier `switching`: cắt input cũ, xác nhận 0 kết nối rồi mới giao người mới; không xác nhận thì `unassigned` (fail-closed). Ticket một lần bind auth/control epoch. Offboarding tăng `auth_epoch`; Tailscale chạy kèm, không trì hoãn |
| A-04 | Major | **Đã sửa** | CLOUD_SYNC_DESIGN §3; IMPLEMENTATION_PLAN §2.1, §3.2, R-23 | Probe là service riêng truy cập được từ Internet (subdomain của domain người dùng), trả IP socket, có nonce, không nhận dữ liệu tài khoản. Network policy container chỉ cho tới IP:port proxy, chặn direct/private/tailnet/metadata/UDP/IPv6/DNS; SOCKS5 bắt buộc remote DNS, không đạt thì unsupported. WebRTC chặn mặc định. `static_ip` kiểm định kỳ 60 giây (đường agent, ghi rõ giới hạn), lệch thì khóa input và dừng |
| A-05 | Major | **Đã sửa** | CLOUD_SYNC_DESIGN §2.1–2.3, §8; OPUS_TASK S1.1; REPO_AUDIT Q4 | Hai lớp: input pin (thêm `launch_prefs`, `host_class`) và output đo được, theo ma trận "đã có bằng chứng / phải kiểm / không cam kết". Không mở rộng từ 17 trường. Geometry/history đo trên trang probe mới. `identity_hash` chỉ chống clone. Gate trên x86_64 + 2 worker. arm64 là dev. Fixture timezone khác chỉ là cách test |
| A-06 | Major | **Đã sửa** | IMPLEMENTATION_PLAN §3.2; CLOUD_SYNC_DESIGN §4.1, §5.3–5.4; REPO_AUDIT F-PLUGINCTX | `umask 077` + tmpfs 0700 + `mode 0600` phủ cả nhánh Playwright tự ghi file. Một owner restore (đặt file vào đúng path hash của persistence). Cờ IndexedDB tường minh qua cấu hình chung, không đọc ctx của plugin khác. `/ph/health` kiểm plugin bắt buộc, schema, checksum restore; thiếu thì fail-closed. Export phát hook với đúng snapshot, có serialize. Không import vào context đang chạy. Managed mode: thiếu identity file thì fail |
| A-07 | Major | **Đã sửa** | CLOUD_SYNC_DESIGN §2.4, §4.1 | Bỏ câu "JSON nên tương thích hai chiều". Upgrade là migration của cả bộ image/engine/identity/snapshot, validate schema, giữ revision trước migration, rollback dùng bộ cũ đã kiểm. storageState-first có điều kiện; fallback persistent context cần ADR + spike, chỉ chụp sau khi browser dừng sạch |
| A-08 | Major | **Đã sửa** | CLOUD_SYNC_DESIGN §7; IMPLEMENTATION_PLAN §4 (`backup_set`, `key_version`); OPUS_TASK Gate 4-P1 | Backup set nhất quán có manifest (DB snapshot + object + key version), chỉ usable khi đã xác minh. GC bảo vệ object được backup còn hạn tham chiếu. Credential xóa của bucket backup tách riêng. RPO mục tiêu ≤ 24 giờ, RTO đặt sau drill. Restore bản mới nhất và bản cũ sau GC |
| A-09 | Major | **Đã sửa** | IMPLEMENTATION_PLAN §4 (`secret.kind`, envelope) + §4.1; TEAM_APP_SPEC §3, §4; R-22 | Secret kind đầy đủ + envelope/AAD/key version. Ba endpoint nghiệp vụ (reveal, current-totp, inject) với quyền/MFA/rate limit/no-store/audit không ghi giá trị. Inject cần control + epoch + xác nhận hostname, gõ qua XTEST không qua clipboard OS. CSV mask + staging mã hóa. Test trực tiếp API ở Gate 4A |
| A-10 | Major | **Đã sửa** | IMPLEMENTATION_PLAN §7 (bảng phụ thuộc duy nhất); OPUS_TASK §0, §3, §4; PLATFORM_COMPATIBILITY §0 | Một bảng phụ thuộc. M1 sau khi sửa contract; M2/M3 sau R2. Pilot sau Gate 1 + 1B + quyền/secret, không chờ dashboard. Gate 4-P1 chỉ tiêu chí Phase 1; DST/challenge/job timeout chuyển sang Gate 4-P2 |
| A-11 | Major (Phase 2) | **Đã sửa** (thiết kế, chưa code) | IMPLEMENTATION_PLAN §5.2, §6 | Runner qua agent broker có token bind job/profile/runtime/epoch và allowlist capability; không cầm key Camofox. Reconcile ba trạng thái `confirmed_done` / `confirmed_not_done` / `unknown`; retry chỉ khi có bằng chứng có thẩm quyền. Bỏ cam kết at-most-once |
| A-12 | Minor | **Đã sửa** | REPO_AUDIT §1.3; IMPLEMENTATION_PLAN §3.3; OPUS_TASK §1 | CI full test trên Node ≥ 24.16 < 25; runtime image Node 22 chỉ production deps; không ghi "Node 22 full npm ci verified" |
| A-13 | Minor | **Đã sửa** | REPO_AUDIT §1.1, Q5; IMPLEMENTATION_PLAN §3.1–3.2 | Sửa ngày commit (UTC). P2 chuyển thành regression test. Bỏ chỉ tiêu số dòng patch |
| A-14 | Minor | **Đã sửa** | TEAM_APP_SPEC §3; IMPLEMENTATION_PLAN §8, `identity_version`; CLOUD_SYNC_DESIGN §2.1 | Ghi đúng phạm vi `can_export_session` (không chặn được lấy dữ liệu qua chính trang web). `identity_hash` chỉ chống clone. Sizing: quota thấp từ benchmark → soak → tăng dần; không mua theo công thức hay RSS macOS |
| A-15 | Minor | **Đã sửa câu chữ, giữ lập trường** | CHALLENGE_HANDLING §1; TEAM_APP_SPEC §1 | Ghi rõ: Phase 1 chọn xử lý tay; không tích hợp solver bên thứ ba trong scope hiện tại; đây là lựa chọn của người lập plan, không phải lệnh cấm của người dùng; Phase 2 có nhu cầu thì quyết định riêng. Claude nêu rõ sẽ không thiết kế phần giải CAPTCHA tự động cho website bên thứ ba |

## Không thay đổi (reviewer xác nhận giữ)

- Mỗi profile mở là một process/container.
- Proxy simple một-một và `geoip:false` khi ghim identity.
- Không coi context là fingerprint riêng.
- storageState-first (có điều kiện qualification).
- Tailscale cho tool nội bộ.
- CAPTCHA xử lý tay ở Phase 1.

## Việc đang làm song song (review vòng 1 cho phép)

- Spike S1a trên Docker máy Mac: arm64, dev, TEST-SITE, theo contract v2.
- Kết quả spike **không** được tính là gate đã pass.
- S1b (x86_64, proxy thật, domain probe) chờ người dùng cấp VPS/proxy/domain.

## Thay đổi theo yêu cầu người dùng sau vòng 1: dùng Cloudflare tối đa

Người dùng nhắn ngày 09/10/2026: "dùng Cloudflare cũng được, giá rẻ, miễn phí, deploy hết lên đó". Đối chiếu tài liệu Cloudflare cùng ngày, plan v2 đổi như sau (IMPLEMENTATION_PLAN §2.0–2.1, R-20/R-23/R-24/R-25; CLOUD_SYNC_DESIGN §1, §3, §4.2; OPUS_TASK S1.4/S1.8; TEAM_APP_SPEC §5.5; CHALLENGE_HANDLING §6):

| Thành phần | Trước | Sau |
| --- | --- | --- |
| Truy cập nhân sự + HTTPS | Tailscale (nhân sự cài app) + cert `*.ts.net` | **Cloudflare Access + Tunnel** trên domain người dùng; app vẫn có login + MFA riêng và kiểm JWT Access; Tailscale chỉ còn giữa các máy chủ và làm dự phòng |
| Object storage + backup | S3-compatible chưa chọn | **R2** (giá đã kiểm, egress miễn phí); bucket backup dùng token/tài khoản riêng |
| Probe exit IP | Service riêng + Let's Encrypt | **Cloudflare Worker**, đọc `CF-Connecting-IP` |
| Browser runtime | VPS Linux | **Giữ VPS** (Workers không chạy Firefox; Browser Rendering chỉ là Chromium). Thêm **spike S1.8 Cloudflare Containers**: chưa kiểm egress control, WebSocket, phiên dài, giá |
| Control plane + Postgres | VPS | Giữ VPS, ra ngoài qua Tunnel. Chuyển sang Workers + D1/DO là đổi kiến trúc, cần review riêng |

Rủi ro mới: R-24 (TLS kết thúc ở edge Cloudflare, dữ liệu kể cả vault đi qua Cloudflare), R-25 (Containers không đạt).

## Vòng 2 (REVIEW_ROUND2, 09/10/2026): PASS WITH REQUIRED CHANGES → sửa ở plan v3

Lưu ý: vòng 2 review bản zip SHA-256 `13d32f99…` (trước khi thêm phần Cloudflare). Phần Cloudflare được gửi duyệt riêng qua `CLOUDFLARE_DIFF_FOR_REVIEW.md`.

| ID | Trạng thái vòng 2 | Sửa ở v3 |
| --- | --- | --- |
| A-01 | Đóng một phần (Blocker) | CLOUD_SYNC_DESIGN §5.2–5.3, §5.6:<br>• Renew nhận cả lease `starting`.<br>• **Grant đầu tiên** trước khi tạo container; deadman file ghi trước khi browser có thể chạy.<br>• Start/stop **serialize theo runtime_id**; start kiểm grant **lúc thực thi**; start trùng trả runtime cũ.<br>• `start_revoked_at` + `revokeStart`; stop evidence chỉ sau barrier start/stop; không phát lại grant cho runtime cũ; agent reconcile trước khi nhận start.<br>• (c) chỉ nhận power-off/terminate thật; network fencing chỉ khi độc lập với worker, chặn mọi egress và giữ tới khi runtime cũ bị hủy (Phase 1 chưa dùng).<br>• S1.6 thêm fault. IMPLEMENTATION_PLAN §5.1 (`firstGrant`, `revokeStart`), §6 state machine (bỏ "lỗi → nhả lease" khi chưa có stop proof) |
| A-02 | Đóng một phần (Blocker) | CLOUD_SYNC_DESIGN §4.3–4.4, §5.2, §5.4, §6:<br>• Idempotency theo **operation dữ liệu gốc** (`source_operation_id`); mất ACK của close rồi recovery trả **cùng revision**, không CAS lại.<br>• `lease_kind=runtime\|maintenance`; lifecycle `maintenance`; guard commit theo kind, runtime ID nullable cho initial/import/restore/recovery.<br>• Profile mới: r0 `initial` (head/base `null`); Ready chỉ khi đủ các điều kiện liệt kê.<br>• Stop proof không tự Ready; dòng reboot ở §6 sửa thành `recovery_required` tới khi recovery commit hoặc admin chấp nhận mất dữ liệu.<br>• IMPLEMENTATION_PLAN §4 (enum, nullable, CHECK constraint, `checkpoint_operation.state`) |
| A-08 | Đóng một phần (Minor) | CLOUD_SYNC_DESIGN §7: mất worker = mất thay đổi sau **checkpoint cloud commit thành công cuối**; 10 phút là mục tiêu, không phải cận trên; UI hiện tuổi checkpoint thành công |
| A-13 | Đóng một phần (Minor) | README: P2 là regression test, không phải patch |
| A-10 (tóm tắt) | Đồng bộ câu chữ | OPUS_TASK §0: M5 trước cohort import của pilot; bảng §7 là chuẩn. IMPLEMENTATION_PLAN §7: điều kiện M2 theo v3 |
| README/domain | Đồng bộ câu chữ | Dashboard private (chỉ qua Access); chỉ probe là public |

Các mục còn lại (A-03…A-07, A-09…A-12, A-14, A-15) đã đóng ở vòng 2, không đổi.

## Task v3 (09/10/2026): tái sử dụng FoxProfile, hai engine, UI mới → plan v4

Nguồn: `TASK_V3_REUSE.md`. File `FOXPROFILE_ADOPTION_ADDENDUM.md` mà task nhắc tới **không có** trong máy (đã tìm Downloads/Documents); áp dụng yêu cầu tối thiểu ở §6 của task và tiếp tục phần độc lập.

| Thay đổi | Ở đâu | Ghi chú |
| --- | --- | --- |
| Backend chuyển sang Python/FastAPI; bỏ Fastify, pg-boss, Kysely | ADR-001, IMPLEMENTATION_PLAN §2/§4/§7 | Chưa có control plane Node nào để giữ |
| Tái sử dụng FoxProfile (chrome_engine, proxy bridge, cookie parser, control, session, proxy parser, geo check) | REUSE_MAP | Giữ MIT notice; 203 test vendored chạy lại ở vị trí mới |
| Hai engine trong một sản phẩm, provider contract chung | ADR-004 | Không fallback engine; gate theo engine |
| Image runtime theo engine, binary ghim sha256, không tải lúc chạy, seccomp cho sandbox | ADR-002, `runtime/` | Đo được: Chromium không chạy với seccomp mặc định |
| Lưu phiên bằng thư mục profile sau clean close + overlay storage-state | **ADR-003, chờ duyệt** | Diff ngắn nằm trong ADR. Pipeline commit M2 chưa code |
| Fork Node camofox-browser đóng băng | IMPLEMENTATION_PLAN §3 | Evidence S1.1 cũ chỉ áp dụng cho wrapper Node |
| Sửa hành vi FoxProfile: identity hỏng thì từ chối thay vì tự sinh lại; cookie phiên không kéo dài 365 ngày; lỗi cookie theo dòng; Chromium `--password-store=basic` | REUSE_MAP, `vendor/foxprofile/UPSTREAM.md` | Có test |
| UI mới hoàn toàn | TEAM_APP_SPEC §4 (ghi chú v4), `web/` | Không dùng UI FoxProfile |

**Không đổi:** hợp đồng lease, fencing, deadman, death proof, maintenance lease, revision/operation idempotent, Ready chỉ sau r0, Cloudflare (Access/Tunnel/R2/Worker probe), vault 3 endpoint, cấm CAPTCHA solver bên thứ ba.

**Cần reviewer duyệt:** (1) diff ADR-003 (nội dung snapshot); (2) profile seccomp cho phép user namespace (ADR-002, R-27); (3) diff Cloudflare (`CLOUDFLARE_DIFF_FOR_REVIEW.md`, vẫn chờ từ trước).

## S1.3 / S1.6 DEV (10/10/2026): điều chỉnh rút ra khi chạy

Hợp đồng không đổi. Đây là các làm rõ cho đúng tinh thần vòng 2, kèm test:

| Điều chỉnh | Lý do | Test |
| --- | --- | --- |
| Sequence renew **tăng nghiêm ngặt, cho phép nhảy cóc** (từ chối số cũ hoặc lặp) thay vì bắt buộc đúng `+1` | Một request renew bị mất không được làm fence runtime oan; request lặp hoặc đến trễ, đảo thứ tự vẫn bị từ chối | `test_renewal_rules` |
| Lệch base: ghi orphan + conflict **rồi** mới báo lỗi (không raise trong transaction) | Nếu raise trong transaction thì việc đánh dấu bị rollback, profile vẫn hiện `running` | `test_stale_base_becomes_orphan_and_conflict` |
| Agent renew **trong lúc khởi động**; container nào xong khởi động mà grant đã mất thì kill ngay | Khởi động lâu hơn một TTL phải giữ được grant; khởi động chậm kèm mất kết nối thì không được có browser | S1.6 `slow_start_*` |
| Runner **từ chối grant mới khi grant cũ đã hết** và tự dừng | Container bị pause quá deadline không được agent "hồi sinh" sau khi unpause | S1.6 `container_paused_past_ttl` |
| Browser tự thoát (crash, người dùng đóng cửa sổ cuối) **không bao giờ** là clean close | Trường hợp này không có snapshot `full` mới (ADR-003) | S1-ENG `browser_crash_then_pack` |

## REVIEW_V4_FOLLOWUP (10/10/2026): PASS WITH REQUIRED CHANGES → sửa code, M2 tiếp tục

Review bổ sung (Codex + Astra) giữ toàn bộ kiến trúc. Ba nhóm lỗi chặn nằm trong invariant A-01/A-02 đã chốt; đợt này sửa code và thêm hồi quy, không mở yêu cầu kiến trúc mới. Bảng đầy đủ (lỗi → sửa → tên test → còn lại) ở `REVIEW_V4_STATUS.md`. Tóm tắt:

| Nhóm | Sửa ở đâu |
| --- | --- |
| Proof khi launch chưa xong | `agent/fencing.py` (cổng create/start, stop chờ launch xong rồi xóa container mới chứng minh), `agent/journal.py` (journal bền, một agent mỗi worker), `agent/docker.py` (ba trạng thái + unknown) |
| Ready giả | `migrations/0004_review_v4_followup.sql` (`runtime.data_state`), `coordinator/core.py` (recompute theo data state, `accept_head` giữ `binding_conflict`) |
| Quarantine hỏng tới commit | `coordinator/store.py` (đọc có kiểm manifest, publish nguyên tử, cô lập manifest hỏng, tạo object có điều kiện), `coordinator/pipeline.py` (resolve trước, seal một lần, so digest upload với manifest, so manifest với snapshot đã gắn) |
| Retry/maintenance/thời gian | Unique snapshot mỗi operation + trigger bất biến; maintenance tiếp tục qua recovery attempt có token mới; expiry kiểm lại dưới lock; `runtime/grant.py` deadline tuyệt đối; runner deadman từ lúc khởi động + watchdog cứng; `agent/clock.py` |
| Persistence thật (bước 4) | Receipt đóng sạch gắn generation/build/identity; r0 `initial-empty/v1`; overlay có `base_full_rev` + FK giữ base; áp overlay có xóa; staged restore. Spike mới `spikes/s1_3e_lifecycle` chạy riêng từng engine |
| Sandbox gate | Mọi container runtime spike chạy `--cap-drop=ALL`. Chẩn đoán sandbox và AppArmor vẫn ở V4-05 (S1b) |
| Evidence | Image gắn nhãn `ph.source_sha256` (`runtime/source_digest.py`); báo cáo ghi image id + source digest |

Thay đổi expectation (không xóa kết quả cũ):

- Sau stop proof của runtime đã chạy mà chưa commit bản full cuối, kết quả là `recovery_required`, không phải `ready`. S1.6 vòng 1 ghi `ready`; vòng này ghi đúng.
- Nhãn `agent_frozen_sigstop` đổi thành `agent_frozen_shim`. Ca SIGSTOP và SIGKILL tiến trình thật được thêm riêng.

Em tự quyết thêm một điểm: bằng chứng dừng có `never_started`. Agent ghi fsync vào journal trước khi start, nên nó chứng minh được container chưa từng chạy; khi đó profile về Ready (dữ liệu chưa bị đụng tới), thay vì bắt khôi phục.
Lỗi môi trường phát hiện khi chạy: Docker 29 viết thường "no such object". Lượt S1.6 vòng 1 vẫn "đúng" là nhờ hàm cũ coi **mọi** lỗi là đã dừng, đúng như reviewer chỉ ra. Giờ so khớp không phân biệt hoa thường, và lỗi khác thì là `unknown`.

UI theo §5 của review: trạng thái "Đã dừng, cần khôi phục"; luồng nhân viên bỏ mã mốc (giữ ở Cài đặt); câu về font chỉ khẳng định trong phạm vi đã đo; profile chưa có proxy là nháp, máy chủ từ chối mở (409 `proxy_required`).

## REVIEW_V5 (10/10/2026): PASS WITH REQUIRED CHANGES → V5-01…04 + phần còn lại của REVIEW_V4

Các mục V5 §2 đã công nhận được giữ nguyên. Đợt này sửa bốn nhóm theo đúng thứ tự (V5-01/02 trước, rồi V5-03/04) và làm nốt các điều kiện của bản `REVIEW_V4.md` gốc (nay đã có trên máy). Chi tiết lỗi → sửa → test ở `REVIEW_V5_STATUS.md`.

| Nhóm | Sửa ở đâu |
| --- | --- |
| V5-01 close barrier + receipt | `runtime/runner.py` (một barrier cho mọi đường close, abort không sạch khi startup không settle, timeout stop, crash hook sớm); `coordinator/core.py::_check_receipt` (version, boot, identity bắt buộc); hợp đồng `stop()` trong `engines/contract.py` |
| V5-02 never_started | `agent/fencing.py` (không entry journal thì không "never"; RUNNING thì không bao giờ); `coordinator/core.py` (bằng chứng dương tính: `first_granted_at` hoặc journal + không mâu thuẫn; chặn proof từ agent instance cũ); `migrations/0005_review_v5.sql`; `agent/journal.py` (nhóm tiến trình cũ gắn boot + thời điểm khởi động) |
| V5-03 loại snapshot | `coordinator/core.py::_validate_snapshot` (registration + commit); `agent/restore.py` (staged restore trong mã sản phẩm); `runtime/snapshot.py` (pack bound receipt, unpack staging + build + digest + giới hạn) |
| V5-04 overlay | `runtime/runner.py` (blocked là lỗi, đọc lại sau khi áp, launch áp riêng với service worker bị chặn, cổng mạng STARTED → READY, preflight proxy); `engines/{camoufox,fingerprint_chromium}.py` (`reset_web_storage`, `web_storage_origins`, `service_workers`); vendored `chrome_engine/engine.py` (+`service_workers`) |
| V4-04/05/06 | Build ghim của identity được kiểm, worker class, hình học X; `/ph/sandbox`; gói v3 có toàn bộ source để tính lại digest |

Phát hiện khi chạy: Playwright `storage_state()` chỉ biết origin đã mở trong phiên, nên cách áp cũ để sót database và origin của bản full mà checkpoint đã xóa. Bước kiểm mới bắt được ngay lượt đầu. Đã sửa bằng "xóa hết localStorage/IndexedDB rồi áp" ở launch riêng.
Service worker cần origin an toàn, nên test dùng một site loopback chạy bên trong container (`http://127.0.0.1:18765`).
Với Chromium, worker đã có trong profile vẫn chặn ngang dù `service_workers="block"`. Đã thêm bypass qua CDP, và phần đọc lại chạy ngay trên trang áp overlay.
Chẩn đoán sandbox cho thấy fingerprint-chromium chạy qua giả lập amd64 **không có Seccomp-BPF**. Em ghi là chưa đạt, chờ đo trên x86_64 native.

## REVIEW_V6 (10/10/2026): PASS WITH REQUIRED CHANGES → V6-01 + chỉnh tài liệu + preflight bắt buộc

V5-01, V5-03, V5-04 được ghi Closed DEV; M2 tiếp tục, không xin mở lại. Chi tiết ở `REVIEW_V6_STATUS.md`.

| Việc | Sửa ở đâu |
| --- | --- |
| V6-01: NULL cũ bị hiểu là "chưa từng grant" | `migrations/0006_review_v6.sql` (`runtime.grant_tracked`, mặc định false, không backfill timestamp); `coordinator/core.py` (`never_granted` chỉ khi `grant_tracked`; audit chỉ đọc `untracked_never_granted_verdicts`); `cli.py audit-grant-history`; `db.migrate(until=…)` cho test nâng DB; `tests/test_migration_upgrade.py` |
| ADR-003 bản 4 | Bảng mất dữ liệu khi restore có overlay; Cache API ≠ HTTP/disk cache; "khi restore head có overlay"; RPO theo loại dữ liệu; phạm vi `pack` managed. Docstring `reset_web_storage` hai provider |
| Preflight bắt buộc (V4-04) | `runtime/preflight.py` + `runtime/runner.py`: managed thiếu probe → từ chối trước browser; production chỉ HTTPS; egress kỳ vọng bắt buộc; `unmanaged_spike` chỉ ở DEV. Site test có `/_egress`; S1.6 thêm 3 kịch bản âm |
| Sandbox cho S1b | `/ph/sandbox` thêm role, command line, UID/GID, CapPrm/CapBnd, uid_map, AppArmor; tách capability trong user namespace riêng |
| Tên evidence | S1.3E: probe blocked chạy trên origin riêng (`blocked_idb_helper_probe_fails_closed`); `full_r4_kept_the_restored_checkpoint_state`. REPORT: sandbox tách khỏi `all_pass` |
| S1b | `S1B_ACCEPTANCE.md` theo bảng §6 |

Em tự quyết thêm: `activate` từ chối runtime đã bị fence (một launch lỗi không thể bị activate muộn thành `running`).
Chọn provenance flag thay cho backfill `started_at`. Lý do: không bịa timestamp. Default false còn chặn được writer cũ chưa quiesce, còn backfill một lần không chặn được.

## REVIEW_V7 (10/10/2026): V6-01 Closed, V5-02 Closed DEV → sửa V7-01 (redirect preflight)

V5-01…04 và V4-02/03 Closed DEV trong phạm vi đã review. M2 tiếp tục. Chi tiết ở `REVIEW_V7_STATUS.md`.

| Việc | Sửa ở đâu |
| --- | --- |
| V7-01: `page.goto` đi theo redirect, nên probe HTTPS có thể kết thúc ở host khác hoặc HTTP mà vẫn pass | `runtime/runner.py` (`PROBE_FETCH_JS`: `fetch` với `redirect: "manual"`, `credentials: "omit"` từ `about:blank`; ghi mọi request/response của trang trong lúc probe); `runtime/preflight.py` (`judge_fetch`, `normalize_url`, `safe_url`) |
| Fixture | `services.py`: `/_egress` có CORS `*`; `/_egress_redirect_same`, `/_egress_redirect_other`, `/_egress_redirect_chain` → `/_egress_hop`. S1.6 thêm 3 kịch bản redirect |
| AppArmor không còn `None` | `runtime/runner.py::_apparmor`: `not_present` / `unreadable:<lỗi>` |
| S1b | `S1B_ACCEPTANCE.md`: 3 ca redirect trên probe HTTPS thật; danh sách trực tiếp IPv4 + IPv6; AppArmor thiếu dữ liệu không phải PASS |

Em chọn chặn redirect ngay trong browser (không đi theo) thay vì phát hiện sau khi đã nhận response. Lý do: đích redirect không nhận request nào, nên cũng không có request HTTP khi downgrade. Đổi lại, probe phải có header CORS.

## REVIEW_V8 (10/10/2026): PASS DEV, V7-01 Closed DEV

Không có yêu cầu sửa mới. Vòng review DEV kết thúc. Bảng trạng thái hiện hành ở đầu `REVIEW_V7_STATUS.md`. Lần gửi tiếp theo là bằng chứng S1b, kèm diff nếu mã liên quan đổi.
