# ProfileHub — Review V6

Ngày: 10/10/2026. Reviewer: Codex; Astra review độc lập phần snapshot/overlay và đối chiếu lỗi migration.

**Kết luận: PASS WITH REQUIRED CHANGES — tiếp tục M2.** Đóng V5-01, V5-03 và V5-04 ở mức DEV. V5-02 đã sửa đường agent/coordinator mới nhưng còn **một lỗi Major khi nâng DB cũ**, V6-01 bên dưới. Không yêu cầu một vòng thiết kế lại hoặc mở lại những lỗi đã đóng. Chưa nghiệm thu production/Gate 1; S1b vẫn chấm riêng từng engine/build/worker class.

Phạm vi giữ nguyên: Python/FoxProfile reuse, Camoufox + fingerprint-chromium, worker Linux tập trung, cloud sync và UI v2. BrowserLeaks vẫn để sau khi chạy được. Không đưa thêm nền tảng, automation nội dung hoặc CAPTCHA vào vòng review này.

## 1. Trả lời bảy câu hỏi trong prompt V6

| Câu hỏi | Quyết định | Phạm vi |
|---|---|---|
| 1. Close barrier và receipt | **V5-01: Closed DEV** | Close trong startup không ghi receipt; chờ startup settle trước stop/CLOSED; không settle thì exit không receipt. Receipt kiểm version, boot và identity hiện hành. |
| 2. Bằng chứng `never_started`, agent instance, PGID | **Flow mới đạt DEV; V5-02 còn một phần** | Missing journal/observed RUNNING không còn tạo lời khai chưa chạy ở agent; stale agent proof bị từ chối; ownership nhóm tiến trình được kiểm. Tuy nhiên migration 0005 biến lịch sử chưa biết thành “chưa từng grant”: phải sửa V6-01. |
| 3. Loại snapshot, restore, pack/unpack | **V5-03: Closed DEV** | Guard kiểm ở registration và commit; overlay không thể đóng vai final full. Restore guard nằm trong mã sản phẩm; staged unpack kiểm build/digest/giới hạn. Managed packing flow đã truyền expected receipt và mount volume chỉ-đọc. |
| 4. Blocked IDB, deletion, service worker, network gate | **V5-04: Closed DEV** | Đủ đóng các lỗi áp overlay đã chỉ ra. Đóng V4-02 ở mức DEV; phần snapshot/restore của V4-03 đạt DEV, nhưng closure toàn bộ Ready/recovery của V4-03 vẫn phụ thuộc V6-01. Không gọi toàn bộ network fencing production đã đạt. |
| 5. Wipe LS/IDB, mất Cache API Chromium, extra launch | **Chấp thuận hai quyết định** | Ghi đúng loss contract ở §4. Extra launch áp dụng khi restore có overlay; hai lần launch tuần tự trong cùng runtime/lease. Không chỉ riêng một nguyên nhân “crash”. |
| 6. Sandbox Chromium giả lập | **Ghi FAIL trên môi trường đã đo là đúng; native x86_64 Pending** | Có namespace không thay thế được Seccomp-BPF bị thiếu. Camoufox có bằng chứng sandbox DEV tốt hơn nhưng cũng chưa qualified worker production. Chưa chứng minh giả lập là nguyên nhân. |
| 7. Acceptance S1b | **Danh sách đúng hướng; cần tiêu chí đạt và raw evidence như §6** | Không chỉ ghi “đã thử”. Gắn kết quả với build/image/source/worker, kiểm lỗi và trạng thái fail-closed. |

## 2. Những sửa được công nhận

Đường dẫn source dưới đây tương đối `src/` trong gói v3; đường dẫn report/test output tương đối thư mục gốc ZIP. Đây là closure các đường lỗi cụ thể đã review, không phải bảo đảm mọi trạng thái browser hay mọi website đều được hỗ trợ.

### V5-01 — Closed DEV

`backend/profilehub/runtime/runner.py:562–678` đưa normal close, signal, deadman, crash hook và launch failure về cùng close path. Chỉ runtime đã `running` mới có thể được đóng sạch. Barrier hủy startup, chờ settle rồi mới gọi provider stop; startup quá hạn đi `os._exit(6)`, không phát CLOSED/receipt. Watchdog cứng vẫn là đường kết thúc cưỡng bức, không phát receipt sạch.

