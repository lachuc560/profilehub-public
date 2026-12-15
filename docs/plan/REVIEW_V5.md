# ProfileHub — Review V5

Ngày: 10/10/2026. Reviewer: Codex và Astra, review độc lập phần Coordinator/persistence.

**Kết luận: PASS WITH REQUIRED CHANGES. Tiếp tục M2 cho cả hai engine.** Bản v2 đã sửa nhiều lỗi quan trọng của vòng trước và có vòng đời lưu/khôi phục thật trong DEV. Công nhận cụ thể các phần đã đạt bên dưới; không đặt lại toàn bộ V4-01…06 về Open. **Chưa đóng trọn V4-02/V4-03 ở mức DEV và chưa nghiệm thu M2/Gate 1 hoặc production:** còn bốn nhóm lỗi có đường thực thi cụ thể.

Giữ Python/FoxProfile reuse, Camoufox + fingerprint-chromium, UI v2, worker tập trung và cloud sync. Không mở lại kiến trúc, không yêu cầu viết lại phần đã dùng được, không thêm BrowserLeaks vào điều kiện tiếp tục code.

## 1. Trả lời các câu hỏi trong prompt V5

| Mục xin duyệt | Kết luận | Cơ sở và giới hạn |
|---|---|---|
| Proof trong lúc launch chưa xong | **Đóng đường lỗi agent cũ trong phạm vi đã thử; V4-01 còn một phần** | Create intent có journal, stop chờ create settle rồi remove/inspect; start chỉ khởi động container đã tồn tại. Source và S1.6 mới phủ race này. Còn normal close/SIGTERM trong lúc `Runner._launch()` đang chạy, xem V5-01. |
| Ready khi phiên cuối chưa giải quyết | **Đóng đường lỗi “không pending thì Ready” cũ** | `runtime.data_state` đã tách process proof khỏi dữ liệu. Crash trước/sau checkpoint giữ recovery_required; admin accept không xóa binding_conflict. Đầu vào `never_started` và final-full classification vẫn cần sửa V5-02/03. |
| Quarantine hỏng vẫn tới commit | **Đóng lỗi cụ thể cũ** | Kiểm size/hash local, so bound metadata và so verified upload digest trước commit; test replace/truncate có trong gói. |
| Retry, object store, maintenance, expiry, grant | **Đạt các sửa DEV được liệt kê, với phạm vi ở §2** | Có immutable binding, conditional PUT, publish quarantine nguyên tử, maintenance attempt mới, expiry recheck, absolute grant và pusher ngoài lock. Không yêu cầu làm lại. |
| Persistence/S1.3E theo engine | **Công nhận flow DEV 22/22 bước cho từng engine; còn required changes** | Full thật, receipt, typed r0, lineage/FK, full+overlay restore và admin-accepted recovery đã có. Guard loại snapshot và IndexedDB blocked còn thiếu, nên chưa đóng toàn V4-02/03. |
| `never_started` từ journal fsync | **Chấp nhận nguyên tắc, chưa chấp nhận mọi nhánh hiện tại** | Cần bằng chứng dương tính rằng chưa start, loại trừ launch đang pending, reconcile đúng ownership và container đã absent. Không suy “chưa chạy” từ journal thiếu hoặc bỏ qua việc vừa quan sát container đang chạy. |
| `runner_grant_lapsed` | **Chấp nhận** | Khi không chứng minh được runner đã nhận grant mới trước deadline cũ, fence sớm là lựa chọn fail-closed phù hợp. Đây không phải death proof hay lý do tự Ready. |
| V4-04/05/06 và S1b | **Điều kiện chính đã rõ; bổ sung cách kiểm trong §6** | Chưa đủ evidence native x86_64/proxy thật/sandbox effective. Mapping trong report nhất quán, nhưng gói chưa đủ input để reviewer tính lại source digest. |

## 2. Những phần đã sửa được công nhận

Đường dẫn trong báo cáo tương đối thư mục `code/` của ZIP, trừ khi ghi khác. Đây là closure các đường lỗi cụ thể, không phải chứng nhận mọi hành vi của module.

