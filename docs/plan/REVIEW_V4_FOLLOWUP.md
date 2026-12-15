# ProfileHub — Review bổ sung V4, S1.3 và S1.6

Ngày: 2026-10-10. Reviewer: Codex, có review độc lập của Astra cho Coordinator, snapshot pipeline và S1.3.

**Kết luận: PASS WITH REQUIRED CHANGES để tiếp tục triển khai M2. Chưa đạt nghiệm thu S1.3/S1.6, M2 Gate 1 hoặc production.** Giữ Python/FoxProfile reuse, cả Camoufox và fingerprint-chromium, UI mới và kiến trúc worker tập trung. Không cần làm lại kiến trúc, không cần xin mở M2 thêm một lần nữa; cập nhật các hợp đồng còn thiếu và sửa code là phần việc M2 tiếp theo.

Gói bổ sung có tiến bộ thực: Coordinator dùng PostgreSQL, upload/read-back trên SeaweedFS S3 và heartbeat từ container của cả hai engine. Tuy nhiên, có ba nhóm lỗi ưu tiên: **death proof khi launch chưa kết thúc; Ready dù phiên cuối chưa được giải quyết; dữ liệu quarantine hỏng vẫn đi tiếp tới commit**. Các lỗi này nằm trong invariant A-01/A-02 đã chốt, không phải mở thêm yêu cầu kiến trúc.

## 1. Phạm vi và nguồn kiểm chứng

| Gói nhận được | SHA-256 | Nhận xét |
|---|---|---|
| `ProfileHub_v4_review(1).zip` | `f4c74a0fae37fecd7aa50343d2c42e9a9fb95501c4409c83ca7579bddd41f523` | Có báo cáo S1.3/S1.6 và 16 ảnh UI v2; các ADR chưa cập nhật theo review trước. |
| `S1_ENG_evidence(1).zip` | `190c3d03396d98d636bf5da1a2961073e9eee8dc035028c7339e62d65630d22a` | Byte-identical với S1_ENG đã review trước; không phải evidence engine mới. |
| `S1_3_S1_6_evidence.zip` | `4185c056f4759a3fd6d4b1497b9edd318435c1c3c639ad2028f13a19386bca26` | Code Coordinator/agent/runner, SQL, tests, báo cáo và log mới. |

Đã kiểm `SHA256SUMS`: lần lượt 52/52, 56/56 và 41/41 file khớp; hai checksum riêng của report S1.6 cũng khớp. Checksum chứng minh gói nhất quán với manifest, không tự chứng minh chương trình đúng hoặc ảnh container được build từ đúng source.

ADR-001/002/003/004 và `CLOUD_SYNC_DESIGN.md` **giống từng byte với bản V4 trước**. Do đó, coi đây là gói evidence bổ sung, chưa phải bản đã áp đầy đủ `REVIEW_V4.md`. Bản review trước tiếp tục có hiệu lực đối với những phần không thay đổi.

Trong báo cáo này, đường dẫn `code/...`, `scripts/...`, `s1_3/...`, `s1_6/...` là đường dẫn bên trong `S1_3_S1_6_evidence.zip`. Số dòng tham chiếu bản source trong gói này.

**Đã thực hiện trực tiếp:** đối chiếu source/ADR/checksum; kiểm nội dung test, JSON, pytest/JUnit và log được cung cấp; xem 10 ảnh UI v2; chạy 5 phép kiểm cô lập trên thân hàm của source gửi kèm. **Không chạy lại PostgreSQL, SeaweedFS, Docker/browser hay VPS của tác giả.** Kết quả 14/14 và 11/11 bên dưới là kết quả trong evidence tác giả; không trình bày thành E2E do reviewer chạy lại.

## 2. Quyết định theo năm mục của prompt V4

| Mục | Kết luận | Thay đổi so với review trước |
|---|---|---|
| 1. ADR-003, full/overlay | **PASS WITH REQUIRED CHANGES** | Giữ hướng thiết kế. V4-02/03 chưa đóng; source Coordinator mới bộc lộ thêm đường Ready giả và thiếu kiểm integrity trước commit, mô tả ở dưới. |
| 2. Seccomp/sandbox | **PASS WITH REQUIRED CHANGES** | Giữ chấp thuận DEV có điều kiện. Không có evidence sandbox mới đủ đóng V4-05; launcher S1.6 vẫn chưa có `--cap-drop=ALL`. |
| 3. Provider và engine policy | **PASS WITH REQUIRED CHANGES** | Không đổi hướng fixed engine/no fallback. Chưa có provider/ADR004 mới chứng minh enforcement build/worker/display và operational-ready. |
| 4. S1-ENG và evidence bổ sung | **PASS WITH REQUIRED CHANGES** | S1-ENG không đổi. S1.3/S1.6 bổ sung bằng chứng có giá trị nhưng chưa đủ nghiệm thu invariant và lifecycle hoàn chỉnh. |
| 5. REUSE_MAP | **PASS WITH REQUIRED CHANGES** | Không mở lại quyết định reuse. Gói Coordinator mới không thay thế phần vendor/provider diff và khả năng tái build còn thiếu ở V4-06. |

