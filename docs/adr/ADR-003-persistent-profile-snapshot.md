# ADR-003 — Lưu phiên bằng thư mục profile của engine, chỉ chụp sau khi đóng sạch

Trạng thái: **Chấp nhận có điều kiện** (REVIEW_V4 → V6 ngày 10/10/2026). Bản 4 dưới đây đưa hai quyết định REVIEW_V6 §4 đã duyệt vào hợp đồng: xóa rồi áp lại LS/IDB khi restore có overlay, kèm hợp đồng mất dữ liệu theo loại, và thêm một launch tuần tự. V5-01, V5-03, V5-04 **Closed DEV**; trạng thái từng mục ở `docs/plan/REVIEW_V6_STATUS.md`. M2 tiếp tục. Chưa nghiệm thu production (S1b, `docs/plan/S1B_ACCEPTANCE.md`).

## Bối cảnh

- Plan v3 chọn storageState-first vì gắn với REST server Camofox (Node).
- Task v3 chuyển sang runner Python của FoxProfile. Runner này dùng **persistent context** cho cả hai engine:
  - Camoufox `user_data_dir`;
  - Chromium `launch_persistent_context`.
- Thư mục profile giữ được nhiều trạng thái hơn storageState (IndexedDB, service worker, permission, cache tùy chọn). Đổi lại nó gắn chặt với engine và build.
- Hợp đồng review vẫn giữ: không tar thư mục đang chạy; checkpoint khi phiên đang mở phải định nghĩa được lượng dữ liệu có thể mất; không hứa RPO 10 phút khi không có checkpoint cloud thành công tương ứng.

## Quyết định

| Loại snapshot | Format | Khi nào | Đủ để Ready? |
| --- | --- | --- | --- |
| `initial` (r0) | `initial-empty/v1`: bản rỗng có kiểu riêng, plaintext 0 byte, đi qua đủ pipeline (seal → upload → commit) | Lúc tạo profile, dưới maintenance lease | Có (profile chưa từng chạy) |
| `full` | `camoufox-profile/v1` hoặc `chromium-user-data/v1`: tar thư mục profile, **bỏ** HTTP/disk cache (Camoufox `cache2`; Chromium `Cache`, `Code Cache`, cache GPU/shader), crash dump, file lock, socket, `Singleton*`, `.parentlock`. Bỏ thêm `Service Worker/CacheStorage` của Chromium (vị trí Cache API cũ). Đây không phải "bỏ mọi Cache API": Cache API của Camoufox (`storage/default/<origin>/cache`) và `Default/WebStorage` của Chromium **có** trong full. Danh sách bỏ nằm trong provider, có test | Chỉ sau **clean close**, kèm **receipt** | Có, khi commit của chính runtime đó |
| `overlay` | `storage-state/v1`: Playwright `context.storage_state(indexed_db=True)`, ghi `base_full_rev` (một `full` hoặc r0 đã commit) | Checkpoint khi phiên đang mở | Không. Là điểm khôi phục khi phiên không đóng sạch |

### Receipt đóng sạch (V4-02, V5-01)

Runner chỉ ghi receipt khi đủ các điều kiện sau:
- lần đóng do agent yêu cầu, lúc runtime đã **running** (đã qua READY);
- startup đã settle qua barrier chung của mọi đường close;
- context đóng không lỗi trong giới hạn thời gian;
- không còn process browser.

Close trong lúc khởi động không bao giờ ghi receipt. Startup không settle được thì container kết thúc không sạch, không có CLOSED. Process nào runner không đọc được (`/proc` lỗi quyền) tính là **còn chạy**. Marker cũ bị xóa ngay đầu mỗi lần chạy.

- Receipt ghi nguyên tử: file tạm → fsync → rename → fsync thư mục.
- Receipt gồm `profile_id`, `runtime_id`, `fencing_token` (generation), `engine`, `build`, `identity_checksum`, `boot_id`, `reason`, `clean: true`.
- `pack` từ chối thư mục không có receipt hoặc còn file lock. Receipt nằm trong manifest bên trong bản full.
- Coordinator kiểm receipt khớp **mọi** trường bắt buộc: `receipt_version`, operation, profile, runtime, generation, `boot_id` của runtime, build và identity hiện hành. Profile không có identity hiện hành thì không có full managed.
- **Đường pack managed** (agent đóng phiên) truyền receipt mong đợi của agent, đối chiếu với build của image, và mount volume chỉ-đọc. Hàm tiện ích `pack(expected=None)` vẫn tồn tại cho công cụ/test, nên không phát biểu "mọi lời gọi pack đều bắt buộc receipt mong đợi". Worker sản phẩm chỉ dùng đường đã bound; gọi tiện ích trần không được coi là bằng chứng managed.