Crash hook gắn ngay sau khi nhận context. `coordinator/core.py:339–359` kiểm đầy đủ `receipt_version`, runtime/profile/token, boot, engine/build và current identity; profile thiếu current identity không được bỏ qua kiểm tra.

Bằng chứng tác giả: các test HTTP close/SIGTERM trong startup, shielded start, stubborn start, normal running close, receipt khác boot/version/identity và không có identity. Các test deadman/grant cũ vẫn giữ. Reviewer chạy thêm source checks cô lập cho bốn nhánh close; đều đúng kỳ vọng, chi tiết §7. Không thay các check dùng provider giả thành tuyên bố đã tự chạy browser thật.

### V5-02 — công nhận sửa flow mới; giữ riêng lỗi upgrade

`agent/fencing.py` không còn suy thiếu journal thành chưa tạo/chưa start; observed RUNNING chặn lời khai `never_started`. Coordinator lưu `first_granted_at` trong transaction nhận renew trước khi agent được tạo container; proof từ agent instance cũ bị từ chối. `agent/journal.py` thêm host boot và process start token trước khi kill nhóm của agent cũ.

Bộ regression có missing journal + running/stopped, journal mâu thuẫn RUNNING, Docker UNKNOWN, coordinator chưa từng grant, stale instance, reboot/PID reuse. Reviewer chạy actual `Agent.stop` với Docker stub ban đầu RUNNING và không có journal: kết quả `never_created=false`, `never_started=false`, `observed_running=true`, đúng.

Các sửa này được giữ nguyên. **V6-01 là lỗ hổng chuyển đổi dữ liệu cũ sang ý nghĩa mới của NULL**, không phải yêu cầu viết lại journal/fencing.

### V5-03 — Closed DEV

`coordinator/core.py:364–409` định nghĩa chung initial/overlay/full, gọi lại ở registration và commit. Full/overlay phải cùng engine/build/identity hợp lệ; overlay có committed full/r0 làm base và không mang receipt; chỉ full hợp lệ của close mới đánh `final_committed`. Test bypass registration đã chuyển thành regression dùng Postgres trong bộ tác giả.

`agent/restore.py` chứa guard thực tế: chọn full/overlay theo lineage, kiểm committed ciphertext/AAD/build/identity, receipt bên trong và fresh volume. S1.3E gọi module này. `runtime/snapshot.py` unpack vào staging, tính lại content digest/count/bytes và kiểm giới hạn trước publish; failure không xuất bản một profile dùng dở.

Managed pack trong flow đã nghiệm thu cung cấp expected receipt và volume `:ro`. Cần mô tả đúng phạm vi: utility `pack(expected=None)` vẫn tồn tại; không viết “mọi lời gọi pack đều bắt buộc expected receipt”. Khi nối worker sản phẩm, tiếp tục dùng đường đã bound, không gọi tiện ích trần rồi coi là managed proof.

### V5-04 — Closed DEV

`runtime/runner.py:78–115,701–796` không còn coi `onblocked` là thành công. Delete chờ kết quả thật có timeout; readback sai làm launch fail. Restore trên volume mới xóa LS/IDB trước launch áp overlay, chặn service worker, áp và đọc lại trên chính trang đã bypass worker, đóng sạch, quét origin thừa rồi launch vận hành.

S1.3E cả hai engine có deleted database, deleted origin, connection giữ IDB và service worker thật trên loopback origin. Raw report cho thấy database/origin đã xóa không sống lại; blocked helper trả `rejected:delete phhold: blocked`. Lúc STARTED chỉ có `phs-isolated`, site fixture chưa nhận request; sau đó mới nối mạng proxy và preflight.

Đủ đóng lỗi cũ với fixture/schema đã thử. Không suy thành đã exhaustively kiểm mọi cookie attribute, IDB index/type hoặc mọi background traffic. Giá trị `*Encoded` hiện fail-closed; đó là giới hạn được giữ, không phải hỗ trợ đầy đủ kiểu dữ liệu đó.

Những closure của V5 §2 như immutable operation, conditional PUT, quarantine integrity/atomic publish, maintenance attempt mới, expiry recheck, absolute grant và pusher ngoài lock tiếp tục có hiệu lực. Không đặt lại về Open.

