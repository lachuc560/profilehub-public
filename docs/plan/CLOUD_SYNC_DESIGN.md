# CLOUD_SYNC_DESIGN — runtime tập trung, identity, snapshot/revision, lease, handoff, phục hồi

> **Ghi chú v4.1 (10/10/2026, REVIEW_V4_FOLLOWUP):** nội dung snapshot, receipt, Ready theo `data_state`, một artifact bất biến mỗi operation, lineage overlay, staged restore và tiếp tục maintenance có fencing nay theo **ADR-003 bản 2**. Phía agent (§5): grant mang deadline **tuyệt đối** trên CLOCK_BOOTTIME của worker + boot id; cổng create/start có journal bền; Docker không trả lời rõ là `unknown`, không thành stop proof; agent restart cùng boot phải reconcile. Các mục mâu thuẫn bên dưới được ADR-003 bản 2 và `REVIEW_V4_STATUS.md` thay thế.

Phiên bản 4 (09/10/2026, task v3: hai engine, runner Python của FoxProfile). Lease, fencing, death proof, maintenance, revision và commit **không đổi** so với v3. Phần đổi: identity theo engine (§2), runtime theo engine (§2.3), nội dung snapshot (§4.1, **đề xuất ADR-003 chờ duyệt**). Phiên bản 3: sửa theo REVIEW_ROUND1 (A-01…A-08) và REVIEW_ROUND2 (phần còn lại của A-01, A-02, A-08). Mọi điểm phụ thuộc engine dẫn chiếu REPO_AUDIT (F-xx, U-xx). Phần chưa chạy thật ghi **chưa kiểm chứng**. Không mục nào trong tài liệu này là gate đã pass.

## 1. Nguyên tắc

1. **Cloud là nguồn sự thật.**
   - Postgres giữ metadata, identity, proxy binding, quyền, (Phase 2) script/job/lịch.
   - Object storage giữ snapshot phiên và artifact, mỗi bản là object **bất biến, mã hóa, có checksum**.
2. **Browser chỉ chạy trên pool worker Linux tập trung**, cùng image digest và cùng *host class* đã qualify (§2.3). Đề xuất đặt ở Singapore, gần nhân sự.
   - Máy nhân sự chỉ hiển thị dashboard và màn hình từ xa, qua HTTPS/WSS qua Cloudflare Access + Tunnel (IMPLEMENTATION_PLAN §2.0–2.1).
   - Identity không lấy gì từ máy, OS, múi giờ hay ngôn ngữ UI của người xem.
3. **Mỗi profile đang mở là một container runtime riêng của đúng engine** (`ph-runtime-camoufox` hoặc `ph-runtime-fpchromium`, ADR-002), khởi động khi cần, đóng khi xong hoặc bỏ quên. Engine của profile cố định; **không bao giờ** tự chuyển sang engine kia khi lỗi.
4. **Mỗi profile có tối đa một runtime và một bên điều khiển.** Có lease + fencing token, self-fencing có deadline bảo thủ, và deadman trong container. **Phase 1 không tự failover:** khi chưa có bằng chứng runtime cũ đã dừng, profile ở `recovery_required` (§5.6).
5. **Không đồng bộ thư mục profile đang chạy.** v3: chỉ đồng bộ storageState. **Đề xuất v4 (ADR-003, chờ duyệt):** `full` = thư mục profile của engine, chỉ đóng gói sau clean close có marker do runner ghi; `overlay` = storage-state khi phiên đang mở. Mã hóa trước khi rời worker; số revision chỉ cấp khi commit thành công.

## 2. Identity

### 2.1 IdentityConfigVersion (bất biến)

**v4:** nội dung pin tùy engine, nằm trong `payload` (ADR-004; code `backend/profilehub/engines/`):

- **camoufox:** `fpgen` (fingerprint gốc của fpgen; phải ghim, xem S1-ENG phát hiện 1), `camou_config` (config đã resolve), `firefox_prefs`. Trước mỗi lần mở, provider tính lại launch options từ phần đã ghim; config hoặc pref nào khác thì **từ chối mở** (`identity_drift`).
- **fingerprint_chromium:** `persona` (seed, platform, platform_version, brand, số nhân, timezone, locale) + `screen` (kích thước màn hình = kích thước Xvfb, vì Chromium có giao diện báo màn hình thật).

Các cột chung: `engine`, `engine_build_id`, `config_schema_version`, `target_os`, `locale`, `timezone`, `geolocation`, `checksum`. Bảng dưới là bản v3 cho Camofox (Node), giữ để đối chiếu.

Sinh **một lần** khi tạo profile, chạy **bên trong image worker production** để thống nhất engine/properties.

| Trường | Nội dung |
| --- | --- |
| `profile_id`, `version` | Khóa |
| `target_os` | `windows` / `macos` / `linux`, chỉ loại đã qualify ở S1.1 |
| `camou_config` | JSON canonical do `launchOptions` sinh, **bỏ** khóa phụ thuộc máy/lần chạy (`addons`, `webrtc:*`, đường dẫn) |
| `webgl_pair` | `[vendor, renderer]` truyền vào `webgl_config` |
| `launch_prefs` | Các Firefox pref ảnh hưởng identity lấy từ output `launchOptions`: tối thiểu `webgl.enable-webgl2`, `webgl.force-enabled` (camoufox-js `utils.js` lấy `webGl2Enabled` từ row WebGL), cùng pref chặn WebRTC (§3). Validate lại ở mỗi lần nâng engine |
| `locale`, `timezone`, `geolocation` | Tường minh theo vùng làm việc của profile (gợi ý theo vị trí proxy, operator xác nhận) |
| `engine_build` | Camoufox `152.0.4-beta.30`, camoufox-js `0.11.5`, fork tag, `image_digest`, `host_class` |
| `checksum` | sha256 JSON canonical. Chỉ chứng minh **đọc đúng cấu hình**, không thay probe browser |
| `identity_hash` | Hash các trường nhận diện + seeds. **Chỉ chống clone cấu hình do lỗi**, không bảo đảm profile "trông khác" ở các trường phổ biến (A-14) |
| `created_by`, `created_at`, `reason` | `create` / `engine_migration` / `manual_edit` |