| ID giữ nguyên | Trạng thái vòng này | Điều kiện còn lại |
|---|---|---|
| **V4-01** lifecycle/grant/fencing | **Đóng một phần** | Guard runner từ chối renew sau expiry đã sửa và được kiểm cô lập. Start/stop serialization, bằng chứng dừng, watchdog lúc start và deadline propagation chưa hoàn tất. |
| **V4-02** clean-close receipt | **Chưa đóng** | Chưa có pack/receipt mới gắn đúng profile/runtime/generation/build/identity/operation; marker nguyên tử và process-state fail-closed vẫn cần làm. |
| **V4-03** persistence/recovery | **Đóng một phần hẹp** | Có prototype revision/CAS/idempotency và retry quarantine. Chưa có full/overlay lineage/apply/recovery thực, đồng thời cần sửa các lỗi data resolution/integrity bên dưới. |
| **V4-04** compatibility/readiness | **Chưa đóng** | Provider/contract không đổi; browser mở được chưa chứng minh sẵn sàng vận hành đúng identity/proxy/build. |
| **V4-05** sandbox qualification | **Chưa đóng** | Evidence engine cũ; S1.6 không chứng minh thêm sandbox effective, cap-drop hay AppArmor trên worker production. |
| **V4-06** evidence/reproducibility | **Đóng một phần** | Có thêm source, SQL và test Coordinator/agent. Còn thiếu full source/diff cần thiết, liên kết source với image và test cho những invariant đang mở. |

## 3. Sửa bắt buộc, ưu tiên theo rủi ro

### V4-01 — Blocker nghiệm thu: start đang chạy vẫn có thể nhận death proof

**Source:** `code/agent/fencing.py:97–134,199–219`; `scripts/fencing.py:139–194`.

`Agent.start()` thả `h.lock` rồi gọi `launch()` tại dòng 126; chỉ gán `h.container` sau khi callback trả về tại dòng 128. Trong khoảng này, `stop()` đặt `revoked=True`, thấy `h.container=None` và gửi `container_running=False` tới Coordinator. Callback đang chạy vẫn có thể tạo browser sau proof; việc kill ở dòng 130 xảy ra sau đó.

Harness không loại bỏ đường lỗi: callback còn đợi READY và điều hướng tới trang heartbeat trước khi trả tên container (`scripts/fencing.py:189–194`). Guard trước launch không kiểm `h.revoked` và không tạo hàng rào nguyên tử với stop. Test “late start” hiện tại chỉ thử stop hoàn tất rồi mới gọi start, chưa thử stop chen vào launch đang diễn ra.

**Tái hiện cô lập trên `Agent` hiện tại:**

1. Callback launch đang chờ, chưa trả container handle.
2. Stop thu hồi start và gửi proof `container_running=false, container=null`.
3. Cho callback tiếp tục: nó tạo container rồi mới bị kill.

Chuỗi sự kiện thực thu được: `launch_in_flight → coordinator_revoke → proof_submitted → container_created → container_killed`. Coordinator được stub trong phép kiểm này; kết quả chứng minh proof của agent phát quá sớm, không tuyên bố đã đo được hai container chạy đồng thời trên Docker thật.

**Sửa tối thiểu:** quản lý create/start/stop bằng một lifecycle theo runtime, ghi nhận create intent/container identity trước thao tác có thể tạo process; stop phải hủy hoặc chờ settle tất cả launch đang chạy và kiểm tra process/container trước khi chứng nhận không còn runtime. Sau khi revoke, không thao tác launch hoặc callback trễ nào được tạo browser nữa. Renew/watchdog cần chạy được trong lúc startup; không sửa bằng cách giữ một lock chặn toàn bộ watchdog qua lời gọi launch dài.

### V4-01/V4-02 — Blocker nghiệm thu: thiếu handle và Docker lỗi đang bị hiểu là đã dừng

**Source:** `code/agent/fencing.py:201–206,222–232`.

- Agent mới mất registry RAM: `h is None` lập tức được diễn giải thành “never started on this agent”, không reconcile container trên worker. Agent restart cùng boot không chứng minh runtime cũ đã chết.
- `docker_is_running()` trả `False` với **mọi** mã lỗi của `docker inspect`; daemon không truy cập được hoặc permission denied cũng thành “không có container”. `docker_kill()` lại bỏ qua kết quả lệnh.