| Phần | Source/evidence | Trạng thái |
|---|---|---|
| Agent create/start/stop | `backend/profilehub/agent/fencing.py:218–252,363–412`; tests stop-during-create/start; S1.6 hai ca Docker thật | Chờ create đang chạy, remove container và require absent trước proof đã thay đường callback cũ. |
| Docker không trả lời | `agent/docker.py:50–65`; tri-state tests, ca unreachable daemon | Đã phân biệt UNKNOWN với ABSENT; reviewer kiểm cô lập lỗi daemon trả UNKNOWN. |
| Agent restart cùng boot | Journal, agent instance, reconcile; `test_agent_restart_on_the_same_boot_reconciles_a_live_container`; S1.6 SIGKILL | Có evidence và ràng buộc mới thực chất. Ca thiếu/không đáng tin journal vẫn theo V5-02. |
| Ready sau crash | `coordinator/core.py:101–124,569–577,602–624`; crash before/after checkpoint tests | Không còn dùng absence-of-pending làm bằng chứng phiên đã lưu. |
| Quarantine corruption | `coordinator/store.py:236–243`; `pipeline.py:117–130`; `test_damaged_quarantine_is_never_uploaded_or_committed` | Size/hash và verified digest đều được kiểm trước commit. |
| Một artifact/operation | `pipeline.py:60–96`; `core.py:363–413`; migration 0004 unique/triggers | Resolve/reuse, immutable binding và retry toàn export đã có; test hai exporter và 5 điểm lỗi. |
| Conditional object creation | `store.py:62–90` | If-None-Match, phân biệt NotFound, verify object thắng race; đạt DEV SeaweedFS, R2 giữ kiểm riêng. |
| Quarantine publish/scan | `store.py:154–197,208–243` | Temp/fsync/rename; ciphertext trước manifest; file lỗi không che các entry khác. |
| Maintenance hết hạn | `core.py:148–198,450–465`; test hai lần hết hạn | Attempt/token mới, giữ original data operation, attempt cũ superseded và stale token không commit. |
| Expiry tick | `core.py:583–598` | Kiểm lại expiry sau lock; đóng race scan-before-lock đã chỉ ra. |
| Absolute grant | `runtime/grant.py`; `agent/clock.py`; grant tests | Deadline gắn boot/runtime, input hữu hạn, expiry latch. Reviewer kiểm delayed initial grant và không hồi sinh sau expiry. |
| Deadman lúc startup | `runner.py:479–503,570–578` | Control/watchdog hoạt động trước khi browser start xong, có cancellation cho expiry; không đồng nghĩa normal close đã được serialize, xem V5-01. |
| Grant push ngoài lock | `agent/fencing.py:285–301` | I/O trên pusher riêng; deadline runner được theo dõi. `runner_grant_lapsed` hợp lý ngay cả khi ACK push mất khiến có false fence. |
| Typed r0, base retention | ADR-003 mới, S1.3E, migration 0004 FK | Đã có typed-empty flow và FK giữ base được tham chiếu. Cần enforce đầy đủ loại snapshot theo V5-03. |
| Runtime cap-drop | `spikes/s1_6_fencing/backend.py:84–91` | Có `--cap-drop=ALL`, NNP, read-only và seccomp trong đường launch mới dùng bởi S1.6/S1.3E. Sandbox effective vẫn là gate riêng. |

## 3. Bốn nhóm sửa còn lại

### V5-01 — Blocker nghiệm thu DEV: normal close có thể ghi clean receipt trước khi startup kết thúc

Thuộc **V4-01/V4-02**, không mở lại race agent đã sửa.

**Vị trí:** `backend/profilehub/runtime/runner.py:358–361,422–476,505–509,554–558,595–598`.

`deadman_loop()` hủy `_start_task`, nhưng `/ph/close` và signal handler gọi thẳng `close()`. Hàm này chưa hủy/join startup đang pending. Nó có thể gọi `provider.stop()`, không thấy process, ghi receipt sạch, set `closed_flag`, rồi `_launch()` mới hoàn tất và tạo browser context. Nhánh `run()` thấy closing chỉ chờ closed và return, không dừng provider vừa sinh ra thêm một lần.

**Reviewer đã tái hiện với thân hàm thật và provider giả lập:**

```text
start_pending → provider_stop → CLOSED(clean=true) → browser_created
```

Ở lúc receipt được ghi, start task vẫn pending; sau đó `context` được tạo trong khi `closed_flag=True`. Đây là kiểm cô lập lifecycle, không phải quan sát browser thật chạy sót trên Docker. Container PID 1 cuối cùng thoát không làm receipt sớm trở thành bằng chứng đúng.

**Sửa:** mọi đường close phải đi qua cùng cancellation/quiescence barrier với startup. Không công bố CLOSED, clean receipt hoặc dừng watchdog khi startup còn có thể tạo process/context. Nếu provider không hủy/join được một cách chắc chắn, kết thúc container theo đường unclean và không ghi clean receipt. Tránh deadlock giữa close lock và startup cancellation.

**Hoàn thiện receipt trong cùng thay đổi:** `_check_receipt()` tại `coordinator/core.py:332–349` đã kiểm profile/runtime/token/build; cần kiểm thêm schema/version, boot của operation/runtime và identity bắt buộc cho managed full. Hiện `boot_id` được ghi nhưng không so, còn thiếu identity row thì bỏ qua identity check. Không dùng những nhánh bỏ qua đó trong managed path.