Sửa identity tức là tạo version mới, có audit. Không sửa tại chỗ.

### 2.2 Hai lớp: input được pin và output quan sát được (A-05)

| Lớp | Quy tắc / bằng chứng |
| --- | --- |
| **Input được pin** | Lưu canonical `camou_config`, target OS, locale/timezone/geolocation, cặp WebGL, `launch_prefs`, image/build. Bỏ đường dẫn và IP theo lần chạy; tạo lại theo policy. Validate schema với `properties.json` của engine; kiểm output `launchOptions` thực tế trước mỗi lần nâng engine |
| **Output đã có bằng chứng** | 17 trường trong `spike_evidence/pinned-identity-results.json` ổn định qua 3 launch: **macOS, cấp thư viện, một identity**. Chưa suy ra cho Linux, server Camofox đã vá hay nhiều worker |
| **Output phải kiểm ở S1.1** | UA navigation/fetch/navigator; Accept-Language/languages; platform/oscpu/hardwareConcurrency; timezone; screen/DPR/geometry ban đầu; maxTouchPoints, history ban đầu; WebGL1/2 availability, vendor/renderer, hash parameters/extensions; geolocation (permission chuẩn); danh sách font khả dụng; audio khi đo được (cần cách đo ngoài isolated world, F-XRAY). Mỗi trường ghi getter, điều kiện đo, kỳ vọng, kết quả, giới hạn |
| **Không cam kết** | Hash canvas (Tested: đổi theo context và lần launch dù đã ghim seed); output render phụ thuộc engine/hardware; TLS/HTTP2 fingerprint (cố định theo build, đổi khi nâng engine); timing. Trường chưa đo được giữ Unverified. Geometry/history so trên **trang probe mới**, không buộc bất biến khi người dùng resize/điều hướng |

Một trường dự định cam kết mà không ổn định thì: báo nguyên nhân → giới hạn target OS hoặc thu hẹp contract → review lại trước khi pass. **Không xóa âm thầm khỏi báo cáo.**

### 2.3 Runtime tương thích

**v4:** tương thích tính theo **(engine, engine_build, worker class)**. fingerprint-chromium chỉ có Linux amd64. Persona Windows/macOS trên worker Linux bị đánh dấu WARN (font của máy chủ), nên mức sẵn sàng ghi riêng. Provider `check_compat` từ chối worker không hỗ trợ trước khi cấp grant.

- Profile chỉ mở trên worker có `image_digest` thuộc allowlist của identity version **và** `host_class` đã qualify:
  - CPU architecture;
  - render backend (vd. Mesa llvmpipe phiên bản X);
  - không GPU passthrough khác nhau.
- Cùng image digest chưa đủ mô tả GPU/driver/render backend. Pool production chỉ nhận host class đã qualify.
- arm64 (Docker trên Mac) là môi trường phát triển, **không qualify production x86_64**. Identity sinh trên một kiến trúc không mang sang kiến trúc khác.
- Remote client resize mặc định **scale hình hiển thị** (noVNC scale), không đổi viewport hay identity của profile.

### 2.4 Nâng engine/image và rollback (A-07)

- Nâng cấp là migration của **bộ** `(image digest, engine/dependency versions, identity version, snapshot format/options)`.
- Cấu hình cũ phải validate với schema mới. **Không mặc định chỉ sửa chuỗi version Firefox trong UA là đủ.** Lập diff mọi trường đổi, có audit.
- Smoke/canary kiểm identity, restore phiên, IndexedDB (nếu dùng), API và remote. Chưa chứng minh tương thích thì không thêm vào allowlist.
- **Trước migration** giữ một revision trước nâng cấp cùng image/identity cũ (pinned, GC không xóa).
- Rollback mặc định dùng bộ cũ đã kiểm. Thay đổi phiên sau migration có thể mất; phải báo và người có quyền quyết định.
- Chỉ dùng snapshot do engine mới xuất cho engine cũ khi chính cặp phiên bản và loại storage đó đã qua bài test đọc hai chiều. **JSON không bảo đảm tương thích engine hay hiệu lực phiên website.** Không hứa rollback khôi phục token mà website đã thu hồi hoặc xoay vòng.
- Lịch rà bản mới Camoufox/camoufox-js/upstream hằng tháng, owner admin kỹ thuật. Không đóng băng vô thời hạn (R-08).

## 3. Proxy và egress (A-04)

- Mỗi profile bind **một ProxyReference** và một credential (password là secret mã hóa).
  - Runtime không dùng backconnect random session hay pool nhiều port (F-PROXY).
  - Provider sticky vẫn có thể đổi IP: binding proxy ≠ IP bất biến.
- **Probe:** endpoint HTTPS tối giản **mà proxy Internet truy cập được**, tách khỏi dashboard/API/control plane (control plane chỉ nằm trong tailnet).
  - Chọn: **Cloudflare Worker** trên subdomain riêng của domain người dùng. Trả IP do edge thấy qua `CF-Connecting-IP` (header do chính Cloudflare đặt, không phải từ client) + UA/Accept-Language. Dự phòng: một probe ở nhà cung cấp thứ hai.
  - Không gửi cookie đăng nhập, credential, tên profile hay dữ liệu tài khoản tới probe.
  - Probe trả **source IP tại socket**, không tin `X-Forwarded-For`; nếu đứng sau reverse proxy thì chỉ tin header từ đúng hop đã cấu hình.
  - Request có nonce chống cache. Country/ASN lấy từ CSDL GeoIP được pin, ghi ngày; không suy từ timezone browser.