### Ready dựa trên trạng thái dữ liệu, không dựa trên process (V4-03)

Mỗi runtime có `data_state` tách khỏi trạng thái process:

| `data_state` | Khi nào |
| --- | --- |
| `unstarted` | Vừa cấp |
| `dirty` | Đã `activate`, hoặc có stop proof mà không chứng minh được container chưa từng chạy |
| `never_started` | Bằng chứng dương tính (V5-02): coordinator chưa từng chấp nhận lần renew đầu (`first_granted_at` rỗng, nên không agent nào được tạo container), **hoặc** agent có entry journal (ghi fsync trước create/start) cho thấy chưa tạo hoặc chưa start, và không quan sát thấy container chạy. Thiếu journal hoặc đã thấy RUNNING thì `dirty` |
| `final_committed` | Bản full có receipt của **chính runtime này** đã commit (trực tiếp, hoặc qua recovery của đúng operation close đó) |
| `accepted_loss` | Admin chấp nhận head cũ, có audit |

- Profile chỉ Ready khi không còn runtime nào ở `dirty`, cộng các điều kiện cũ: không lease, không runtime thiếu stop proof, không operation pending.
- Browser đã chết **không** có nghĩa phiên cuối đã lưu: crash trước checkpoint đầu, hoặc thay đổi sau checkpoint đã commit, đều ra `recovery_required`.
- `accept_head` chỉ giải quyết phần phiên. Xung đột base (`conflict`) được chốt theo head. **`binding_conflict` giữ nguyên**, guard nằm trong nghiệp vụ, không chỉ ở UI.

### Bảng loại snapshot (V5-03)

Kiểm ở lúc registration và kiểm lại trước commit:

| Loại | Format | Điều kiện |
| --- | --- | --- |
| initial (r0) | `initial-empty/v1` | Chỉ cho operation `initial`; không base, không receipt; plaintext rỗng (kiểm khi restore) |
| overlay | `storage-state/v1` | Operation `checkpoint` hoặc `close`. Base bắt buộc là full hoặc r0 đã commit, cùng build và identity version, không mới hơn base của chính nó. Không bao giờ có receipt. Không bao giờ là bản cuối |
| full | format của build (`camoufox-profile/v1`, `chromium-user-data/v1`) | Không base. Full của runtime (`close`) bắt buộc có receipt hợp lệ. Chỉ full hợp lệ mới đánh `final_committed` |

Mọi snapshot phải được seal cho identity version hiện hành của profile.

### Một artifact bất biến cho mỗi operation (V4-03)

- Pipeline **resolve trước**: operation đã commit thì trả lại đúng revision cũ; đã orphan thì báo `base_mismatch`; đã đóng thì từ chối.
- Mỗi operation dữ liệu seal **một lần**. Lần thử lại (mất ACK, agent restart, hai exporter) dùng lại bản trong quarantine. Nội dung khác cho cùng operation bị từ chối (`artifact_conflict`).
- DB ràng buộc một snapshot cho mỗi operation (unique). Lần đăng ký đầu tiên gắn snapshot; snapshot khác thì bị từ chối (`snapshot_conflict`). Lần đăng ký lại phải trùng mọi metadata: sha256, size, format, engine, build, envelope, receipt, base_full_rev.
- Trigger: snapshot bất biến, trạng thái chỉ đi tới; operation đã kết thúc không đổi được nữa.
- **Quarantine:**
  - Ghi nguyên tử: ciphertext trước, manifest sau, mỗi file qua temp + fsync + rename.
  - Mỗi lần đọc đều kiểm size + sha256 với manifest bất biến. Sai thì chuyển sang `corrupt/`, không upload, không commit, không Ready.
  - Manifest hỏng được cô lập, không che các bản pending khác.