Hai hành vi đã tái hiện riêng: agent rỗng gửi proof false mà gọi inspect **0 lần**; lỗi giả lập “Cannot connect to the Docker daemon” cũng trả `False`. Đây là kiểm với dependency giả lập, không phải một lần kill/restart agent OS thật.

**Sửa:** biểu diễn `running / stopped / unknown`; lỗi inspect/kill phải giữ unknown và từ chối death proof. Registry phải được khôi phục bằng dữ liệu bền vững và reconcile container theo runtime/generation/worker boot. “Không tìm thấy container” chỉ đủ sau khi đã loại trừ launch còn pending và xác định được ownership. Không suy never-started từ việc dictionary rỗng.

### V4-03 — Blocker nghiệm thu: browser chết chưa có nghĩa phiên cuối đã được lưu

**Source:** `code/coordinator/core.py:91–110,402–435`; `code/test_coordinator.py:358–373`.

`recompute_state()` chỉ cần không lease, không runtime chưa có stop proof, không operation pending và có một head cũ là đặt Ready. `confirm_stop()` ghi proof, xóa lease rồi gọi hàm này. Vì vậy:

- Runtime đã chạy, có thay đổi rồi crash/fence trước checkpoint đầu → death proof → Ready với r0/full cũ.
- Checkpoint đã commit, phát sinh thêm thay đổi rồi crash lúc không pending operation → cũng Ready với head cũ.

Test `test_stop_proof_rules` dòng 373 đang **kỳ vọng Ready** sau power-off của runtime active chưa có final close commit. Đây là expectation cần sửa. Test reboot có pending checkpoint không phủ được hai trường hợp trên. Các `state_after_proof="ready"` trong S1.6 hiện nay không chứng minh phiên được lưu an toàn.

**Sửa:** lưu trạng thái giải quyết dữ liệu cho từng runtime, tách biệt với trạng thái process. Ready cần một nhánh hợp lệ: verified never-started; final clean full của đúng runtime đã commit; recovery đã giải quyết; hoặc admin chấp nhận dùng head cũ/mất thay đổi với audit. Runtime từng chạy mà dừng không sạch phải giữ `recovery_required`, kể cả không có pending operation.

`accept_head()` tại `core.py:456–469` cũng không được xóa `binding_conflict` qua việc ghi thẳng Ready. Chấp nhận mất thay đổi phiên không tự giải quyết xung đột account/proxy; guard phải nằm trong nghiệp vụ, không chỉ trên UI.

### V4-03 — Blocker integrity: quarantine hỏng vẫn được upload và chuyển tiếp tới commit

**Source:** `code/coordinator/pipeline.py:76–95`; `code/coordinator/store.py:45–64,123–133`.

`finish()` upload `quarantine.read(manifest)` nhưng bỏ digest trả về từ `put_verified()`. Sau đó đăng ký `ciphertext_sha256` và size cũ trong manifest. `put_verified()` chỉ so object read-back với chính bytes đầu vào hiện tại. Nếu file ciphertext hỏng sau khi seal/quarantine nhưng trước retry, upload và read-back vẫn khớp bytes hỏng, rồi Coordinator nhận metadata của bytes gốc.

**Tái hiện cô lập:** ghi quarantine đúng, thay bytes `.enc` bằng nội dung khác, chạy thân hàm `finish`, `ObjectStore.put_verified` và `Quarantine` của gói. S3/Coordinator được stub. Hàm vẫn gọi commit, đăng ký hash cũ và xóa quarantine dù hash object upload khác. Không tuyên bố có real DB commit trong phép kiểm này; source trace và phép kiểm xác nhận thiếu guard integrity ngay trước commit.

**Sửa:** so size và SHA-256 ciphertext local với manifest bất biến trước upload; so verified digest trả về với expected digest trước register uploaded/commit. Khi mismatch, giữ dữ liệu lỗi để chẩn đoán, không tạo revision hay Ready. Test phải phủ corrupt/truncate quarantine trước retry, kể cả sau restart; test read-back hỏng hiện tại chỉ phủ lỗi ở đoạn upload/download.

### V4-03 — Major: retry phải giữ một artifact bất biến cho một operation

**Source:** `pipeline.py:51–67`; `core.py:282–304`; `store.py:45–64,116–130`; schema `code/0003_lifecycle.sql`.

Ba phần liên quan cần sửa cùng pipeline:

1. `export_and_commit()` seal UUID mới mỗi lần gọi, còn `register_snapshot()` cho snapshot ID khác cùng operation rồi thay `operation.snapshot_id`. Chưa có ràng buộc một snapshot bất biến cho original data operation. Resolve trước, bind artifact trong transaction và reuse bytes/metadata của nó khi retry; reject nội dung khác hoặc mutation của operation đã finished. Retry matching phải trả kết quả cũ. Kiểm cả metadata profile/build/identity/format/envelope, không chỉ cùng snapshot ID và hash.
2. HEAD rồi PUT không phải tạo object nguyên tử một lần; mọi lỗi HEAD hiện bị coi là chưa có object. Chỉ NotFound mới là absent; dùng conditional create hoặc cơ chế immutable tương đương đã kiểm với backend S3 chọn dùng. Khi object đã tồn tại, verify bytes đúng; không ghi đè sau lỗi HEAD tạm thời.
3. Quarantine ghi trực tiếp ciphertext và manifest; fsync file chưa bảo đảm một cặp hoàn chỉnh được publish qua crash. Dùng staging/temp, flush và publish nguyên tử phù hợp; manifest chỉ công bố khi ciphertext đã bền vững. Scan phải cô lập manifest hỏng thay vì làm hỏng toàn bộ danh sách pending. Giữ bản pending tới khi resolve được commit.

Test cần phủ retry **toàn entrypoint**, hai exporter cạnh tranh cùng operation và crash khi ghi quarantine. Việc gọi `core.commit()` lần hai thành công không đủ chứng minh các lớp phía trước idempotent.

### V4-03 — Major: maintenance hết hạn cần đường tiếp tục có fencing

**Source:** `core.py:124–155,335–339,438–469`.

`begin_maintenance()` chỉ xử lý lease runtime expired có proof; lease maintenance expired vẫn bị `lease_held`. Commit từ chối expired lease; `accept_head()` cũng từ chối khi còn lease. Trong module giao chưa có đường renew/resolve/reacquire maintenance để tiếp tục initial/import/recovery bị gián đoạn lâu.

**Sửa:** resolve original operation trước; nếu chưa commit thì tạo maintenance attempt/token mới theo transaction và điều kiện đã chốt, giữ original snapshot/base/AAD. Fence token cũ; không revive lease expired, không tự Ready. Recovery attempt mới phải tham chiếu đúng original data operation. Đây là hoàn thiện đường retry đã có, không cần thêm hệ thống điều phối mới.

### V4-01 — Phần thời gian/lifecycle còn mở

**Đã đóng nhánh hẹp:** `code/runner.py:282–286` từ chối grant mới sau deadline cũ. Với clock=100, deadline=90, sequence mới=2 và TTL=30, kiểm cô lập nhận HTTP 409 `expired`, deadline vẫn 90 và schedule close với `may_be_clean=False`. Giữ bản sửa này.

**Chưa đóng toàn bộ:**

- `Runner.__init__:198–201` vẫn cho không grant và tắt deadman. Managed launch cần grant bắt buộc, input hữu hạn/hợp lệ và binding đúng runtime; chế độ spike không grant phải tách rõ.
- `run():397–444` đợi provider start, restore tabs và phát READY rồi mới tạo deadman task. Cần watchdog/cancellation có hiệu lực trong startup; race start/close trong runner vẫn theo V4-01 trước.
- `h_grant():290` đặt `boottime() + valid_for_s` lúc nhận. Nếu payload chờ trước khi tới runner, thời gian chờ bị cộng thêm vào grant. Đặc biệt initial grant không có old deadline để guard mới cứu. Phải giữ giới hạn thời gian đã chốt end-to-end, với binding clock/boot phù hợp worker; không coi relative TTL truyền qua hàng đợi là absolute deadline. `push_grant()` gọi I/O đồng bộ trong lock của renew loop cũng cần không chặn watchdog quá deadline.
- `core.expire_leases():440–447` lấy candidates trước lock nhưng sau lock chỉ kiểm state, không kiểm lại `expires_at`. Renewal có thể đã cập nhật expiry giữa hai bước; recheck expiry dưới lock để tránh expire nhầm. Đây là rủi ro false fence/liveness, không khẳng định tự nó gây split brain.

Những phần clean receipt, r0 có kiểu riêng, full-base/overlay lineage, apply deletion, staged restore, kiểm build/digest/identity, giữ base khi GC và runtime lease cho recovery phải tiếp tục theo V4-02/03/04 của `REVIEW_V4.md`. Source mới chưa thay thế các yêu cầu đó.

## 4. Evidence mới chứng minh được tới đâu?