- **Thứ tự khi mở:**
  1. Agent resolve hostname proxy, pin IP.
  2. Preflight qua proxy tới probe.
  3. Launch.
  4. Probe **trong chính context**: source IP, UA navigation/fetch, Accept-Language; trang JS riêng đo timezone/locale.
  5. Chỉ khi đạt mới cấp control cho operator và cho mở trang tài khoản.
- **Ranh giới egress của container** (iptables `DOCKER-USER` theo IP container):
  - chỉ cho TCP tới IP:port của proxy đã bind;
  - chặn mọi đi trực tiếp Internet, dải private/tailnet, metadata endpoint (`169.254.169.254`), UDP và IPv6 (container tắt IPv6);
  - DNS bị chặn: HTTP proxy nhận hostname qua CONNECT; SOCKS5 bắt buộc `network.proxy.socks_remote_dns=true`;
  - traffic điều khiển của agent đi chiều vào container trên bridge nội bộ, tách khỏi egress của browser.

  Proxy loại nào không chạy được trong ràng buộc này (vd. SOCKS5 không hỗ trợ remote DNS/auth) thì đánh dấu **unsupported**, không tự chuyển direct.
- **WebRTC chặn mặc định ở Phase 1** (`block_webrtc`). Chỉ bật khi có nhu cầu và S1.2 chứng minh không lộ địa chỉ host qua mọi candidate.
- **Kiểm định kỳ:**
  - profile chính sách `static_ip`: agent kiểm exit qua **cùng ProxyReference** mỗi 60 giây, và trước thao tác nhạy cảm do hệ thống khởi tạo;
  - lệch IP hoặc không kiểm được thì khóa input (barrier như §5.5), dừng runtime theo policy, `error_proxy`, không thử proxy khác;
  - `country` / `sticky_unpinned`: ghi thay đổi, cảnh báo hoặc dừng theo cấu hình.

  Kiểm định kỳ không phát hiện thay đổi tức thì; UI ghi đúng giới hạn đó. Kiểm định kỳ từ agent đi cùng endpoint/credential nhưng **không phải** đường browser; chỉ lần kiểm khi mở là đường browser.

## 4. Snapshot, revision, commit (A-02, A-06, A-07)

### 4.1 Lưu gì

> **Đề xuất v4 (ADR-003, chờ duyệt):** snapshot `full` là thư mục profile của engine, đóng gói bằng `profilehub.runtime.snapshot`. Bỏ cache, crash dump và file lock. Chỉ đóng gói khi có marker clean close; kill cứng thì không có `full` mới. Snapshot `overlay` là storage-state (cookies + localStorage + IndexedDB) khi phiên còn mở. Restore kiểm engine và format; khác engine thì từ chối (S1-ENG đã đo cả hai). Đoạn v3 bên dưới giữ nguyên cho tới khi diff được duyệt.

- Snapshot = Playwright storageState: cookies + localStorage, + IndexedDB nếu cờ `session_options.indexedDB` của profile bật. Cờ được **pin trong DB** và truyền **tường minh** vào cấu hình chung của container cho cả persistence plugin và `profilehub-sync`. Không đọc option qua context của plugin khác (F-PLUGINCTX).
- **Không phải full profile Firefox.** Không có cache, service worker, sessionStorage, permission. UI ghi: "Phiên đã lưu: cookies + localStorage [+ IndexedDB]".
- **storageState-first là quyết định có điều kiện:**
  - S1.3 chứng minh trên TEST-SITE;
  - pilot nền tảng kiểm login/close/reopen/cross-worker/24 giờ/7 ngày;
  - nền tảng cần trạng thái ngoài snapshot thì ghi rõ thiếu gì và thử IndexedDB;
  - vẫn fail thì nền tảng đó **chưa qualified**, core vẫn tiếp tục.
- **Fallback persistent context** cần ADR + review riêng trước khi làm:
  - xác minh API thực tế của camoufox-js/Playwright đã pin;
  - mỗi runtime một thư mục profile;
  - **chỉ chụp full-directory sau khi browser dừng sạch**, không sync thư mục đang chạy;
  - lease/fencing, mã hóa/revision, binding image/OS/arch, migration/rollback vẫn áp dụng;
  - snapshot sau crash không được gọi là clean-close.

  Không tự bỏ server Camofox hay chạy song song hai hệ thống production.

### 4.2 Snapshot object và envelope

- Mỗi lần xuất có `snapshot_id` (UUID) và `operation_id` (idempotent, do coordinator cấp), gắn cố định với `profile_id`, `runtime_id`, `fencing_token`, `expected_base_rev`, thời điểm export và loại (`checkpoint` / `close` / `import` / `restore` / `recovery`).
- Object đặt theo snapshot ID trên **Cloudflare R2** (S3 API): `ws/<ws>/profiles/<pid>/snapshots/<snapshot_id>.enc`. Ghi một lần.
- **Số `rev` chỉ cấp khi commit thành công.** Snapshot chưa commit hoặc orphan **không chiếm** `(profile_id, rev)`.
- Envelope gồm:
  - `format_version`;
  - `alg=AES-256-GCM`, nonce, tag;
  - DEK ngẫu nhiên theo snapshot, được wrap; `wrapping_key_version`;
  - checksum ciphertext;
  - **AAD** = `workspace_id|profile_id|snapshot_id|identity_version`, để phát hiện gán nhầm.

  Metadata giải mã nằm trong DB **và** manifest backup (§7).
- Xác minh upload bằng checksum do object store hỗ trợ đã kiểm (vd. SHA-256 checksum header) hoặc **đọc lại bytes**. HEAD/ETag một mình không chứng minh SHA-256.

### 4.3 Commit (một pipeline mỗi profile, idempotent theo thao tác dữ liệu gốc)

- Mỗi profile chỉ một pipeline checkpoint (serialize trong agent và trong DB).
- `expected_base_rev` lấy từ commit **đã được runtime xác nhận** lúc chụp. Không đổi base của snapshot cũ sang head mới chỉ để retry thành công.
- Thứ tự khóa cố định cho **mọi** thao tác (acquire, release, commit, restore, import, recovery, initial): `browser_profile` → `profile_lease`.