## 3. V6-01 — Major: migration 0005 làm mất phân biệt “không biết” và “chưa từng grant”

**Phạm vi bị ảnh hưởng:** nâng DB có runtime từ V5 hoặc schema trước 0005. Fresh DB chạy toàn bộ protocol V6 từ đầu không gặp đường upgrade này. Chặn tuyên bố upgrade an toàn và closure tổng V5-02; không chặn tiếp tục M2 hay chuẩn bị S1b.

**Source:**

- `backend/profilehub/migrations/0005_review_v5.sql:5` chỉ có `ALTER TABLE runtime ADD COLUMN first_granted_at timestamptz;`, không backfill.
- `coordinator/core.py:622–626` dùng `rt["first_granted_at"] is None` làm bằng chứng `never_granted`, rồi OR với lời khai journal.
- `core.py:299–305` chỉ chuyển `data_state` sang dirty khi activate. Browser/container có thể đã chạy trước activate.
- `backend/tests/conftest.py` tạo schema rỗng rồi áp migration; bộ 189 test chưa chứng minh đường nâng một row tồn tại từ trước 0005.

**Đường lỗi có thể xảy ra:**

1. Trên V5, runtime đã nhận grant và container/browser đã khởi động, nhưng chưa activate; DB vẫn `data_state='unstarted'`.
2. Nâng schema bằng 0005. Runtime cũ có `first_granted_at=NULL` vì trước đó không có cột này, chứ không phải vì chưa grant.
3. Agent hiện hành gửi stop proof hợp lệ sau remove/inspect absent. Ngay cả khi `journal_entry=false`, `never_started=false` và `observed_running=true`, nhánh `never_granted` vẫn là True.
4. Coordinator đặt `data_state='never_started'`; nếu các điều kiện khác đã sạch thì profile thành Ready, thay vì `recovery_required`. Phiên có thể bị bỏ qua mà không có final full hay admin accept loss.

**Kiểm độc lập:** reviewer chạy chính thân hàm `confirm_stop` với SQL response stub và trạng thái legacy NULL. Kết quả thực tế `ready/never_started`. Giữ nguyên proof, đổi legacy timestamp sang conservative non-NULL thì ra `recovery_required/dirty`. Đây là tái hiện logic source; reviewer chưa chạy migration trên Postgres. Astra xác nhận độc lập cùng đường lỗi.

### Sửa tối thiểu

NULL chỉ được mang nghĩa “đã theo dõi từ lúc tạo và chưa từng grant” cho runtime được tạo dưới protocol mới. Với runtime có trước mốc triển khai, chọn conservative unknown/possibly-granted.

Phương án ít thay đổi nhất là backfill các row tồn tại trước migration bằng non-NULL, ví dụ `started_at`, trong migration transaction. Ghi rõ đây là sentinel cho lịch sử chưa biết, **không phải thời điểm grant thật**. Có thể dùng provenance flag nếu muốn phân biệt tường minh, nhưng không bắt buộc đổi schema nhiều hơn để đóng lỗi này.

Nếu 0005 đã áp ở DB nào, thêm migration tiếp theo; đừng chỉ sửa file 0005 vì migration runner sẽ không chạy lại. Quiesce agent/coordinator cũ khi chuyển protocol để old writer không tạo runtime chưa được theo dõi sau cutoff. Không chỉ backfill từ `renew_sequence` của lease đang tồn tại: lease đã xóa không còn đủ lịch sử.

Nếu DB đã vận hành qua cửa sổ lỗi, rà soát runtime legacy được resolve với `basis=never_granted` trong cửa sổ đó; backfill timestamp không tự sửa được verdict đã ghi. Không xóa dữ liệu hoặc tự động chấp nhận mất phiên để dọn lỗi. Với DB DEV chưa có row bị ảnh hưởng, chỉ cần ghi nhận kết quả kiểm này.

### Regression đủ để đóng, không cần thêm một vòng review rộng