| Evidence | Công nhận trong phạm vi này | Chưa chứng minh |
|---|---|---|
| S1.3: pytest/JUnit **14 passed, 3.40s** | Theo code/log: DB transaction, revision/CAS, resolve original operation, upload/read-back trên PostgreSQL + SeaweedFS DEV. Đây là tiến bộ so với coordinator/store MOCK trong S1-ENG cũ. | Full/overlay browser recovery, r0 đúng định dạng, integrity quarantine và data-resolution của runtime. Payload test là `b"profile-archive"` hoặc `b""`, không phải snapshot browser thật. |
| S1.6 Camoufox **11/11** | Heartbeat và lifecycle của container thật theo evidence; refused second acquire trong các fault được thử; late grant guard và renew trong slow start có tiến bộ. | Race stop chen vào launch, crash/restart agent thực, toàn chuỗi lưu/khôi phục, production x86_64. |
| S1.6 fingerprint-chromium **11/11** | Cùng phạm vi, chạy image amd64 qua giả lập theo báo cáo. | Không chuyển thành native amd64 qualification hoặc sandbox qualification. |
| UI v2 | Review thị giác trên 10 ảnh đại diện: profile sáng/tối, quick panel, create, bulk result, proxy paste, command palette và view nhân viên. | API authorization, clipboard thật, hiệu năng vài nghìn profile, keyboard/focus thực tế hoặc lifecycle runtime. |

Các nhãn test/báo cáo cần chỉnh cho chính xác, không cần xóa kết quả đã thu được:

- `agent_frozen_sigstop` dùng `Net.frozen=True`; đây là fault shim, chưa phải SIGSTOP một process thật. Host suspend là agent flag cộng `docker pause`, chưa phải suspend/reboot VM thật.
- Lost ACK + “agent restart” trong S1.3 là resolve/reentry cùng pytest process; đoạn kiểm retry gọi `core.commit()` rồi xóa quarantine, không chạy lại toàn `finish()` sau OS process restart.
- “One pipeline” hiện thử tuần tự. Giữ kết quả, thêm cạnh tranh transaction ở những đường có rủi ro thực thay vì gọi đó là test concurrency đã hoàn tất.
- Các ca pause/resume ghi **một ping sau resume** trên cả hai engine; giới hạn test cho phép tới 1.5s. Điều này hỗ trợ “deadman đóng trong cửa sổ đo” và “không cấp runtime thứ hai khi chưa có proof” trong ca đó; không hỗ trợ tuyên bố “zero egress sau deadline”. `runner_deadline_wall` cũng là ước tính trong harness sau HTTP call, không phải telemetry deadline tuyệt đối từ runner. Muốn tuyên bố chặt hơn phải đo đúng clock và áp cơ chế tương ứng.
- S1.6 chưa nối final full/commit pipeline: cả ca close bình thường cũng không chứng minh final session đã commit. Sau khi sửa data-resolution, nhiều expectation `Ready` phải thành `recovery_required` cho tới khi dữ liệu được giải quyết; đó là kết quả đúng.

Phân biệt ba lớp kiểm: protocol Coordinator/storage; browser runtime/fencing; browser → export → cloud commit → restore/recovery. Hai lớp đầu có evidence mới; lớp thứ ba vẫn phải được nối và test. S1-ENG restore cũ cộng S1.3 bytes giả cộng S1.6 heartbeat không tự tạo thành lifecycle E2E.

## 5. UI/UX v2

**Giữ hướng UI này, không cần thiết kế lại vòng nữa.** Bảng profile, bộ lọc, quick panel và kết quả hàng loạt theo từng dòng phù hợp công cụ nội bộ nhiều profile. Chọn proxy chưa gán, báo lỗi/trùng khi dán nhiều proxy, che mật khẩu và tách “cấu hình đã lưu” khỏi “số đo thực tế” là các quyết định nên giữ. Banner fixture/experimental giúp đọc đúng phạm vi demo.

Chỉnh nhỏ khi nối M2:

- Phân biệt “Đang dùng”, “Đang đóng và lưu”, “Đã dừng, cần khôi phục”, “Sẵn sàng” bằng state thật từ server sau khi sửa V4-03. Không làm UI xanh Ready chỉ vì browser đã đóng.
- Nếu cho tạo profile chưa gán proxy, thể hiện trạng thái chưa đủ cấu hình và không cho managed launch chạy trực tiếp ra mạng trái chính sách một profile/một proxy. Không cần cấm tạo nháp.
- Rút gọn các câu build/worker/M2/S1.2 trên luồng thường khi giao nhân viên; giữ thông tin kỹ thuật trong chẩn đoán. Trạng thái engine thử nghiệm vẫn cần hiển thị.
- Phần “Proxy & vị trí” đã nói rõ cấu hình khác kết quả đo; áp cách diễn đạt đó nhất quán. Các câu “không lộ font” ở quick panel chỉ nên khẳng định trong phạm vi đã đo/qualified, tránh thành bảo đảm chung cho mọi worker.