- **Object store:**
  - Tạo object có điều kiện (`If-None-Match: *`; SeaweedFS đã đo trả `PreconditionFailed`; R2 kiểm ở S1b).
  - Chỉ NotFound mới là "chưa có". Lỗi HEAD khác thì không PUT.
  - Object đã có thì kiểm bytes, không ghi đè. Digest đọc lại phải bằng manifest trước khi đăng ký và commit.

### Overlay, lineage, khôi phục

- **Lineage:** overlay chỉ đặt trên một full (hoặc r0) đã commit của cùng profile và cùng build, không mới hơn base của chính nó. FK `(profile_id, base_full_rev) → session_revision` nên **base không thể bị GC** khi overlay còn trỏ tới.
- **Áp overlay** (V5-04; duyệt ở REVIEW_V6 §4): **khi restore head có overlay** (điều kiện trong mã là `overlay is not None`). Crash recovery là trường hợp chính nhưng không phải duy nhất. Có thêm một lần launch riêng, chạy **tuần tự** trong cùng runtime và lease, trên mạng cô lập: lần áp phải đóng sạch và kiểm xong thì lần vận hành mới khởi động. Không phải runtime thứ hai chạy đồng thời. Lỗi ở bất kỳ bước nào thì không tới READY.
  1. Xóa localStorage và IndexedDB của **mọi** origin khỏi bản full đã giải nén, nên checkpoint là nguồn duy nhất của chúng: database hay origin đã xóa trước checkpoint không thể sống lại. Cookie đặt lại qua API.
  2. Browser khởi động với service worker bị chặn và **không có mạng**.
  3. Áp từng origin của checkpoint. Trang được phục vụ tại chỗ qua route ở mức context; database hiện có được liệt kê từ chính trang. Với Chromium, trang đó còn bật `Network.setBypassServiceWorker`, vì worker đã có trong profile không bị tuỳ chọn launch chặn.
  4. Đọc lại ngay trên trang đó (không mở trang mới mà worker có thể chặn) và so với checkpoint. Đóng browser, quét đĩa tìm storage của origin không có trong checkpoint. Lệch thì không chạy.
  5. Launch vận hành. Phần ngoài cookie/LS/IDB theo bảng mất dữ liệu bên dưới, không phải "mọi thứ khác lấy từ full".
- Xóa database bị **blocked** quá giới hạn là lỗi, không phải thành công. Giá trị Playwright chỉ mã hóa được (`*Encoded`) thì cũng không chạy.
- **Cổng mạng (managed launch):** container tạo trên mạng internal cô lập. Runner báo `STARTED` (browser đã khởi động, overlay đã áp và kiểm), lúc đó agent mới nối mạng proxy. Runner chạy **preflight bắt buộc** qua chính browser và proxy, rồi mới `READY` (sẵn sàng vận hành). Launch spec managed thiếu probe thì bị từ chối trước khi có browser (`runtime/preflight.py`). Production chỉ nhận HTTPS. Phải có egress kỳ vọng: egress khác kỳ vọng, status không 2xx, body không đọc được hay proxy lỗi đều không tới READY và không fallback đi thẳng. Probe phải trả lời **trực tiếp** (2xx JSON, không redirect; REVIEW_V7 V7-01). Runner gọi nó bằng `fetch` từ một trang trắng của chính browser với `redirect: "manual"`, không kèm cookie: browser không bao giờ đi theo redirect, nên đích của redirect (kể cả HTTP) không nhận request nào. Response phải đến từ đúng URL đã cấu hình, và trong lúc probe không được phát sinh request nào khác. Flow DEV này **chưa** chứng minh chặn toàn bộ egress production (S1b).

#### Hợp đồng mất dữ liệu khi restore có overlay (REVIEW_V6 §4, đã duyệt)

| Dữ liệu | Khôi phục tới |
| --- | --- |
| Cookie, localStorage, IndexedDB (phạm vi được hỗ trợ) | Trạng thái checkpoint đã commit. Deletion đã kiểm trong fixture. Thay đổi sau checkpoint có thể mất |
| Cache API của fingerprint-chromium (trong `Default/WebStorage`, vùng bị reset) | **Bị xóa, overlay không khôi phục.** Không hứa về lại full base; không coi là HTTP cache vô hại. Ứng dụng dùng Cache API có thể mất dữ liệu offline |
| Cache API của Camoufox | Reset của provider giữ phần này **như full base đã pack**. Thời điểm phục hồi là của full, không nâng lên thời điểm overlay |
| Service worker, permission, trạng thái khác | Chỉ theo full base, trong phạm vi provider thực sự lưu/giữ. Không gộp thành bảo đảm toàn bộ profile ở thời điểm checkpoint |
| HTTP/disk cache | Không có trong full, nên không khôi phục ở nhánh nào |
| Restore chỉ có full | Không qua bước xóa/áp này; theo hợp đồng full và danh sách bỏ của provider |