| Ca | Cách tạo | Kỳ vọng |
|---|---|---|
| Legacy đã grant, chưa activate | Áp schema tới 0004, tạo profile/runtime và lịch sử start hợp lệ trước nâng; áp migrations mới; stop proof journal thiếu, đã quan sát running | `dirty/recovery_required`, không `never_started`, không auto Ready |
| Legacy không có lịch sử xác minh được | Runtime tồn tại trước cutoff, không có bằng chứng dương tính chưa chạy | Giữ conservative; không dùng NULL mới thêm để giải quyết dữ liệu |
| Runtime mới chưa nhận grant | Tạo sau migration, không renew | Vẫn được `never_started` khi có stop proof hợp lệ; không phá happy path mới |
| Runtime mới đã nhận grant | Renew dưới protocol mới rồi stop không có bằng chứng chưa start | `dirty/recovery_required` như regression hiện có |

Đủ diff migration/protocol liên quan, raw regression Postgres và status update. Không yêu cầu chạy lại hai bộ browser E2E chỉ vì thay migration; nếu sửa thêm runner/provider thì chạy phần bị tác động. Đạt bảng trên thì ghi V6-01 Closed và V5-02 Closed DEV theo tiêu chí này, không cần xin mở M2 lại.

## 4. Quyết định ADR-003 và sửa mô tả

### Chấp thuận xóa rồi áp lại overlay

Đồng ý overlay làm nguồn duy nhất của LS/IDB khi khôi phục. Nếu giữ LS/IDB của full trong những origin checkpoint đã xóa, dữ liệu cũ sẽ sống lại. Thao tác chạy trên volume restore mới, không phá full snapshot đã lưu.

Chấp thuận Chromium `Default/WebStorage` bị xóa kèm Cache API, với hợp đồng khôi phục sau:

| Dữ liệu khi restore có overlay | Hợp đồng được chấp thuận |
|---|---|
| Cookie, localStorage, IndexedDB được hỗ trợ | Áp trạng thái checkpoint đã commit; deletion trong fixture đã được kiểm. Phần thay đổi sau checkpoint có thể mất. |
| Cache API Chromium nằm trong vùng reset | Bị xóa; overlay không khôi phục. Không hứa phục hồi về full base hoặc coi đây chỉ là HTTP cache vô hại. Có thể mất dữ liệu offline của ứng dụng dùng Cache API. |
| Cache API Camoufox | Reset provider hiện bảo tồn phần này của full, nếu nó có trong bản full được pack; không được nâng thời điểm phục hồi lên bằng overlay. |
| Service worker, permission và trạng thái khác | Chỉ theo full base trong phạm vi provider thực sự lưu/giữ. Không gộp thành bảo đảm toàn bộ profile ở thời điểm checkpoint. |
| Full-only restore | Không đi qua bước wipe/apply overlay này; giữ contract full theo exclusions của provider. |

Phân biệt Cache API với disk/HTTP cache trong ADR, vì bảng full hiện ghi chung “bỏ cache” còn đoạn overlay lại ghi “cache lấy từ full”. Không thay đổi thuật toán để cố giữ toàn bộ cache trong vòng này.

### Chấp thuận thêm một launch tuần tự

Apply launch và operational launch dùng cùng runtime/lease, tuần tự; chỉ khởi động lần sau khi lần trước đã đóng sạch. Apply nằm trong mạng cô lập, verify xong mới chuyển pha. Failure không tới READY.

Điều kiện source thực tế là `self.overlay is not None`, nên tài liệu nên viết **“khi restore head có overlay”**. Crash recovery là use case chính, nhưng không bảo đảm mọi lần có overlay đều phát sinh từ crash. Không tăng số account runtime chạy đồng thời.

### Chỉnh tài liệu/evidence, không giữ các blocker cũ mở

1. Sửa ADR-003 phần overlay/RPO, dòng “RPO = checkpoint cuối” ở quy tắc chung và docstring `fingerprint_chromium.reset_web_storage` đang nói cache stay. UI sau này cần phân biệt thời điểm checkpoint và full; không dùng một mốc cho mọi loại dữ liệu.
2. `blocked_idb_deletion_fails_closed` là negative test chạy helper thật trên browser có connection giữ DB. Không gọi đây là một managed startup E2E bị chặn READY; đường truyền exception lên launch failure được review từ source.
3. `full_r4_kept_the_overlay_state` hiện so với snapshot chụp **sau** negative helper probe. Probe `want:{}` đã clear LS trước khi bị blocked IDB, nên dump D có LS rỗng là có giải thích, không phải bằng chứng restore làm mất LS. Đổi mô tả thành “full r4 giữ trạng thái ngay trước close sau negative probe”. Có thể tách probe sang origin riêng ở lần chạy tiếp theo; không cần rerun chỉ để sửa tên report, và không sửa raw output cũ như thể đã chạy một test khác.