Ảnh view nhân viên không chứng minh RBAC server. Không yêu cầu thêm vòng polish UI để mở M2; những kiểm API/RBAC và clipboard còn pending vẫn theo bản trước.

## 6. Bàn giao cho Claude Code

Thực hiện theo thứ tự sau, không chờ production VPS để sửa lỗi local:

1. **Cập nhật source of truth:** đưa required changes V4 và bản bổ sung này vào ADR/spec/task; ghi “M2 coding được tiếp tục, nghiệm thu có điều kiện”. Bỏ câu toàn bộ pipeline phải chờ reviewer mở M2.
2. **Sửa ba nhóm blocker trước:** proof chỉ sau launch quiescence/reconcile; Ready dựa data-resolution; verify quarantine với immutable manifest trước upload/commit. Kèm negative tests có ý nghĩa ngay trong commit sửa.
3. **Hoàn thiện đường retry và thời gian:** artifact bất biến theo operation, object create không overwrite, quarantine atomic, maintenance reacquire, expiry recheck; hoàn thiện các phần V4-01 còn mở. Giữ guard expired grant đã sửa.
4. **Nối persistence thật:** receipt → full/overlay → upload/commit → restore/recovery, với r0/lineage/compatibility theo V4-02/03/04. Chấm mỗi engine riêng. Sửa assertion/report cũ để không thưởng cho Ready giả.
5. **Giữ sandbox gate riêng:** cap-drop và sandbox diagnostics theo V4-05; chỉ qualify worker production khi có môi trường thật. Giao diện tiếp tục dùng bộ UI v2 hiện tại.

Các regression tối thiểu cho thay đổi mới:

| Nhóm | Ca phải có |
|---|---|
| Launch/proof | Stop chen vào launch trước và sau container-create; không có proof trước khi launch settle, không phát sinh browser sau proof. Agent restart cùng boot với container còn sống; Docker unavailable → unknown, không proof. |
| Data-resolution | Active/no pending rồi crash; checkpoint đã commit rồi phát sinh thay đổi/crash; clean final full committed; verified never-started; admin accept-loss không xóa binding conflict. |
| Integrity/retry | Corrupt/truncate quarantine trước finish; hai exporter cùng op; retry toàn export/finish sau ACK loss dùng artifact cũ và một revision; lỗi HEAD không được PUT; partial manifest không làm mất các pending khác. |
| Maintenance/time | Initial/recovery maintenance hết hạn và restart; stale token không commit; expiry tick cạnh tranh renew; delayed initial grant; watchdog trong slow start khi agent mất khả năng kill. |
| Lifecycle E2E | Với từng engine: full thật, overlay cập nhật/xóa dữ liệu, stop/crash, upload/commit, handoff/restore và kiểm lại trạng thái phiên. Gắn báo cáo với source/image cụ thể. |

**Không yêu cầu:** đổi Python sang Node, thay engine, viết lại phần FoxProfile đã reuse, ép Muse/Grokbot, thêm dịch vụ CAPTCHA hoặc mở lại BrowserLeaks lúc này. Proxy thật/VPS x86_64/R2/domain là đầu vào của các phép kiểm hạ tầng sau; thiếu chúng không ngăn các sửa và test local ở trên.

Gói review kế tiếp chỉ cần diff liên quan + tests/raw output + trạng thái V4-01…06 và mapping source/image đã chạy. Không cần gửi lại toàn bộ S1_ENG cũ và không cần review lại những lựa chọn kiến trúc đã chốt.

## 7. Phụ lục kiểm cô lập của reviewer

Năm phép kiểm dùng source trong gói, dependency bên ngoài được stub. Bốn phép tái hiện đường lỗi, một phép xác nhận guard expired grant đã sửa. Script không cần dịch vụ, browser hay credential. **Assertions mô tả hành vi của bản có lỗi**, nên sau khi sửa phải chuyển thành regression assertions cho hành vi mong muốn, không dùng nguyên kết quả này làm tiêu chí pass production.

Lưu đoạn Python ở phụ lục dưới thành `profilehub_followup_repros.py`, giải nén `S1_3_S1_6_evidence.zip` và chạy:

```bash
python3 profilehub_followup_repros.py /path/to/S1_3_S1_6_evidence
```

### Kết quả thực thu được