Readback hiện kiểm giá trị/khóa cookie và store/record IndexedDB. Đây chưa phải kiểm exhaustive mọi thuộc tính cookie, index hay kiểu dữ liệu IDB. Giá trị `*Encoded` fail-closed: đây là giới hạn đang giữ, không phải đã hỗ trợ.

- **RPO theo loại dữ liệu:** cookie/LS/IDB về thời điểm checkpoint cuối đã commit; phần còn lại theo bảng trên, nhiều nhất là thời điểm full cuối. Thời điểm của một overlay không được dùng để nói cả profile mới tới lúc đó.
- **Staged restore** (mã sản phẩm `agent/restore.py`): head → (full [+ overlay]) theo lineage → kiểm digest, AAD, engine, build, identity version, receipt bên trong → giải nén vào **volume mới**. `unpack` dùng staging, kiểm build, số file, dung lượng và tính lại digest nội dung trước khi publish. Không kiểm đạt thì xóa volume, không start.
- **Thứ tự sau crash:** khôi phục từ head (full hoặc full + overlay); thay đổi sau checkpoint cuối là mất, chỉ Ready khi admin chấp nhận có audit.

### Quy tắc giữ nguyên

- **RPO theo loại dữ liệu** (bảng trên): không dùng một mốc cho mọi loại. UI hiện riêng "Checkpoint lúc …" (cookie/LS/IDB) và "Bản đầy đủ lúc …" (phần còn lại), cả hai theo commit thật. Việc này cần API phân biệt checkpoint với full (M3). Không hứa RPO 10 phút khi không có checkpoint cloud thành công tương ứng.
- Mã hóa, `snapshot_id`/`operation_id`, CAS `expected_base_rev`, maintenance lease và quarantine giữ theo CLOUD_SYNC_DESIGN §4.2–4.4 và §5.
- Maintenance hết hạn chỉ tiếp tục bằng một **recovery attempt mới** của đúng operation dữ liệu gốc, với token mới. Token cũ không commit được; lease hết hạn không hồi sinh; không tự Ready.
- **Không trộn engine.** Restore kiểm `engine`, `engine_build` và `snapshot_format` trước khi giải nén.
- Chromium ghim `--password-store=basic`.
- Nâng build trong cùng engine phải có migration và rollback đã kiểm. Giữ revision trước nâng cấp.

## Bằng chứng

| Lớp | Ở đâu |
| --- | --- |
| Protocol coordinator/storage | `backend/tests/test_coordinator.py`, `test_store.py` (Postgres + SeaweedFS thật) |
| Browser runtime/fencing | `spikes/s1_6_fencing` (container thật, tiến trình agent thật) |
| Browser → export → commit → restore/recovery | `spikes/s1_3e_lifecycle`, chấm riêng từng engine |

## Diff so với CLOUD_SYNC_DESIGN v3

| Mục | v3 | Bản này |
| --- | --- | --- |
| §1.5 | "Chỉ đồng bộ snapshot xuất qua API engine (storageState)" | Đồng bộ `full` (sau clean close, có receipt) và `overlay` (storageState khi đang mở). Không bao giờ tar thư mục đang chạy |
| §4.1 | storageState-first | Persistent profile là mặc định theo engine. storageState là overlay checkpoint có lineage |
| §4.4 Ready | Ready khi final commit + browser đã dừng | Ready theo `data_state` của từng runtime (bảng trên). Overlay một mình không đủ |
| §5 agent | Deadline tương đối | Grant mang **deadline tuyệt đối** trên CLOCK_BOOTTIME của worker + boot id; cổng create/start; journal bền; Docker trả lời không rõ thì là `unknown` |
| Lease, fencing, death proof, maintenance | — | Không đổi nguyên tắc; bổ sung tiếp tục maintenance có fencing |