## 5. Sandbox và giới hạn của network gate

### Sandbox

| Phép đo DEV | Camoufox arm64 native | fingerprint-chromium amd64 giả lập |
|---|---|---|
| S1.3E process diagnostics | 6/8 có user namespace riêng và extra seccomp filters; 8/8 no-new-privileges và zero capabilities | 8/12 có user namespace riêng; 0/12 extra seccomp filters; 12/12 no-new-privileges; 11/12 zero capabilities |
| S1.6 normal scenario | 5/7 namespace riêng và extra filters | 6/10 namespace riêng, 0 extra filters |
| Chromium self-report | Không áp dụng | `Seccomp-BPF sandbox: No`; `You are NOT adequately sandboxed.` |
| Quyết định | Bằng chứng DEV được công nhận; native production worker Pending | **FAIL sandbox trên môi trường này**; native x86_64 Pending |

Không trộn số 6/8 của S1.3E với 5/7 của S1.6; chúng là hai thời điểm/process set khác nhau. `sandbox_diagnostics_recorded: ok=true` nghĩa là đã thu chẩn đoán, không phải sandbox đạt. Tổng `all_pass=true` của lifecycle cũng không override kết quả sandbox FAIL.

Chromium dùng nhiều lớp sandbox, trong đó seccomp-BPF lọc syscall của tiến trình được sandbox; Docker seccomp là chính sách ở lớp container. Vì vậy một con số `Seccomp: 2` hoặc container khởi động được chưa đủ chứng minh renderer có browser sandbox đúng. Đối chiếu [Chromium Linux Sandbox](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/sandbox/linux/README.md) và [Docker seccomp profiles](https://docs.docker.com/engine/security/seccomp/).

Native S1b phải ghi raw command line và role của process, UID/GID, CapEff, NoNewPrivs, seccomp/filter counts, namespace đối chiếu runner, effective AppArmor profile/log và `chrome://sandbox` của Chromium. Đánh giá theo process role và user namespace; không lấy tỷ lệ “N/N” làm tiêu chí duy nhất. Giải thích process có CapEff khác 0 ở lần đo giả lập; không mặc định mọi capability trong một user namespace tương đương host privilege.

Không dùng `--no-sandbox`, privileged, thêm SYS_ADMIN hoặc tắt AppArmor toàn host để đổi FAIL thành PASS. Nếu Chromium native vẫn thiếu browser seccomp-BPF thì engine/build/worker class đó tiếp tục experimental/unqualified. Camoufox có thể được qualify riêng nếu đạt các gate của nó; không tự đổi engine của profile.

Sửa “nhiều khả năng do giả lập” thành “đã quan sát trong môi trường giả lập; nguyên nhân chưa xác minh”. Chạy native là bước phân biệt giả thuyết, không phải lời hứa lỗi chắc chắn biến mất.

### Network/READY

Flow DEV đã chứng minh apply → STARTED trên mạng cô lập → attach mạng proxy → preflight → READY đối với fixture hiện có. Nó chưa chứng minh chặn toàn bộ egress production.

Có giới hạn source cần giữ trong V4-04/S1b: `Runner.__init__` nhận `preflight_url` tùy chọn; `_phases` chỉ gọi preflight khi URL tồn tại (`runner.py:850`). `_preflight` hiện đánh đạt từ HTTP status `<400`, chưa xác minh một egress identity mong đợi. Vì vậy không mô tả mọi managed launch hiện tại đều bắt buộc xác minh proxy.

Trước qualify sản phẩm, production path phải bắt buộc cấu hình probe HTTPS qua chính browser/proxy và từ chối READY khi thiếu/sai cấu hình hay proxy lỗi. Có thể enforce ở launch-spec boundary hoặc runner, nhưng phải có test thiếu probe và proxy hỏng. Đây là phần hoàn tất gate V4-04 đã mở, không lý do mở lại V5-04 đã đóng.

## 6. Acceptance S1b — đủ khi có kết quả đo và tiêu chí đạt

Danh sách trong REVIEW_V5_STATUS.md bao phủ đúng nhóm việc. Dùng bảng dưới làm acceptance, giữ phạm vi hữu hạn; mục cần VPS/proxy/R2 chờ môi trường, các sửa code/tài liệu cục bộ có thể làm ngay.

| Gate | Evidence tối thiểu | Điều kiện đạt |
|---|---|---|
| Build/source và worker class | Build sạch từ source/lock đã định danh; build log, source manifest/digest, image digest, engine executable/version/hash, OS/kernel/arch và cấu hình security | Hai engine chạy native x86_64 đúng worker class; mapping input → image → report nhất quán. Không yêu cầu image hash y hệt một lần build trước nếu chưa thiết kế reproducible build byte-for-byte. |
| Fencing/clock/restart thật | S1.6 trên Linux; CLOCK_BOOTTIME/boot ID; coordinator/DB restart, agent SIGSTOP/SIGKILL, reboot và suspend/resume thật nơi hạ tầng hỗ trợ | Không hai runtime được vận hành cùng profile; deadline quá hạn không hồi sinh; Docker UNKNOWN không thành death proof; stop proof không tự Ready khi dữ liệu chưa resolve. Thu timeline và packet/site logs, ghi rõ sai số đo và watchdog grace. Shim không được đổi tên thành suspend thật. |
| Session/handoff từng engine | S1.3E trên native, full-only và full+overlay sang worker/volume mới; deletion, receipt sai, object sai, identity/build sai; source guards đã tích hợp vào worker sản phẩm | Flow đúng trạng thái Ready/recovery; dữ liệu được hỗ trợ đúng checkpoint/full contract; lỗi restore không start/READY. Giữ negative tests hiện có và label phạm vi đúng. |
| Proxy và egress | Hai proxy thật trong cấu hình kín; probe HTTPS cùng browser; quan sát egress; thử proxy sai auth/mất kết nối, thiếu probe; đo apply trước gate và đường egress ngoài proxy | Proxy/probe lỗi không READY, không tự fallback direct; chỉ traffic được phép theo policy. Không lấy HTTP 200 trên TEST-SITE làm chứng minh egress production. |
| Sandbox/AppArmor | Chẩn đoán per-process của §5, browser sandbox page, actual launch flags, AppArmor effective trên worker mục tiêu | Đạt riêng từng engine/build/worker; Chromium có browser seccomp-BPF hiệu lực, không còn cảnh báo inadequate; không giảm isolation để pass. |
| Object store production | Nếu dùng R2: chạy conditional PUT, duplicate retry, read-back digest, auth/network errors và resume pending operation trên R2 | Lỗi HEAD không coi là NotFound; không overwrite object bất biến; không commit/Ready trước verify; retry giữ operation/artifact đã bound. SeaweedFS pass được giữ là DEV evidence. |
| Migration V6-01 | Raw Postgres upgrade regression trong §3 và migration mới nếu 0005 đã áp | Legacy unknown không thành never-granted; runtime mới chưa grant vẫn xử lý được đúng. Có thể hoàn tất trước VPS. |

Gói acceptance ghi rõ command, timestamp, môi trường, image/source IDs, expected/actual, raw output và những mục chưa chạy. Không gộp mock/spike và production thành một con số pass.

GC thực, backup/restore M6, UI RPO và remote UX nằm ở milestone đã giao; không thêm thành điều kiện xin phép tiếp tục M2. Khi worker sản phẩm thay spike adapter, giữ cùng restore guard, expected receipt, close barrier và network/READY contract; spike pass không tự chứng minh một adapter khác dùng đúng chúng.

## 7. Provenance và phạm vi kiểm chứng

**Input:** `S1_3_S1_6_evidence_v3.zip` và `REVIEW_PROMPT_V6.md`.

- SHA-256 của ZIP: `587c6ebe59d67121fbaea052d62a82b90716b4fc8220d7cf6777e08b1f5edbfe`.
- Reviewer xác minh **198/198** mục trong SHA256SUMS; bốn report hash sidecar khớp.
- Tính lại source digest bằng `src/runtime/source_digest.py`: `05f51b0aef1760a32e0f4ad264c49d69e752102d27203d04fbf164866fa6a841`.
- Đối chiếu riêng **85/85** entry trong source manifest với input source; aggregate khớp image-map và bốn raw report.
- Đây là xác minh tính nhất quán của gói và input digest. Reviewer chưa rebuild/pull/inspect image độc lập, nên không gọi đây là chứng thực độc lập toàn bộ image binary.

| Image | ID ghi trong evidence |
|---|---|
| `ph-runtime-camoufox:dev-arm64` | `sha256:f5389ece98a01ef417c91ef55558b2ff660f847ef121ca82071d93a3ff2ca929` |
| `ph-runtime-fpchromium:dev-amd64` | `sha256:c3b69a742babd2d317ab96edff5a0c5288d2f1d81943a0f647e1cbbcd1b52360` |

### Raw tests do tác giả cung cấp, reviewer đã đối chiếu

| Bộ evidence | Kết quả trong gói | Phạm vi |
|---|---|---|
| pytest/JUnit | 189 passed, 0 failures/errors/skips; 1 warning; 58.46 s | Có 128 test thuộc agent/coordinator/runtime_grant/snapshot/store; 61 thuộc API M1/engines/vault. Không gọi cả 189 là browser lifecycle tests. |
| S1.6 Camoufox | 16/16; 388.8 s | arm64 native DEV |
| S1.6 fingerprint-chromium | 16/16; 413.5 s | amd64 giả lập DEV |
| S1.3E Camoufox | 26/26 bước; 130.5 s | Lifecycle TEST-SITE, sandbox chẩn đoán riêng |
| S1.3E fingerprint-chromium | 26/26 bước; 220.1 s | Lifecycle TEST-SITE; sandbox vẫn FAIL |

Reviewer không tự chạy lại pytest, Postgres, Docker hay hai browser engine trong vòng này. Những kết quả trên là evidence của tác giả, có kiểm source/raw output, không phải phép đo mới do reviewer thực hiện.

### Source checks do reviewer tự chạy

Trong gói review kèm theo: `profilehub_v6_checks.py`, `profilehub_v6_check_results.json`. Lệnh:

```bash
python3 profilehub_v6_checks.py /path/to/extracted/S1_3_S1_6_evidence_v3
```

Script dùng thân hàm/class thực lấy từ source, với provider/Docker/SQL stub; không cài dependency, không dùng network hay môi trường production.

| Check | Kết quả |
|---|---|
| Start bị cancel được | startup settle → provider stop → CLOSED; không receipt |
| Start tiếp tục ngắn sau cancel rồi settle | Browser được tạo trước provider stop/CLOSED; không receipt startup |
| Start không settle | Exit 6, không CLOSED/receipt tại thời điểm exit bị intercept |
| Close runtime running | Receipt sạch có version/boot/identity |
| Agent thiếu journal, container từng RUNNING | Không khai never-created/never-started |
| Legacy migration NULL + actual confirm_stop | Tái hiện false Ready; non-NULL conservative cho dirty/recovery_required |

Ở check không settle, `os._exit` được intercept để không kết thúc tiến trình kiểm; script giải phóng fake task sau đó để cleanup. Event `browser_created` sau `exit:6` trong log thuộc cleanup của test, không phải khẳng định process thật sống sau `os._exit`.

## 8. Giao việc tiếp cho Claude Code

1. **Sửa V6-01** bằng migration/provenance conservative và regression nâng DB thật như §3. Giữ các fix V5 đã đạt.
2. **Cập nhật ADR/status/docstring và tên phạm vi evidence** theo §4–5; ghi ba nhóm Closed DEV, V5-02 chờ đúng regression migration. Đừng đổi raw evidence đã chạy.
3. **Hoàn tất guard cấu hình preflight sản phẩm** và chuẩn bị acceptance S1b theo §6; chưa có VPS/proxy/R2 thì ghi Pending cho phép đo tương ứng, tiếp tục phần code đã được giao.
4. Sau sửa chỉ gửi diff liên quan, raw regression mới và status ngắn. M2 đã được phép tiếp tục; không xin reviewer mở M2 lần nữa. Chưa gắn nhãn production-ready cho engine/worker chưa đạt qualification.

Không sửa source sản phẩm trong vòng review này; các thay đổi ở trên là yêu cầu và tiêu chí nghiệm thu cho Claude Code.