```json
{
  "scope": "isolated_source_reproductions",
  "results": {
    "start_stop_race": {
      "defect_reproduced": true,
      "events": [
        "launch_in_flight",
        "coordinator_revoke",
        "proof_submitted",
        "container_created",
        "container_killed"
      ],
      "proof_before_launch_completes": {
        "kind": "same_boot",
        "worker_boot_id": "boot-1",
        "start_revoked": true,
        "container_running": false,
        "container": null
      },
      "limit": "Coordinator response is stubbed; proves premature agent proof and subsequent launch, not real overlap."
    },
    "empty_registry_false_absence": {
      "defect_reproduced": true,
      "inspection_calls": 0,
      "proof": {
        "kind": "same_boot",
        "worker_boot_id": "boot-1",
        "start_revoked": true,
        "container_running": false,
        "note": "never started on this agent"
      },
      "limit": "Simulated new agent object, not a killed OS process or actual surviving container."
    },
    "docker_daemon_error_as_stopped": {
      "defect_reproduced": true,
      "reported_running": false
    },
    "expired_runner_grant": {
      "narrow_fix_verified": true,
      "response": {
        "status": 409,
        "body": {
          "accepted": false,
          "reason": "expired"
        }
      },
      "closes": [
        {
          "reason": "deadman",
          "may_be_clean": false
        }
      ]
    },
    "quarantine_corruption": {
      "defect_reproduced": true,
      "commit_called": true,
      "quarantine_removed": true,
      "registered_sha256": "52ba2aca3683be3a78203d92de8d4e1128cb72a0f237e4dad946ec956de05361",
      "uploaded_sha256": "f3b0561cc328cb0078eade30e0f8746315754c148ce729a34f7acc1d93a6421a",
      "limit": "Real supplied finish/store/quarantine bodies; S3 and Coordinator are stubs, no real DB commit."
    }
  }
}
```

### Script tái hiện