**Regression tối thiểu:** HTTP close và SIGTERM khi provider start còn pending; provider tạo context trễ; không có receipt sạch trước khi toàn bộ startup settle; không context/process mới sau CLOSED. Giữ test deadman hiện tại.

### V5-02 — Blocker nghiệm thu DEV: thiếu journal có thể bị coi là chưa từng start

Thuộc **V4-01/V4-03** và trả lời trực tiếp quyết định `never_started` trong prompt.

**Vị trí:** `agent/fencing.py:374–406`; `coordinator/core.py:569–577`.

Khi không có handle và không có journal entry, `started=False`. Dù bước inspect ngay sau đó thấy container **RUNNING**, agent remove xong vẫn gửi `never_started=True, journal_entry=False`. Coordinator chỉ cần runtime chưa được activate (`data_state='unstarted'`) và flag never_started/never_created để giải quyết như chưa chạy; không reject sự thiếu bằng chứng này.

Đường lỗi phù hợp với khoảng browser đã start nhưng activate ACK chưa ghi nhận, cộng journal thiếu/được thay mới. Đã tái hiện phần agent bằng code thật, backend ban đầu RUNNING, Coordinator stub: remove xong proof vẫn khai never_started. Chưa chạy đường này trên PostgreSQL/browser thật; source Coordinator cho thấy flag đó được dùng để chuyển data_state.

**Chấp nhận `never_started` khi:** journal/record có ownership đúng và start-attempt được ghi bền vững trước mọi lệnh start; create/start còn pending đã được loại trừ; không có quan sát mâu thuẫn; container đã absent trước proof. Start đã được thử nhưng kết quả không rõ thì coi dirty. Intent được fsync là nền tảng cần thiết, không phải riêng thao tác fsync đã chứng minh chưa chạy.

**Sửa:** missing/unreadable/untrusted journal phải giữ phần dữ liệu unknown/dirty, trừ khi có bằng chứng độc lập chắc chắn về một start chưa từng được nhận/thực hiện. Nếu đã quan sát RUNNING, không bao giờ gửi never_started. Ràng buộc proof với worker/boot/agent instance/runtime; vẫn cho death proof sau remove nhưng giữ recovery_required nếu không đủ bằng chứng dữ liệu. Không cần làm mất đường “stop thắng trước khi start” hợp lệ: hãy chứng minh nó bằng trạng thái bền vững/cổng start, không bằng dictionary hoặc file vắng mặt.

**Regression:** journal thiếu + container RUNNING; journal thiếu + container đã exited trước activate; record mâu thuẫn với inspect; valid never-started vẫn Ready; unknown không tự Ready.

### V5-03 — Major, chặn đóng persistence DEV: overlay vẫn có thể bị coi là final full

Thuộc **V4-02/V4-03**.

**Vị trí:** `coordinator/core.py:352–414,500–505`; `spikes/s1_3e_lifecycle/lifecycle.py:161–204`.

Registration chỉ kiểm lineage nếu caller truyền `base_full_rev`; chưa bắt overlay phải có base, full phải đúng format của engine và không mang overlay base. Kiểm base hiện xem `base_full_rev IS NULL`, chưa xác minh format đó thật sự là full hoặc typed r0. Khi commit, điều kiện đánh `final_committed` chỉ là operation close và receipt khác null.

**Astra đã tái hiện nguyên thân `commit()` với fake DB:** snapshot uploaded có `format='storage-state/v1', base_full_rev=0`, operation close và receipt → tạo rev 1, đánh runtime `final_committed`. Registration hiện không cấm tổ hợp đó. Một overlay thiếu base cũng có thể commit rồi mới bị staged restore từ chối. Đây là guard thiếu trong nghiệp vụ; không cần giả định attacker hay thêm public API mới.

**Sửa:** áp một bảng validation chung ở registration và trước finalization:

| Loại | Điều kiện cần |
|---|---|
| Initial/r0 | `initial-empty/v1`, đúng original initial operation, plaintext rỗng được xác minh ở producer/restore; không dùng nó làm final full của runtime đã chạy. |
| Overlay | `storage-state/v1`, base bắt buộc; base là full hợp lệ hoặc typed r0 đã commit của đúng profile/build/identity; không giải quyết runtime như final full. |
| Full | Format đúng engine/build, không `base_full_rev` của overlay; receipt hợp lệ của đúng runtime/generation/identity/boot. Chỉ final full hợp lệ mới đánh `final_committed`. |

Không cần đổi schema lớn nếu có thể enforce chặt qua format/metadata hiện có. Receipt chỉ hợp lệ về định danh chưa đủ biến bytes overlay thành full.