**Loại thao tác** (`checkpoint_operation.kind` = `session_snapshot.kind`): `initial` / `checkpoint` / `close` / `import` / `restore` / `recovery`. Lease giữ quyền cho thao tác:

| Kind | Lease yêu cầu |
| --- | --- |
| `checkpoint`, `close` | Runtime lease, có `runtime_id` + `worker_boot_id` |
| `initial`, `import`, `restore`, `recovery` | **Maintenance lease** (§5.2) do chính operation đó giữ. `runtime_id` / `worker_boot_id` **nullable** theo schema, không giả runtime ID để qua guard. Fencing token của lease cấp quyền vẫn bắt buộc |

**Idempotency theo thao tác dữ liệu gốc (A-02 vòng 2):**

- Quarantine luôn giữ `original_operation_id`, `snapshot_id`, `expected_base_rev`, checksum của thao tác đã export.
- Recovery attempt có ID riêng để audit nhưng **bắt buộc** liên kết `source_operation_id`. Không tạo thao tác dữ liệu mới chỉ vì agent không nhận ACK.
- `session_revision.operation_id` unique: bảo vệ cả retry thường và retry recovery.

```
BEGIN;
  SELECT ... FROM browser_profile WHERE id=:pid FOR UPDATE;
  SELECT ... FROM profile_lease  WHERE profile_id=:pid FOR UPDATE;
  -- 0) kiểm quyền; operation/snapshot thuộc đúng profile
  -- 1) tìm revision theo operation DỮ LIỆU GỐC
  --    (với recovery attempt: :data_op = source_operation_id; còn lại: :data_op = :op)
  SELECT rev FROM session_revision WHERE operation_id=:data_op;
  --    đã có ⇒ trả rev đó, đánh dấu attempt 'resolved_already_committed', cập nhật metadata/cleanup;
  --           KHÔNG CAS lại bằng base cũ, KHÔNG tạo revision/conflict mới, KHÔNG lùi head. COMMIT.
  -- 2) chưa có ⇒ kiểm hiệu lực theo kind:
  --    checkpoint/close: runtime lease, fencing_token=:tok, state IN ('active','closing'),
  --                      chưa quá expires_at, runtime_id + worker_boot_id khớp
  --    initial/import/restore/recovery: maintenance lease của chính :op, fencing_token=:tok, chưa hết hạn,
  --                      không runtime nào chưa có stop proof; recovery cần stop proof của runtime nguồn
  --    head: initial ⇒ head_session_rev IS NULL và expected_base IS NULL;
  --          còn lại ⇒ head_session_rev = :expected_base_rev
  --    snapshot: status IN ('uploaded','quarantined'), checksum khớp, object đã xác minh
  -- 3) ghi: rev = (initial ? 0 : head+1)
  INSERT INTO session_revision(profile_id, rev, snapshot_id, operation_id=:data_op, kind, committed_at, ...);
  UPDATE session_snapshot SET status='committed' WHERE snapshot_id=:sid;
  UPDATE browser_profile SET head_session_rev=:rev, last_checkpoint_at=now(), last_checkpoint_rev=:rev WHERE id=:pid;
  -- 4) với initial/import/restore/recovery: trong CÙNG transaction đóng operation, đóng pending recovery,
  --    nhả maintenance lease, tính lại lifecycle_state theo §4.4
COMMIT;
```

- Recovery: snapshot gốc giữ nguyên nội dung, checksum, AAD (token nguồn ghi trong snapshot không bị sửa). Token của maintenance lease là quyền mới, tách khỏi token nguồn.
- Head khác thật sự mà operation gốc **chưa** commit: snapshot thành `orphan`, profile `conflict`, admin quyết định.
- **Admin chủ động restore một bản cũ** là thao tác **mới** (`restore`): snapshot/operation mới, expected base = head hiện tại, có audit.
- Cleanup file quarantine đã xử lý có thể retry theo operation ID. **Không commit lại dữ liệu** vì cleanup trễ.

### 4.4 Trạng thái hiển thị và điều kiện Ready

`browser_profile.lifecycle_state`:

| Trạng thái | Ý nghĩa |
| --- | --- |
| `maintenance` | Một thao tác initial/import/restore/recovery đang giữ profile độc quyền (không runnable) |
| `ready` | Không runtime; phiên đã sync |
| `starting` | Đang khởi động runtime |
| `running` | Đang chạy (hiển thị thêm "checkpoint cuối rN lúc HH:MM") |
| `closing` | Đang đóng |
| `recovery_required` | Chưa có stop proof của runtime cũ, hoặc còn snapshot quarantine / thay đổi chưa lưu cần quyết định |
| `sync_error` | Lỗi đồng bộ cần xử lý |
| `conflict` | Có xung đột revision |
| `binding_conflict` | Khôi phục từ thùng rác mà proxy/account đã gắn nơi khác. **Không** gỡ chỉ vì snapshot đã sync |
| `runtime_incompatible` | Không có worker tương thích |
| `deleted` | Trong thùng rác |

**Profile mới:** tạo xong thì ở `maintenance` (operation `initial`). Snapshot r0 rỗng hợp lệ được commit (head và expected base đều `null`, revision đầu là 0) rồi mới `ready`. Các commit sau dùng `head + 1`.

**`ready` (UI "Ready rN") khi và chỉ khi** (backend tính trong transaction, không chỉ tắt nút trên UI):

- không `deleted`, không `binding_conflict`;
- không có lease hay operation nào đang giữ profile;
- không runtime nào chưa có stop proof;
- không có recovery/conflict cần giải quyết;
- **và** dữ liệu ở một trong các trạng thái:
  - `initial` đã commit;
  - thao tác maintenance (import/restore/recovery) đã commit;
  - final close đã commit;
  - admin đã chấp nhận head cũ (có audit).