```python
"""Isolated audit reproductions against the supplied S1_3_S1_6_evidence code.

Usage: python3 profilehub_followup_repros.py /path/to/extracted/S1_3_S1_6_evidence
Standard library only. Source bodies are loaded with AST; external services are
stubbed. This is NOT a PostgreSQL, S3, Docker, browser or production E2E run.
Assertions document observed defects in this revision, not desired behavior.
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import threading
import types
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(sys.argv[1]).resolve()
RESULTS = {}


def source_nodes(relative, names):
    path = ROOT / relative
    tree = ast.parse(path.read_text(), str(path))
    nodes = [ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)]
    nodes += [n for n in tree.body if getattr(n, "name", None) in names]
    return compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), str(path), "exec")


def agent_module(core):
    path = ROOT / "code/agent/fencing.py"
    tree = ast.parse(path.read_text(), str(path))
    tree.body = [n for n in tree.body if not (isinstance(n, ast.ImportFrom) and n.level)]
    module = types.ModuleType("audit_agent")
    sys.modules[module.__name__] = module
    module.core = core
    exec(compile(tree, str(path), "exec"), module.__dict__)
    return module


def agent_repros():
    events = []
    proofs = []
    core = types.SimpleNamespace(
        renew=lambda *a: types.SimpleNamespace(accepted=True, sequence=a[-1], ttl_s=60),
        revoke_start=lambda *a: events.append("coordinator_revoke"),
        confirm_stop=lambda c, rid, evidence: (proofs.append(dict(evidence)), events.append("proof_submitted"), "stub_response")[-1],
    )
    module = agent_module(core)
    launch_entered, launch_release = threading.Event(), threading.Event()
    live = set()

    def launch(h, valid_for):
        events.append("launch_in_flight")
        launch_entered.set()
        assert launch_release.wait(3), "test synchronization failed"
        live.add("old-container")
        events.append("container_created")
        return "old-container"

    def kill(name):
        events.append("container_killed")
        live.discard(name)

    grant = types.SimpleNamespace(runtime_id=uuid.uuid4(), fencing_token=1)
    agent = module.Agent(lambda: contextlib.nullcontext(None), "worker", "boot-1",
                         launch=launch, push_grant=lambda *a: True, kill=kill,
                         is_running=lambda name: name in live)
    thread_errors = []

    def start():
        try:
            agent.start(grant)
        except Exception as exc:
            thread_errors.append(repr(exc))

    thread = threading.Thread(target=start, daemon=True)
    thread.start()
    assert launch_entered.wait(3)
    agent.stop(grant.runtime_id)
    proof_before_launch_completes = dict(proofs[-1])
    launch_release.set()
    thread.join(3)
    assert not thread.is_alive() and not thread_errors
    assert proofs[-1]["container_running"] is False
    assert events.index("proof_submitted") < events.index("container_created") < events.index("container_killed")
    RESULTS["start_stop_race"] = {
        "defect_reproduced": True, "events": events.copy(),
        "proof_before_launch_completes": proof_before_launch_completes,
        "limit": "Coordinator response is stubbed; proves premature agent proof and subsequent launch, not real overlap.",
    }

    inspected = []
    restarted = module.Agent(lambda: contextlib.nullcontext(None), "worker", "boot-1",
                             launch=launch, push_grant=lambda *a: True, kill=kill,
                             is_running=lambda name: inspected.append(name) or True)
    restarted.stop(grant.runtime_id)
    assert not inspected and proofs[-1]["container_running"] is False
    RESULTS["empty_registry_false_absence"] = {
        "defect_reproduced": True, "inspection_calls": len(inspected), "proof": proofs[-1],
        "limit": "Simulated new agent object, not a killed OS process or actual surviving container.",
    }
    with patch.object(module.subprocess, "run", return_value=types.SimpleNamespace(
        returncode=1, stdout="", stderr="Cannot connect to the Docker daemon")):
        observed = module.docker_is_running("old-container")
    assert observed is False
    RESULTS["docker_daemon_error_as_stopped"] = {"defect_reproduced": True, "reported_running": observed}


async def runner_repro():
    tree = ast.parse((ROOT / "code/runner.py").read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Runner")
    method = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "h_grant")
    module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), method], type_ignores=[])
    env = {"asyncio": asyncio, "boottime": lambda: 100.0,
           "web": types.SimpleNamespace(json_response=lambda body, status=200: {"status": status, "body": body})}
    exec(compile(ast.fix_missing_locations(module), str(ROOT / "code/runner.py"), "exec"), env)
    closes = []

    async def close(reason, **kwargs):
        closes.append({"reason": reason, **kwargs})

    async def body():
        return {"sequence": 2, "valid_for_s": 30}

    runner = types.SimpleNamespace(_check=lambda req: None, deadman=True, grant_deadline=90.0,
                                   grant_seq=1, close=close)
    result = await env["h_grant"](runner, types.SimpleNamespace(json=body))
    await asyncio.sleep(0)
    assert result["status"] == 409 and runner.grant_deadline == 90.0
    assert closes == [{"reason": "deadman", "may_be_clean": False}]
    RESULTS["expired_runner_grant"] = {"narrow_fix_verified": True, "response": result, "closes": closes}


def quarantine_repro():
    env = {}
    exec("import hashlib, json, os\nfrom pathlib import Path\nfrom uuid import UUID", env)
    exec(source_nodes("code/coordinator/store.py", {"StoreError", "ObjectStore", "Quarantine", "object_key"}), env)
    registered, committed = [], []
    env["core"] = types.SimpleNamespace(
        register_snapshot=lambda *a, **kw: registered.append(kw),
        commit=lambda *a: committed.append(True) or types.SimpleNamespace(orphaned=False),
    )
    exec(source_nodes("code/coordinator/pipeline.py", {"Fault", "_maybe", "finish"}), env)
    blobs = {}

    class FakeS3:
        def head_object(self, *, Bucket, Key):
            if Key not in blobs:
                raise KeyError("NoSuchKey")
            return {}

        def put_object(self, *, Bucket, Key, Body, **kw):
            blobs[Key] = Body

        def get_object(self, *, Bucket, Key):
            return {"Body": io.BytesIO(blobs[Key])}

    store = object.__new__(env["ObjectStore"])
    store.bucket, store._s3 = "audit", FakeS3()
    good, corrupt = b"original-ciphertext", b"corrupted-ciphertext"
    expected = hashlib.sha256(good).hexdigest()
    manifest = {"snapshot_id": str(uuid.uuid4()), "profile_id": str(uuid.uuid4()),
                "operation_id": str(uuid.uuid4()), "ciphertext_sha256": expected,
                "size": len(good), "format": "camoufox-profile/v1", "engine": "camoufox",
                "engine_build_id": "audit-build", "envelope": {}}
    with tempfile.TemporaryDirectory(prefix="profilehub-audit-") as tmp:
        quarantine = env["Quarantine"](Path(tmp))
        quarantine.put(manifest, good)
        (Path(tmp) / manifest["profile_id"] / (manifest["snapshot_id"] + ".enc")).write_bytes(corrupt)
        env["finish"](lambda: contextlib.nullcontext(None), store, quarantine, manifest, workspace_id=uuid.uuid4())
        assert committed and registered[-1]["ciphertext_sha256"] == expected
        actual = hashlib.sha256(next(iter(blobs.values()))).hexdigest()
        assert actual != expected and quarantine.list() == []
        RESULTS["quarantine_corruption"] = {
            "defect_reproduced": True, "commit_called": True, "quarantine_removed": True,
            "registered_sha256": expected, "uploaded_sha256": actual,
            "limit": "Real supplied finish/store/quarantine bodies; S3 and Coordinator are stubs, no real DB commit.",
        }


agent_repros()
asyncio.run(runner_repro())
quarantine_repro()
print(json.dumps({"scope": "isolated_source_reproductions", "results": RESULTS}, ensure_ascii=False, indent=2))
```