**Identity/restore cùng nhóm:** AAD giải mã thành công chứng minh envelope nhất quán với giá trị dùng để giải mã. Đường restore hiện lấy identity version từ chính envelope; overlay/r0 còn cần so với version/checksum mong đợi của profile và lineage. Full đã có inner receipt identity check; giữ phần đó.

**Regression:** close+overlay+receipt bị từ chối; overlay thiếu base; overlay trỏ một revision base-null nhưng sai loại; initial ở close sai contract; identity version khác nhưng ciphertext/AAD nội bộ hợp lệ. Không có revision/final_committed khi các guard thất bại.

### V5-04 — Major, chặn đóng exact overlay restore: IndexedDB bị blocked vẫn được coi là xóa xong

Thuộc **V4-03**.

**Vị trí:** `runtime/runner.py:75–79,511–552`.

`deleteDatabase().onblocked = () => res()` coi blocked là thành công. Khi checkpoint bỏ hẳn database cũ nhưng vẫn còn connection giữ database, helper có thể tiếp tục và báo applied dù dữ liệu cũ chưa bị xóa. Test S1.3E hiện chứng minh update/delete record trong flow đã chạy; chưa phủ blocked deletion của cả database/origin.

**Astra đã chạy nguyên `APPLY_ORIGIN_JS` với IndexedDB stub phát onblocked:** hàm trả `{localStorage:0}` thành công trong khi `oldDatabaseStillExists=true`. Đây là kiểm nhánh code, không tuyên bố browser của tác giả đã gặp blocked trong run hiện tại. Ý nghĩa sự kiện blocked được đối chiếu tài liệu MDN [IDBOpenDBRequest: blocked event](https://developer.mozilla.org/en-US/docs/Web/API/IDBOpenDBRequest/blocked_event).

**Sửa:** chờ delete success trong thời gian có giới hạn và quiesce/đóng các connection giữ dữ liệu, hoặc fail closed; không resolve success trên blocked. Nếu không áp đầy đủ, không READY và không tạo full như một restore thành công. Verify dữ liệu phải bị xóa đã biến mất. Giữ việc từ chối `*Encoded` chưa hỗ trợ; không cần mở rộng hỗ trợ mọi kiểu dữ liệu ngay.

**Cùng đường restore:** `page.route()` không đủ chứng minh toàn persistent context không có egress trong lúc apply. Playwright ghi rõ routing có giới hạn với Service Worker ([Network](https://playwright.dev/python/docs/network), [BrowserContext](https://playwright.dev/python/docs/api/class-browsercontext)). Full giữ Service Worker, nên cần ràng buộc cô lập có hiệu lực cho cả giai đoạn startup/apply và test có SW/background activity. Đây là hoàn thiện cam kết “không đi ra mạng trước khi apply xong” đã ghi trong ADR; gói hiện tại không chứng minh đã có leak. Không cần mở BrowserLeaks hoặc platform testing cho việc này.

**Regression:** xóa cả database; xóa cả origin; giữ connection để tạo blocked; restore có Service Worker. Chỉ khi đã áp đúng toàn bộ mới chuyển READY.

## 4. Persistence và mức công nhận từng engine

| Thành phần | Camoufox | fingerprint-chromium |
|---|---|---|
| S1.6 theo evidence | **16/16 ca đạt**, arm64 DEV, 329.3s | **16/16 ca đạt**, amd64 giả lập, 364.6s |
| S1.3E theo evidence | **22/22 bước đạt**, 56.6s | **22/22 bước đạt**, 92.9s |
| Full thật + receipt + handoff volume mới | Công nhận flow đã đo | Công nhận flow đã đo |
| Crash sau checkpoint → recovery_required → admin accept → full+overlay | Công nhận flow đã đo | Công nhận flow đã đo |
| Đóng trọn V4-02/03 DEV | **Chưa**, V5-01…04 còn ảnh hưởng | **Chưa**, cùng code và cùng điều kiện |
| Native x86_64 / production / tài khoản thật | Chưa qualified | Chưa qualified |

Chuỗi S1.3E đã khác rõ vòng trước: r0 typed empty → overlay r1 trên r0 → full r2 có receipt → overlay r3 trên full r2 → crash/recovery_required → admin chấp nhận head r3 → runtime mới restore full r2 + overlay r3 → full r4/r5. Có so cookie, localStorage, IndexedDB và thay đổi/xóa dữ liệu qua browser thật; tampered object và wrong identity bị từ chối theo evidence. Không còn chỉ là arbitrary bytes cộng các test rời rạc.

Gọi đúng phạm vi: đây là **restore head đã được admin chấp nhận sau crash**. Retry pending upload/commit với maintenance token mới là test S1.3 riêng. Không trình bày flow admin accept thành tự động cứu mọi thay đổi chưa checkpoint.

Staged restore trong `spikes/s1_3e_lifecycle/lifecycle.py:161–207` kiểm outer digest/size, AAD, engine/build, inner receipt/identity trên volume mới và xóa volume khi fail. Công nhận guard này. `runtime/snapshot.py` cũ đứng riêng không phải lý do phủ nhận flow wrapper mới. Khi nối vào M2, đưa guard vào đường sản phẩm dùng chung; không để chỉ script spike có kiểm còn worker production gọi thẳng unpack.

Các trường inner `content_sha256/files/bytes` hiện được copy vào report mà chưa tính lại. Outer ciphertext hash/GCM vẫn bảo vệ bytes; không diễn giải thiếu inner recompute thành bypass mã hóa. Hoàn thiện bằng kiểm các trường inner có tính quy phạm, hoặc ghi rõ trường nào chỉ diagnostic và không gọi nó là validation đã pass.

RPO phải diễn đạt theo dữ liệu được checkpoint: overlay gồm các loại state hỗ trợ; Service Worker, permissions và phần ngoài overlay quay về full base. Không dùng một timestamp overlay để hứa toàn bộ profile đều mới đến thời điểm đó.

## 5. Đã kiểm trực tiếp và phần dựa trên evidence tác giả

**Gói:** `S1_3_S1_6_evidence_v2.zip`, SHA-256:

```text
dd960a6f7e2a01735259262b0e9c49767d7fc5f4fdb7811752ffe4ebfdc37acc
```

Đã kiểm **99/99** file trong `SHA256SUMS`; bốn checksum report riêng đều khớp. Các image ID và source SHA trong `image-map.json` khớp bốn report. Image IDs được báo cáo:

- Camoufox: `sha256:2bb961792d77ea7b0a59d29fa6a9bb8a3e27cdf80fca6c1d9ed12563b2a13913`.
- fingerprint-chromium: `sha256:a5da1d7302d463e7b8dabda48935d633611ccf557f4230204553da6821a776ff`.
- Source label: `918efd6e88c865ef8bf35e425cef32e5adf1a484f97a571196fe7f9c27e5e255`.

| Reviewer thực hiện | Kết quả |
|---|---|
| Đọc diff/source/SQL/tests/status/ADR/report, so baseline | Phân biệt được đường lỗi đã sửa và nhánh còn thiếu; Astra review Coordinator/persistence độc lập. |
| Absolute grant + expiry latch, thân hàm thật | Delayed grant giữ deadline 108 khi nhận ở 105; renew lúc 108 bị từ chối. |
| Docker inspect lỗi daemon, thân hàm thật | UNKNOWN, đóng lỗi cũ coi daemon error là absent. |
| Normal close trong startup, Runner thật + provider stub | Tái hiện clean receipt/CLOSED trước browser-created, V5-01. |
| Agent stop với journal thiếu + backend RUNNING | Tái hiện never_started=true, journal_entry=false, V5-02; Coordinator stub trong phép kiểm. |
| Astra: commit overlay như full, hàm thật + fake DB | Tái hiện `final_committed`, V5-03; không phải real PostgreSQL commit. |
| Astra: APPLY_ORIGIN_JS + IDB event stub | Tái hiện success khi blocked và DB cũ còn, V5-04; không phải test browser thật. |
| Chạy `code/runtime/source_digest.py` từ gói | Không tính lại được: thiếu `code/backend/pyproject.toml`; còn thiếu những input source/requirements và path Dockerfile/entrypoint đúng cấu trúc repo. |

**Tác giả cung cấp, reviewer đã đối chiếu nội dung nhưng không chạy lại:** JUnit/pytest báo **142 passed, 0 failed, 0 skipped, 42.40s**. Trong đó 81 ca thuộc coordinator (36), agent (19), grant (16), store (10); 61 ca còn lại thuộc API M1, engine và vault. Không gọi cả 142 là test lifecycle mới. S1.6 16/16 cho từng engine, không tick error; S1.3E 22/22 cho từng engine, quarantine còn 0 và không scan error.

Đã có SIGSTOP/SIGKILL tiến trình agent thật trong script/evidence. Cụ thể, ca SIGKILL kill cả process group, đợi quá TTL/deadman rồi agent instance mới reconcile; nó không phủ mọi thời điểm crash trong một Docker create đang pending hoặc immediate restart. Nhãn shim của các ca khác đã chỉnh đúng. Không yêu cầu xóa các kết quả đã pass; chỉ không suy rộng hơn ca đã chạy.

Không chạy lại full pytest, PostgreSQL/SeaweedFS, Docker/browser hoặc VPS trong review này; chưa rebuild image. Source label là liên kết tốt hơn trước nhưng chưa phải bằng chứng reviewer tái tính/rebuild độc lập.

## 6. Trạng thái V4-01…06 và điều kiện S1b

| ID | Sau V5 | Điều kiện còn lại |
|---|---|---|
| V4-01 | **Partial, nhiều nhánh đã đóng** | Normal close/start barrier và never_started còn V5-01/02. Grant absolute, unknown Docker, create gate, expiry recheck, pusher đã được ghi nhận. |
| V4-02 | **Partial** | Receipt atomic/binding đã có; cần đảm bảo thời điểm phát hành đúng, boot/schema/current identity bắt buộc trong managed path. |
| V4-03 | **Partial, có E2E DEV thực** | V5-02/03/04; chuyển guard staged restore vào đường sản phẩm, làm rõ inner diagnostics/RPO. Lỗi Ready-no-pending, quarantine corruption, retry/maintenance cũ được giữ trạng thái đã sửa. |
| V4-04 | **Partial** | Restore compatibility có tiến bộ. Còn qualification theo engine/build/worker class và operational-ready với proxy/egress/display/identity measurements đã cam kết. |
| V4-05 | **Partial** | Cap-drop đã có. Còn chẩn đoán sandbox effective, AppArmor và worker production. Launch thành công không thay bằng chứng sandbox. |
| V4-06 | **Partial** | Raw output/diff/image mapping đã tốt hơn. Còn source digest có thể tính lại, pin/rebuild từ môi trường sạch và đối chiếu đầy đủ baseline V4. |

Các điều kiện S1b đã rõ về hướng; ghi thành acceptance evidence cụ thể để không phải hỏi lại reviewer:

1. **Worker x86_64 native, từng engine riêng:** engine/build/image/worker-class được ghim; agent và runtime dùng boot clock phù hợp. Có timeline cho partition, delayed/lost ACK, agent SIGSTOP/SIGKILL, immediate restart/reconcile, VM reboot/suspend và Coordinator/DB restart. Không dùng kết quả giả lập amd64 thay native qualification.
2. **Operational-ready:** proxy thật/HTTPS probe theo S1.2, egress đúng policy và không fallback trực tiếp; build/display/identity field cam kết khớp. Các trường không ổn định đã biết phải ghi rõ, không hứa toàn fingerprint bất biến hoặc đảm bảo nền tảng không phát hiện.
3. **Sandbox:** non-root, cap-drop ALL, NNP, seccomp đã chốt; bằng chứng sandbox namespace/filter bên trong browser và điều kiện AppArmor trên worker Ubuntu thực tế. Không tắt sandbox hoặc AppArmor toàn cục để lấy pass.
4. **Persistence và R2:** regression V5 phải đạt trước; chạy lifecycle trên đường worker sản phẩm; kiểm conditional-create/conflict/read-back với R2 thật, handoff/restore trên worker dự kiến dùng. GC triển khai sau nhưng phải giữ FK/base invariant; backup M6 vẫn là mốc riêng.
5. **Reproducibility:** cung cấp source manifest theo đúng relative path + digest từng input và aggregate, hoặc source snapshot/commit có thể truy cập để tính lại. Gói delta hiện không cần phình thành mọi binary, nhưng câu “tính lại được từ gói” phải đúng. Record image ID đã chạy cùng worker/runtime configs.

Một lưu ý phải giải quyết khi đưa reconcile qua reboot: `agent/journal.py` lưu pid/pgid rồi `kill_previous_agent_group()` gọi killpg từ record cũ, chưa bind boot/process start identity. Không được kill nhầm process group tái sử dụng PID sau reboot. Bind ownership/dedicated group với boot và process identity; stale/không xác minh được thì giữ unknown. Đây thuộc xác minh ownership của S1b, không thêm gate kiến trúc hoặc phủ nhận các ca DEV đã pass.

`docs/ENGINE_STATUS.md` còn câu “chưa có coordinator thật” và số đo engine cũ ở phần đầu, trong khi bảng mới đã có Coordinator thật ở DEV. Chỉnh nhãn thành “Coordinator DEV đã có; sản phẩm/worker production chưa qualified”, giữ riêng giới hạn MOCK của S1-ENG cũ. Đừng gộp số đo các lần chạy khác nhau.

## 7. Giao việc tiếp cho Claude

1. Giữ nguyên các mục đã đóng trong §2. Sửa **V5-01/02 trước**, tiếp **V5-03/04**, kèm regression nêu ngay dưới từng finding. Không chờ VPS cho bốn sửa này.
2. Cập nhật status chính xác: “flow DEV đã pass, module còn required changes”, không gọi V4-01 hoặc V4-02/03 hoàn tất toàn bộ.
3. Nối guard vào đường M2 sản phẩm, kiểm lại các flow hiện có của từng engine. Không chỉ làm test pass trong spike rồi bỏ guard khi tích hợp.
4. Gói kế tiếp chỉ cần focused diff + raw regression và báo cáo bị ảnh hưởng; giữ ID engine/image/source để nối với evidence cũ. Chưa cần gửi lại toàn bộ bộ tài liệu hoặc đổi UI/stack.

Tác giả báo thiếu `REVIEW_V4.md` gốc. Bản đó vẫn tồn tại và được giao lại cùng review này để đối chiếu; không yêu cầu làm lại mọi điều đã được xác nhận ở V5. Có thể tiếp tục code M2 ngay theo thứ tự trên, không cần một lần xin mở M2 mới.

## Phụ lục — Kiểm cô lập của reviewer

Script dưới dùng thân hàm từ source trong ZIP và stub dependency ngoài. Không dùng credential, Docker, DB hoặc browser thật. Assertions thể hiện lỗi quan sát ở bản này; khi sửa phải đổi thành assertion của hành vi mong muốn. Hai kiểm riêng do Astra thực hiện được ghi kết quả trong bảng §5; script này gồm bốn kiểm của Codex.

Lưu thành `profilehub_v5_repros.py`, rồi chạy:

```bash
python3 profilehub_v5_repros.py /path/to/S1_3_S1_6_evidence_v2
```

### Kết quả Codex

```json
{
  "scope": "isolated_source_checks",
  "results": {
    "absolute_grant_and_expiry_latch": {
      "verified": true,
      "deadline": 108.0,
      "lapsed": true
    },
    "requested_close_during_start": {
      "defect_reproduced": true,
      "events": [
        "start_pending",
        "provider_stop",
        "CLOSED",
        "browser_created"
      ],
      "clean_receipt_while_start_pending": true,
      "closed_flag": true,
      "context_created_after_close": true,
      "scope": "Actual Runner._launch/close with fake provider; no real browser."
    },
    "missing_journal_with_live_container": {
      "defect_reproduced": true,
      "evidence": {
        "kind": "same_boot",
        "worker_boot_id": "boot",
        "start_revoked": true,
        "container_running": false,
        "container": "ph-rt-9665a1d2-d3e4-48e3-9d47-703f740736d9",
        "container_state": "absent",
        "remove_outcome": "removed",
        "never_created": false,
        "never_started": true,
        "journal_entry": false,
        "agent_instance": "07f719025a2a40478c9af89500489ba2",
        "reconciled": false
      },
      "scope": "Actual Agent.stop; backend initially RUNNING, Coordinator stub; no real DB verdict."
    },
    "docker_daemon_error": {
      "fix_verified": true,
      "state": "unknown"
    }
  }
}
```

### Kết quả Astra: commit sai loại

```json
{
  "input_snapshot_format": "storage-state/v1",
  "input_base_full_rev": 0,
  "result": {
    "rev": 1,
    "already_committed": false
  },
  "runtime_marked_final_committed": true,
  "scope": "actual commit function, fake DB rows; not Postgres/E2E"
}
```

### Kết quả Astra: IndexedDB blocked

```json
{"result":{"localStorage":0},"oldDatabaseStillExists":true}

```

### Script Codex

```python
"""Focused V5 audit: actual source bodies, stubbed external dependencies.

python3 profilehub_v5_repros.py /path/to/S1_3_S1_6_evidence_v2
No real browser, Docker, database or network is used. Assertions describe
observed behavior of this revision, not acceptance criteria after a fix.
"""
from __future__ import annotations
import ast
import asyncio
import contextlib
import importlib.util
import json
import os
import secrets
import signal
import sys
import tempfile
import threading
import time
import types
import uuid
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
PKG = ROOT / "code/backend/profilehub"
RESULTS = {}

def load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

def definitions(path, names, env):
    tree = ast.parse(path.read_text(), str(path))
    selected = [n for n in tree.body if getattr(n, "name", None) in names]
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[future]+selected, type_ignores=[])), str(path), "exec"), env)

grant = load_file("audit_grant", PKG / "runtime/grant.py")

def grant_checks():
    clock = types.SimpleNamespace(t=105.0)
    g = grant.GrantState("rt", "boot", lambda: clock.t)
    p = {"runtime_id":"rt", "boot_id":"boot", "sequence":1, "deadline":108.0, "max_valid_s":12}
    g.accept(p)
    assert g.remaining() == 3.0
    clock.t = 108.0
    try:
        g.accept({**p, "sequence":2, "deadline":120.0})
        raise AssertionError("unexpected acceptance")
    except grant.GrantError as exc:
        assert exc.code == "expired"
    RESULTS["absolute_grant_and_expiry_latch"] = {"verified":True, "deadline":g.deadline, "lapsed":g.lapsed}

async def close_during_start():
    entered, release = asyncio.Event(), asyncio.Event()
    events = []
    class Provider:
        build = types.SimpleNamespace(id="fake@1")
        started = False
        def validate_identity(self, identity): pass
        async def start(self, *a):
            events.append("start_pending")
            entered.set()
            await release.wait()
            self.started = True
            events.append("browser_created")
            return types.SimpleNamespace(pages=[])
        async def stop(self):
            events.append("provider_stop")
            return types.SimpleNamespace(clean=True, browser_exited=True, lock_files=[], detail="")
        def lock_files(self, path): return []
    provider = Provider()
    env = dict(asyncio=asyncio, contextlib=contextlib, json=json, os=os, secrets=secrets, signal=signal,
               threading=threading, time=time, uuid=uuid, Path=Path,
               get_provider=lambda e: provider,
               Identity=types.SimpleNamespace(from_canonical=lambda c: types.SimpleNamespace(engine="fake", checksum="identity")),
               GrantState=grant.GrantState, GrantError=grant.GrantError, kernel_boot_id=lambda:"boot",
               CLEAN_MARKER=".ph-clean-close.json", OVERLAY_FORMAT="storage-state/v1",
               browser_processes=lambda p: [], say=lambda tag,payload: events.append(tag))
    definitions(PKG/"runtime/runner.py", {"Runner", "write_atomic"}, env)
    with tempfile.TemporaryDirectory(prefix="ph-v5-runner-") as tmp:
        r = env["Runner"]({"identity":{}, "profile_dir":tmp, "profile_id":"profile", "runtime_id":"rt",
                           "fencing_token":1, "restore_tabs":False,
                           "grant":{"runtime_id":"rt", "boot_id":"boot", "sequence":1,
                                    "deadline":grant.boottime()+30, "max_valid_s":60}})
        r._start_task = asyncio.create_task(r._launch())
        await entered.wait()
        close = await r.close("requested")
        receipt = json.loads((Path(tmp)/env["CLEAN_MARKER"]).read_text())
        pending_when_clean = not r._start_task.done()
        release.set()
        await r._start_task
        assert close["clean"] and receipt["clean"] and pending_when_clean and provider.started
        assert events.index("CLOSED") < events.index("browser_created")
        RESULTS["requested_close_during_start"] = {
            "defect_reproduced":True, "events":events, "clean_receipt_while_start_pending":pending_when_clean,
            "closed_flag":r.closed_flag.is_set(), "context_created_after_close":r.context is not None,
            "scope":"Actual Runner._launch/close with fake provider; no real browser."}

def missing_journal_proof():
    clock = load_file("audit_clock", PKG/"agent/clock.py")
    docker = load_file("audit_docker", PKG/"agent/docker.py")
    journal_mod = load_file("audit_journal", PKG/"agent/journal.py")
    proofs=[]
    core = types.SimpleNamespace(revoke_start=lambda *a:None,
         confirm_stop=lambda c,rid,e:(proofs.append(e),"stub_response")[-1])
    source=ast.parse((PKG/"agent/fencing.py").read_text())
    source.body=[n for n in source.body if not (isinstance(n,ast.ImportFrom) and n.level)]
    module=types.ModuleType("audit_agent_v5");sys.modules[module.__name__]=module
    module.__dict__.update(core=core, CLOCK=clock.CLOCK, ClockMap=clock.ClockMap, now_s=clock.now_s,
                           ContainerState=docker.ContainerState, Journal=journal_mod.Journal)
    exec(compile(source,str(PKG/"agent/fencing.py"),"exec"),module.__dict__)
    class Backend:
        live=True
        def inspect(self,name):return docker.ContainerState.RUNNING if self.live else docker.ContainerState.ABSENT
        def remove(self,name):self.live=False;return "removed"
    with tempfile.TemporaryDirectory(prefix="ph-v5-agent-") as tmp:
        j=journal_mod.Journal(Path(tmp))
        try:
            a=module.Agent(lambda:contextlib.nullcontext(None),"worker","boot",backend=Backend(),journal=j,
                           clock=types.SimpleNamespace(boot_id="boot",to_worker=lambda t:t))
            result=a.stop(uuid.uuid4())
            assert result.evidence["never_started"] is True and result.evidence["journal_entry"] is False
            RESULTS["missing_journal_with_live_container"]={"defect_reproduced":True,"evidence":result.evidence,
                "scope":"Actual Agent.stop; backend initially RUNNING, Coordinator stub; no real DB verdict."}
        finally:j.close()
    ops=docker.DockerOps()
    ops._run=lambda args:types.SimpleNamespace(returncode=1,stdout="",stderr="Cannot connect to the Docker daemon")
    assert ops.inspect("old") is docker.ContainerState.UNKNOWN
    RESULTS["docker_daemon_error"]={"fix_verified":True,"state":ops.inspect("old").value}

grant_checks()
asyncio.run(close_during_start())
missing_journal_proof()
print(json.dumps({"scope":"isolated_source_checks", "results":RESULTS},indent=2,ensure_ascii=False))
```