**Stop proof chỉ giải quyết điều kiện "runtime đã dừng"**, không tự xác nhận final snapshot đã lưu. Nếu chỉ còn checkpoint cũ thì tiếp tục `recovery_required` cho tới khi recovery snapshot commit xong hoặc admin chấp nhận mất phần sau checkpoint.

Checkpoint khi runtime còn sống cập nhật head và `last_checkpoint_*`, nhưng profile vẫn là `running`. Không hứa theo dõi chính xác mọi thay đổi trong browser.

## 5. Lease, control, fencing

### 5.1 Ba khái niệm

- **Lease runtime** (worker nào được chạy profile):
  - `fencing_token` tăng đơn điệu theo profile (`browser_profile.lease_seq`);
  - `runtime_id`, `worker_id`, `worker_boot_id` (lấy từ `/proc/sys/kernel/random/boot_id`);
  - `renew_sequence`, `expires_at` phía server (TTL ban đầu 30 giây, gia hạn mỗi 10 giây). Các số này là **tham số ban đầu cần đo**, không phải bằng chứng dừng.
- **Control** (ai được gửi input): `control_kind/holder/client_session`, `control_epoch`, trạng thái `held` / `switching` / `unassigned`.
- **Auth epoch** của operator: tăng khi revoke hoặc đổi quyền. Mọi ticket/kết nối mang auth epoch tại thời điểm cấp.

### 5.2 Bảng `profile_lease` (PK `profile_id`)

| Cột | Ghi chú |
| --- | --- |
| `lease_kind` | `runtime` / `maintenance` |
| `fencing_token` | Bắt buộc với mọi loại |
| `runtime_id`, `worker_id`, `worker_boot_id` | Bắt buộc với `runtime`; **null** với `maintenance` |
| `operation_id`, `purpose` | Bắt buộc với `maintenance` (`initial` / `import` / `restore` / `recovery`) |
| `state` | `starting` / `active` / `closing` / `expired` (runtime); `held` / `expired` (maintenance). **Không** dùng tên thao tác làm state |
| `renew_sequence`, `renewed_at`, `expires_at` | Gia hạn / thời hạn |
| `control_state`, `control_kind`, `control_holder_id`, `control_client_session`, `control_epoch`, `control_heartbeat_at` | Bên điều khiển (chỉ runtime) |
| `base_session_rev` | Revision đã restore lúc mở |
| `start_revoked_at` | Thời điểm quyền start của runtime bị thu hồi (§5.6) |
| `stop_confirmed_at`, `stop_evidence` | Bằng chứng runtime đã dừng |

Maintenance lease **không được dùng để launch browser**. Mọi đường mở bị chặn trong thời gian maintenance. Maintenance lease hết hạn **không** tự biến operation chưa resolve thành `ready`: profile vào `recovery_required`.

### 5.3 Mở profile

1. **Auth + quyền** `can_run`, kiểm phía backend.
2. **Acquire** (khóa theo thứ tự §4.3). Từ chối nếu:
   - đã có hàng lease ở **bất kỳ** trạng thái nào;
   - `lifecycle_state ∉ {ready}` (gồm `recovery_required`, `sync_error`, `conflict`, `binding_conflict`, `runtime_incompatible`);
   - còn runtime nào của profile chưa có `stop_confirmed_at`.

   **Không** có lối "đã qua `expires_at + 15s` thì cấp mới".
3. Đủ điều kiện:
   - `lease_seq += 1`, tạo runtime lease `starting`;
   - chọn worker có image/host class tương thích và còn slot (quota mỗi người, hàng chờ);
   - `lifecycle_state=starting`.
4. **Agent — grant đầu tiên trước khi có bất kỳ browser nào (A-01 vòng 2):**
   - gửi renewal đầu tiên cho lease `starting`, đo `t_send` bằng `CLOCK_BOOTTIME`;
   - nhận ACK còn hạn; đặt deadline = `t_send + (TTL − 8s)`;
   - ghi `{token, sequence, deadline}` vào file deadman **trước khi** tạo container.

   Chưa có grant, hoặc grant đã hết hạn, thì **không tạo hay khởi động browser**. Khởi động kéo dài vẫn phải renew đều. Chưa có kết quả proxy/health/identity thì chưa cấp control cho operator.
5. **Agent — chuẩn bị phiên:**
   - tải snapshot head, xác minh checksum, xin DEK;
   - giải mã vào **đúng đường dẫn persistence của Camofox**: `<CAMOFOX_PROFILE_DIR>/<sha256(profile_id)[:32]>/storage-state.json` (theo `getUserPersistencePaths`) trên tmpfs mode 0700/0600;
   - để persistence plugin nạp ở `session:creating`; `profilehub-sync` không ghi `contextOptions.storageState` (một owner restore);
   - ghi identity file và cấu hình chung (IndexedDB flag).
6. **Preflight proxy** (§3). Lỗi thì `error_proxy` → dừng theo §5.6 (thu hồi start, stop proof) → **chỉ sau khi có stop proof** mới xóa lease → profile về `ready` (snapshot không đổi, chưa từng có browser chạy với phiên). Thiếu stop proof thì `recovery_required`.
7. **Launch** Camofox (managed mode, P1). Kiểm `/ph/health`:
   - đủ plugin bắt buộc (`persistence`, `profilehub-sync`, `vnc`) đúng version;
   - single-user binding;
   - checksum file restore = checksum mong đợi;
   - số cookie sau nạp khớp (trừ cookie hết hạn);
   - identity checksum.

   Thiếu hoặc lệch thì dừng (theo §5.6, cần stop proof).
8. **Probe trong context** (§3). Đạt thì lease `active`, `lifecycle_state=running`, cấp control cho người mở.

### 5.4 Checkpoint, đóng, recovery

**Checkpoint định kỳ:** 10 phút, trước handoff, và (Phase 2) sau step side-effect. Luồng:

1. Coordinator cấp `operation_id`.
2. Agent gọi export qua plugin, kèm `snapshot_id` (plugin dùng đúng IndexedDB flag đã pin).
3. Plugin phát `session:storage:export` với **chính snapshot đó**, để persistence local ghi cùng nội dung. Có serialization: export không đua với destroy/reset/import.
4. Mã hóa → upload → xác minh → commit (§4.3).

**Đóng** (có `operation_id`):

1. `control_state=switching→unassigned` với barrier (§5.5); lease `closing`.
2. Serialize sau checkpoint đang chạy.
3. Export final → mã hóa → **lưu bản mã hóa bền vững vào quarantine trên đĩa worker trước khi upload**.
4. Upload → commit.
5. Dừng Camofox (SIGTERM, hết hạn thì SIGKILL) → xóa container/tmpfs → `stop_confirmed_at` (§5.6) → xóa lease → `ready` → xóa bản quarantine.

**Upload hoặc commit chưa xong khi đóng:**

- Vẫn dừng browser có kiểm soát (không giữ browser sống vô hạn).
- Giữ bản quarantine; profile chuyển `recovery_required`, kèm `sync_error`. Không dựa vào TTL lease để giữ khóa dữ liệu.
- Quarantine có manifest:
  - snapshot/operation/profile/runtime IDs;
  - expected base, token cũ;
  - checksum, envelope/key version;
  - identity version, kích thước, phase đã xong.

  Quyền 0600, thư mục 0700. Giới hạn dung lượng, có cảnh báo.
- Agent restart: đọc manifest, báo coordinator.
- Khi runtime cũ **có stop proof** (§5.6), trong transaction profile → lease:
  - đổi lease cũ sang **maintenance lease** (`purpose=recovery`, token mới);
  - coordinator cấp recovery attempt có `source_operation_id = original_operation_id`.
- Commit theo §4.3: nếu thao tác gốc đã commit (mất ACK) thì trả đúng revision đó; nếu chưa thì hoàn tất **cùng thao tác gốc** (cùng snapshot, cùng expected base). Head khác thật sự thì orphan, admin quyết định.
- Thành công: cùng transaction đóng operation, nhả maintenance lease, tính lại `lifecycle_state`.

**Admin xử lý** (đều có audit):

- retry;
- restore một revision/orphan thành **revision mới**;
- chấp nhận mất phần chưa lưu và mở từ head cũ.

Worker hoặc quarantine mất trước khi upload xong thì ghi rõ "mất thay đổi sau checkpoint rN lúc HH:MM". **Không** báo final close đã sync.

**Restore từ thùng rác** khi proxy/account cũ đã gắn nơi khác: `binding_conflict`, **không runnable** (phiên cũ có thể vẫn đăng nhập account ấy) cho tới khi admin xử lý binding.

**Import cookie/state:** chỉ khi profile `ready`. Giành **maintenance lease** (`purpose=import`, không runtime), cần quyền `can_export_session` → `lifecycle_state=maintenance` → tạo snapshot `import` (expected base = head) → commit theo §4.3 (cùng transaction nhả lease, về `ready`) → có hiệu lực ở lần mở kế tiếp. Không có API import vào context đang chạy ở Phase 1. **Restore** do admin chọn đi cùng đường này với `purpose=restore`.

### 5.5 Handoff, barrier input, tự đóng runtime bỏ quên (A-03)

**Một đường input duy nhất:**

- noVNC/x11vnc trong container chỉ nhận kết nối từ **bridge của agent**: mật khẩu VNC ngẫu nhiên chỉ agent biết, cùng network policy.
- Gateway (control plane) ↔ agent bridge ↔ x11vnc.
- Paste/inject credential và (Phase 2) lệnh REST đi qua agent API.
- Mọi đường đều kiểm `runtime_id + fencing_token + control_epoch + auth epoch`.

**Barrier khi chuyển quyền** (A → B, hoặc A → unassigned):

1. Transaction: `control_state=switching`, ghi epoch đích `n+1`.
2. Gateway ngừng nhận input của epoch `n`. Agent đóng mọi bridge client của epoch `n`, hủy queue input/paste chưa xử lý, xác nhận **0 kết nối cũ**.
3. Có xác nhận barrier: transaction đặt `control_epoch=n+1`, holder mới, `control_state=held`. Cấp ticket cho B.
4. Không xác nhận được barrier trong 5 giây: đóng mạnh kết nối, `control_state=unassigned`, **không** cấp cho B (fail-closed). Admin thử lại.

Input tới trước barrier có thể đã áp dụng; sau barrier mọi input epoch cũ bị loại. Browser không khởi động lại, không mở browser thứ hai.

**Ticket remote:**

- sống ngắn (60 giây), dùng một lần;
- bind operator session, client, profile, runtime, fencing token, control epoch, auth epoch, scope (`input` / `view`);
- không chứa secret, không ghi vào access log.

Ticket hết hạn chỉ chặn handshake mới; socket đang mở vẫn chịu kiểm revoke/epoch/lease liên tục: gateway đăng ký sự kiện và kiểm lại mỗi khi có thay đổi.

**Xem không điều khiển:** ảnh chụp định kỳ qua agent (Camofox `GET /tabs/:id/screenshot`), kiểm quyền xem, **không có kênh input**.

**Reconnect:**

- A mất mạng rồi vào lại: dùng ticket mới nếu A vẫn là holder; không tự lấy lại quyền đã chuyển, không mở khóa cho người khác.
- Control không có heartbeat quá 10 phút: `idle` (vẫn của A); người khác "Xin điều khiển", admin "Tiếp quản" (đều qua barrier).
- `idle` quá 30 phút (cấu hình được) thì **tự đóng** theo §5.4, audit `auto_close_idle`, báo người giữ. Không áp dụng cho runtime đang chạy job (Phase 2).

### 5.6 Stale runtime và điều kiện mở lại (A-01)

Fencing token ở DB chỉ ngăn **ghi cloud**. Website bên ngoài không kiểm token, nên phải ngăn browser cũ bằng cách **dừng nó**.

**Renewal:**

- Mỗi renewal mang `runtime_id`, `fencing_token`, `worker_boot_id`, `renew_sequence`.
- Mỗi runtime chỉ có **một renewal đang bay**. DB chỉ renew lease `starting` / `active` / `closing` đúng runtime + token + worker boot ID, chưa quá `expires_at`, chưa bị thu hồi (`start_revoked_at` null). Không hồi sinh lease đã `expired`.
- Agent tính deadline từ **lúc gửi** request, theo đồng hồ có tính thời gian suspend (`CLOCK_BOOTTIME`, đọc `/proc/uptime`): `deadline = t_send(seq) + (TTL − 8s)`.
- ACK chỉ được nhận nếu cùng token/sequence và tới trước deadline hiện hành. ACK hợp lệ đặt deadline mới **theo `t_send` của chính request đó**. ACK trễ không cộng thêm thời gian kể từ lúc nhận.
- Hết deadline hoặc renewal bị từ chối:
  1. đóng mọi input;
  2. `docker kill` toàn container;
  3. đánh dấu runtime `fenced`.

  ACK đến sau **không** hồi sinh.

**Deadman trong container:**

- Agent ghi vào volume chung `{fencing_token, renew_sequence, deadline_boottime}` **chỉ sau khi có ACK hợp lệ**.
- Watcher trong container đọc `/proc/uptime` (cùng kernel host) mỗi giây. Thiếu file, file cũ, token khác, hoặc quá deadline thì kill cây Camofox và **thoát container**.
- Container chạy với `--restart=no`. Entrypoint **không tự khởi động lại** browser; mọi lần chạy mới cần lệnh start hợp lệ từ coordinator.
- File mtime và timer trong cùng container **không** được coi là bảo vệ khi cả container hoặc VM bị pause. Vì vậy có quy tắc dưới đây.

**Start/stop là operation idempotent, serialize trên agent theo `runtime_id` (A-01 vòng 2):**

- Agent kiểm grant **còn hiệu lực lúc thực thi** start, không chỉ lúc nhận request. Token, boot ID hoặc deadline cũ bị từ chối.
- Start trùng: chỉ trả lại runtime hiện có, không tạo container thứ hai.
- Khi stop/fence bắt đầu:
  1. đặt `start_revoked_at` (DB) và cờ thu hồi trên agent;
  2. hủy start đang queue, chặn retry hoặc start tới muộn;
  3. dừng container nếu đã tạo.
- Agent restart phải **reconcile trước khi nhận start**. Không dùng grant đã cache để tự chạy lại browser.
- **Stop evidence** bind đúng profile/runtime/token/worker boot ID và chỉ phát **sau** barrier start/stop **và** kiểm tra container không còn chạy. Nếu `docker inspect` thấy chưa có container mà một start cũ vẫn có thể thực thi thì **chưa đủ** bằng chứng.
- Sau khi proof được chấp nhận, coordinator **không** phát lại grant cho runtime ID cũ.

**Mặc định Phase 1: không tự failover.**

Lease hết hạn thì lease chuyển `expired`, profile chuyển `recovery_required`. Chỉ mở lại khi có **bằng chứng dừng**, một trong ba:

- (a) agent của **cùng `worker_boot_id`** phát stop evidence theo đúng quy tắc trên (start đã bị thu hồi + container không chạy);
- (b) worker báo `boot_id` **mới** (process cũ không thể còn), container của runtime cũ không tồn tại hoặc không chạy (`--restart=no`), và agent đã reconcile trước khi nhận start mới;
- (c) hạ tầng xác nhận host cũ đã bị **power-off/terminate thực sự**, khiến process cũ không còn chạy (admin nhập bằng chứng từ console nhà cung cấp, có audit).
  - Suspend/pause, hoặc mất Tailscale/kết nối control plane, **không đủ**.
  - Network fencing thay cho power-off chỉ được chấp nhận khi biện pháp đó **độc lập với worker**, chặn **mọi** đường tới website/proxy, và được **giữ tới khi runtime cũ đã bị hủy hoặc xác nhận dừng**. Không tháo fencing để host cũ resume browser.
  - Phase 1 **chưa dùng** nhánh network fencing cho tới khi chứng minh được; thiếu thì giữ `recovery_required`.

Host không liên lạc được và không có (c) thì profile **giữ khóa**. Không có nút force-unlock bỏ qua bằng chứng.

Khoảng chờ `expires_at + 15s` chỉ là lớp bổ sung **sau** điều kiện trên. Tự failover khi network partition cần external fencing đã kiểm chứng: để sau, không bắt buộc cho bản nội bộ đầu tiên.

**Coordinator/DB restart:** không cấp lease mới cho tới khi reconcile xong với các agent đang kết nối. Profile có lease mà agent không còn báo về thì vào `recovery_required`.

**S1.6 / Gate 1B** thử riêng từng lỗi:

- network partition;
- mất request renewal; mất ACK; ACK trễ hoặc đảo thứ tự;
- `kill -9` / `SIGSTOP` agent;
- `docker pause` container;
- suspend/resume hoặc mô phỏng host restart;
- coordinator/DB restart;
- khởi động lâu hơn một TTL; grant đầu tiên thiếu hoặc trễ;
- start tới **sau** stop proof; start trùng; agent restart giữa start và stop;
- host chỉ mất đường control (vẫn ra được website) so với host bị fencing toàn bộ egress; resume sau fencing.

Các mốc 30/10/22/15 giây là tham số thử nghiệm, **không** thay điều kiện xác nhận dừng. Bằng chứng pass phải loại được khả năng hai runtime cùng thao tác website, không chỉ cho thấy đã gửi lệnh kill.

Test site ghi `runtime_id` và thời điểm mỗi request. **Không được có hai runtime cùng hoạt động cho một profile.** Kiểm phủ định: không tự cấp runtime mới khi chưa có bằng chứng dừng. Request đã tới website trước khi fencing có thể hoàn tất sau đó; Phase 2 xử lý bằng reconcile.

## 6. Kịch bản lỗi

| Tình huống | Hành vi | Trạng thái cuối |
| --- | --- | --- |
| Máy operator mất mạng | Runtime chạy tiếp, control giữ nguyên, sau đó `idle` → tự đóng theo §5.5 | `ready` |
| Worker mất kết nối control plane | Self-fence theo deadline; lease `expired` | `recovery_required` → mở lại khi có bằng chứng (a)/(b)/(c) |
| Worker chết / reboot | Như trên; reboot có `boot_id` mới + container không chạy + reconcile thì đạt (b) — **chỉ** giải quyết "runtime đã dừng" | Vẫn `recovery_required` cho tới khi recovery snapshot commit (nếu quarantine còn) **hoặc** admin chấp nhận mất thay đổi sau checkpoint cuối (audit) → `ready` |
| Agent crash, container còn | Deadman kill sau deadline; agent restart reconcile trước khi nhận start, phát stop evidence (a) | Như trên |
| Container/VM bị pause | Không failover; `recovery_required` cho tới khi có bằng chứng | Admin xử lý |
| Upload lỗi khi checkpoint định kỳ | Retry; runtime chạy tiếp; cảnh báo | — |
| Upload/commit lỗi khi đóng | Quarantine + `recovery_required` (§5.4) | Admin/agent retry |
| Commit bị từ chối (token cũ) | Orphan; runtime đã bị fence | `conflict` nếu là close/recovery |
| Không có worker tương thích | Chặn | `runtime_incompatible` |
| Restore lỗi (checksum/giải mã) | Không launch, không tự lùi revision | `sync_error`, admin chọn |
| Khôi phục profile mà binding bị chiếm | Không runnable | `binding_conflict` |

Worker không giữ snapshot sau khi đóng (tmpfs xóa), trừ quarantine. Dashboard có thể cache metadata để **xem**; mọi lệnh mở đi qua §5.3.

## 7. Backup, GC, khôi phục (A-08)

- **Bộ backup nhất quán** gồm:
  - DB dump nhất quán (snapshot transaction);
  - bản copy hoặc version của **mọi object mà dump tham chiếu**;
  - danh sách key version cần để giải mã.

  Mỗi bộ có **manifest** kiểm checksum: thời điểm bắt đầu/kết thúc, DB snapshot ID, danh sách object và key version. Có thể pin object trước dump rồi copy async, nhưng bộ chỉ được đánh dấu **usable** khi manifest đầy đủ và đã xác minh.
- **GC không xóa** object:
  - là head;
  - là base của runtime (Phase 2: hoặc của job);
  - đang recovery/quarantine;
  - là revision trước migration được giữ;
  - được **bất kỳ backup chưa hết retention** tham chiếu.

  Retention DB 14 bộ ngày + 8 bộ tuần kéo theo retention object/key của chính các bộ đó. Quy tắc phiên (10 revision gần nhất + 1/ngày trong 30 ngày; orphan 30 ngày) **không ghi đè** quy tắc backup.
- **Khóa:**
  - master key có ít nhất hai bản offline đã kiểm đọc được;
  - xoay khóa có version, không hủy key cũ trước khi hết mọi dữ liệu/backup tham chiếu;
  - bucket backup dùng **credential/policy xóa tách biệt** (một bucket khác mà cùng quyền delete thì chưa đủ chống xóa nhầm).
- **Mục tiêu ban đầu:**
  - mất worker thì có thể mất thay đổi sau **checkpoint cloud đã commit thành công cuối**. 10 phút là chu kỳ mục tiêu khi hệ thống khỏe, **không** phải cận trên khi checkpoint/upload thất bại; UI và cảnh báo hiện **tuổi checkpoint thành công cuối**. Quarantine chưa upload có thể mất cùng worker;
  - mất toàn control plane thì RPO mục tiêu ≤ 24 giờ khi backup hằng ngày thành công;
  - RTO đặt sau restore drill, không bịa số.

  Không chấp nhận được thì thêm PITR/backup dày hơn **trước rollout**.
- **Gate 4-P1 restore drill** trong môi trường sạch:
  - bộ mới nhất **và** ít nhất một bộ cũ sau khi chạy GC mô phỏng retention;
  - xác minh DB + object + key, đúng revision, đúng identity;
  - thử trường hợp key thiếu hoặc sai.

  Snapshot ở quarantine chưa upload **không** tính là đã backup.

## 8. Tiêu chí kiểm chứng khi đổi worker/nhân sự (Gate 1/1B)

1. Tối thiểu 3 lần restart qua **fork server trên Linux x86_64 production host class**, trên **ít nhất hai worker** tương thích, sau đó handoff giữa hai máy operator.
2. Hai profile test được chọn sao cho có khác biệt quan sát được, để chứng minh binding riêng. **Không** yêu cầu mỗi profile trong hàng nghìn có UA/screen/WebGL độc nhất.
3. Các trường "Output phải kiểm" (§2.2) giống nhau giữa các lần mở trong cùng profile, trên trang probe mới.
4. Exit IP và country đúng ProxyReference. Timezone/locale của browser = identity.
   - Fixture test cố ý chọn operator có timezone/ngôn ngữ **khác** profile, để phát hiện phụ thuộc client.
   - Khi vận hành, operator và profile tình cờ cùng timezone là bình thường.
5. Cookie/localStorage (± IndexedDB) của lần trước còn ở lần sau, kể cả khi người mở hoặc worker khác.
6. Khi handoff: `runtime_id`, `fencing_token` và PID browser trong container không đổi; `control_epoch` tăng; A **không** gửi được input, paste hay REST sau barrier (kiểm bằng log agent + test site).
7. Canvas và trường "Không cam kết" ghi để quan sát, không tính đạt/trượt.
