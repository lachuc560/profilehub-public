# ProfileHub — Review V4 và S1-ENG

Ngày review: 10/10/2026 (Việt Nam)  
Reviewer: Codex; Astra đối chiếu độc lập ADR-003, provider, lifecycle và bằng chứng S1-ENG.

## 1. Kết luận và quyền tiếp tục triển khai

**PASS WITH REQUIRED CHANGES. Giữ hướng V4: Python/FoxProfile reuse, Camoufox + fingerprint-chromium, UI mới. Cho phép tiếp tục code M2 theo từng engine**, bắt đầu bằng các sửa bắt buộc bên dưới và các test liên quan.

Phê duyệt **hướng persistent profile sau clean close** và **hướng dùng seccomp riêng để cho phép sandbox user namespace**, với các điều kiện trong bản review này. Không cần đổi lại storageState-first hoặc wrapper Node.

Cần phân biệt:

- **Được xây dựng M2 và test S1.3/S1.6:** có, sau khi cập nhật các hợp đồng nhỏ dưới đây vào ADR/spec; việc sửa code là phần đầu của M2.
- **M2/Gate 1 đã đạt:** chưa. Không dùng code runner/snapshot hiện tại nguyên trạng làm lifecycle production.
- **Production, tài khoản vận hành, failover hoặc pilot:** chưa mở. S1-ENG mới dùng DEV/TEST-SITE và coordinator/store MOCK.
- **BrowserLeaks:** để sau bản runnable theo quyết định của chủ dự án; không thêm nó thành điều kiện mở code M2.
- **Hai engine:** cùng tiếp tục. Một engine đạt không chứng minh engine kia đạt; không tự fallback giữa chúng.

Không tạo vòng lặp “phải có implementation S1.3/S1.6 hoàn chỉnh mới được viết implementation cần cho S1.3/S1.6”. Sửa bảng dependency để phân biệt mở công việc với nghiệm thu mốc. Không cần review lại toàn bộ kiến trúc nếu triển khai đúng các yêu cầu đã chốt này.

## 2. Kết luận theo đúng 5 mục của prompt

| Mục | Verdict | Phạm vi được chấp nhận / điều kiện |
| --- | --- | --- |
| 1. ADR-003 — full/overlay | **PASS WITH REQUIRED CHANGES** | Clean-close full phù hợp. Cần V4-02/03: marker gắn đúng lần chạy, r0, lineage overlay, apply có deletion, RPO theo từng loại dữ liệu, restore có kiểm build và staging. |
| 2. Seccomp / sandbox | **PASS WITH REQUIRED CHANGES** | Giữ derived seccomp, non-root và no-new-privileges; bổ sung cap-drop và bằng chứng sandbox thực tế. Ubuntu/AppArmor là kiểm chứng S1b, không coi launch thành công là sandbox đã đủ. Xem V4-05. |
| 3. Provider / engine policy | **PASS WITH REQUIRED CHANGES** | Fixed engine, không fallback và qualification riêng đúng yêu cầu. Cần enforce build/worker/display, phân biệt browser-started với operational-ready và nối lifecycle theo V4-01/04. |
| 4. S1-ENG evidence | **PASS WITH REQUIRED CHANGES** | Chấp nhận kết quả DEV trong đúng phạm vi đo; cả hai engine có tiến bộ thực chất. Sửa nhãn/diễn giải và bổ sung khả năng tái chạy theo V4-06. Production, overlay recovery, fencing/commit thật còn pending. |
| 5. REUSE_MAP | **PASS WITH REQUIRED CHANGES** | Quyết định reuse hợp lý; MIT notice đã có. Gói chưa chứa code vendored đã sửa/tests nên chưa xác minh được từng diff hoặc các con số test. Bổ sung source/diff tối thiểu, không phải viết lại module. |

“Required changes” là yêu cầu sửa có tiêu chí nghiệm thu, không phải kết luận phải bỏ hướng đang làm.

## 3. Đã kiểm gì và giới hạn của review

Đầu vào:

- `ProfileHub_v4_review.zip`: SHA-256 `dec3d4c51716ec6a998e6ebeeb96fc4591795b1f466657ba9a593928fd68df91`.
- `S1_ENG_evidence.zip`: SHA-256 `190c3d03396d98d636bf5da1a2961073e9eee8dc035028c7339e62d65630d22a`.
- `REVIEW_PROMPT_V4.md` và quyết định mới nhất trong hội thoại.

Đã thực hiện:

- Kiểm **56 file trong SHA256SUMS: tất cả khớp**. Report JSON và bốn ADR giống nhau giữa hai ZIP.
- Đọc raw JSON, log, identity, harness, provider, runner, snapshot, build/lock/seccomp và reuse map. Không chỉ đọc REPORT.md.
- Đối chiếu seccomp: JSON gốc giữ nguyên, đúng một rule bổ sung bốn syscall đã khai báo; hash file gốc khớp giá trị ghim.
- Xem cả **8 ảnh UI**.
- Codex chạy bốn kiểm tra hàm cô lập trên code đã giao; kết quả ở §8. Astra review độc lập bằng đọc source và evidence.
- Đối chiếu tài liệu chính thức Playwright, Chromium và Ubuntu cho sandbox.

**Không chạy lại browser/Docker/end-to-end hoặc toàn bộ test của dự án.** Hai ZIP không phải repo build được độc lập: thiếu source vendored thực tế, backend project manifest và tests. Không có UI source, API/migration source đầy đủ hoặc trace test M1 trong gói. Không kết luận các phần đó sai; chỉ chưa xác minh được.

Checksum khớp chứng minh file không đổi trong gói, không tự chứng minh mọi kết quả runtime là đúng. Kết quả DEV được chấp nhận dựa trên sự nhất quán giữa script, log và raw data, với giới hạn nêu rõ.

## 4. Sửa bắt buộc

### V4-01 — Blocker nghiệm thu M2: lifecycle và grant chưa theo hợp đồng R2

**Bằng chứng:** `code/runtime/runner.py:198–201,276–287,323–367,379–439`; `scripts/slice.py:154–164`.

- SIGTERM/SIGINT có thể gọi `close()` khi `provider.start()` còn đang await. Lock chỉ bảo vệ các lần close, không serialize với start. Launch đang chờ vẫn có thể tiếp tục tới restore tab/READY sau yêu cầu stop.
- Deadman task chỉ khởi động sau launch, restore tab và READY. Startup dài chưa được watchdog này bảo vệ.
- Không có grant thì runner mặc định tắt deadman; harness hiện bỏ grant hoàn toàn. Điều này phù hợp một spike được ghi rõ, chưa phù hợp managed mode.
- `h_grant` chỉ so sequence rồi cộng TTL vào thời điểm nhận. Grant có sequence mới vẫn được nhận sau deadline cũ; không giữ đầy đủ deadline bảo thủ và điều kiện không hồi sinh quyền của R2.
- Browser-close callback gắn sau restore tab, để lại khoảng cần xử lý crash trong startup.

**Phải sửa:**

1. Một state machine/serialization cho start, stop và cleanup theo runtime generation. Stop giữa Starting phải cancel/drain pending launch; không phát READY hoặc stop proof khi start cũ còn có thể tạo browser.
2. Managed mode bắt buộc grant hợp lệ trước launch; chế độ MOCK/spike phải explicit và không dùng làm mặc định production.
3. Giám sát deadline từ Starting, tiếp tục ở Active/Closing. Giữ CLOCK_BOOTTIME/boot identity theo R2; transport nội bộ không được cộng lại nguyên TTL để kéo dài deadline. Grant/ACK đến sau hạn bị từ chối; seq mới không đủ để hợp lệ.
4. Gắn xử lý browser crash ngay khi có context. Close có timeout; khi không đóng được phải đi unclean/recovery và kill/fence theo agent, không treo vô hạn.
5. Stop proof của agent vẫn phải loại trừ start đến muộn và xác nhận đúng container/process ownership; runner marker không thay proof đó.

**Test bắt buộc:** signal/stop giữa slow start; grant hết hạn trong startup; renew trễ có seq mới; crash khi restore tab; start hoàn tất muộn sau stop. Không có READY/marker hợp lệ hoặc runtime thứ hai khi điều kiện dừng chưa được giải quyết.

Đây là nối code mới với A-01 đã chốt, không mở lại kiến trúc lease.

### V4-02 — Major trước full commit: clean-close marker phải gắn đúng lần chạy

**Bằng chứng:** `runner.py:70–88,339–355,385–390`; `snapshot.py:47–57,80–87`; `ADR-003:20–25`.

Marker có build/checksum/runtime ID nhưng pack chỉ kiểm tồn tại và engine. Vì vậy một marker thuộc build/runtime/identity khác vẫn có thể được nhận nếu chỉ cùng engine. Codex đã tái hiện ở cấp hàm: manifest nhận build mới, marker vẫn ghi build cũ.

Runner có xóa marker cũ trước launch, là hướng đúng; tuy nhiên nhánh grant-expired return nằm trước bước đó. Không được dùng marker cũ để chứng minh một launch attempt khác đã clean-close.

**Phải sửa:**

- Agent cung cấp expected close receipt gắn profile, runtime generation, engine/build, identity và original operation. Pack đối chiếu marker với receipt; retry cùng operation hợp lệ được phép, không biến marker cũ thành lần close mới.
- Invalidate marker khi bắt đầu attempt có thể sử dụng volume; ghi marker atomically. Giữ quyền độc quyền volume từ close tới pack, pack đọc volume ở chế độ chỉ đọc.
- Xác nhận không còn process phải theo runtime/container ownership và death proof của agent. Lỗi đọc process state là **unknown**, không được suy thành zero.
- Marker xác nhận điều kiện nội dung để tạo full; không tự cấp lease hoặc quyền commit.
- Sửa câu “không còn file lock” trong bảng ADR. Lock Firefox còn lại sau một close đã được xác nhận có thể là stale và được loại khỏi snapshot. File lock không phải tiêu chí duy nhất.

**Định nghĩa clean close chấp nhận được:** có yêu cầu đóng của đúng runtime; close hoàn tất không lỗi và không bị đường crash/deadman đánh dấu unclean; không còn browser/process thuộc runtime; pending start đã bị triệt tiêu; giữ exclusive volume; marker/receipt đúng generation. Không chỉ “gọi context.close() không ném lỗi + thấy file marker”.

**Test bắt buộc:** clean-close A → start attempt B lỗi/hết grant/kill → pack với receipt B bị từ chối; retry original close A vẫn idempotent khi hợp lệ; pack và launch không cùng sử dụng volume. Giữ các test kill/crash đang có.

### V4-03 — Major trước schema/pipeline: chốt semantics full, overlay và restore

**Bằng chứng:** `ADR-003:20–30`; `plan/CLOUD_SYNC_DESIGN.md:133–149,215,248–259,326–341`; `runner.py:264–269`; `snapshot.py:96–119`.

Code có overlay export, **chưa có apply/recovery overlay** trong gói. ADR còn chưa làm rõ base full khác với CAS head, r0 chưa từng chạy browser và recovery cần browser trong khi maintenance lease không cho launch.

Restore hiện ghi payload vào thư mục đích trước khi kiểm manifest; chỉ kiểm engine/format, không kiểm build. Kiểm tra cô lập xác nhận wrong build vẫn được nhận, và cross-engine bị từ chối sau khi đã ghi file.

**Chốt hợp đồng để code:**

1. Tách `snapshot_kind` (full/overlay/initial hợp lệ) khỏi `operation_kind` (initial/checkpoint/close/import/restore/recovery). Overlay có full-base ID/revision bất biến cùng engine/build/identity. `expected_base_rev` cho CAS vẫn là head đã được ACK theo R2; không dùng full base thay CAS head.
2. Full base còn được overlay giữ tham chiếu thì không được GC. Recovery lấy đúng overlay đã commit và đúng lineage, không “overlay mới nhất bất kỳ”.
3. Chốt r0 là **typed empty initial**, có engine/build/identity, không giả marker clean-close của browser chưa chạy. Quy định rõ nó là base khởi tạo hợp lệ cho phiên đầu và overlay đầu. Không phải thêm ngoại lệ “pack bỏ qua marker” cho một thư mục đã được dùng.
4. Recovery cần browser phải chạy bằng runtime lease giới hạn, không launch bằng maintenance lease đơn lẻ. Chuyển quyền trong transaction, giữ một owner; chặn điều khiển và navigation/tab restore cho tới khi apply xong. Định nghĩa capability của runtime recovery và đường commit tương ứng.
5. Apply phải tái lập state được checkpoint, **bao gồm dữ liệu đã xóa**. Không chỉ add/update khiến cookie/localStorage/IndexedDB cũ sống lại. Test origin bị xóa hẳn và thứ tự restore trước navigation.
6. Recovery thành công khi clean-close tạo full recovery và commit hoàn tất, hoặc admin chấp nhận checkpoint cũ có audit. Lost ACK vẫn resolve original operation, không tạo conflict giả.
7. RPO của overlay chỉ áp dụng dữ liệu nó lưu được. Phần chỉ có trong full quay về lần full cuối; phần bị exclusion bỏ hẳn không được hứa khôi phục. UI phân biệt “checkpoint dữ liệu phiên” và “bản lưu đầy đủ sau đóng”, không lấy timestamp overlay để khẳng định mọi trạng thái đã được lưu.
8. Xác thực metadata envelope trước restore; kiểm engine/build/schema/format/identity theo contract. Giải nén vào staging mới, đối chiếu manifest rồi mới publish volume. Wrong build chỉ qua migration được duyệt; lỗi không để thư mục đích trở thành bản restore dùng được.
9. `content_sha256`/file count/size đã có trong manifest thì phải kiểm hoặc ghi rõ không dùng; không để một trường trông như kiểm toàn vẹn nhưng thực tế bị bỏ qua. Giới hạn kích thước/số file restore và từ chối member bất hợp lệ. GCM ngoài archive vẫn là lớp xác thực chính; lỗi manifest không đồng nghĩa GCM đã bị phá.

**Test S1.3 bổ sung:** r0→phiên đầu→overlay; full có A/B rồi overlay xóa A/cập nhật B; wrong base/build/identity; restore lỗi không publish; retention giữ base; lost ACK close/recovery không nhân revision. Đây là các test triển khai M2, không yêu cầu đã tồn tại trước khi viết M2.

### V4-04 — Major trước managed launch: enforce build/worker/display và operational-ready

**Bằng chứng:** `camoufox.py:232–271`; `fingerprint_chromium.py:143–175,192–194`; `contract.py:70–81,104–127,212–241`; `runner.py:392–433`; `runtime/images/entrypoint.sh:11–15`.

Hai validate_identity chưa so `identity.engine_build_id` với build đang chạy. Build ID dạng version+adapter không tự ràng buộc archive/image digest. Runner chưa gọi worker compatibility check; hình học Xvfb nhận từ PH_SCREEN/default, chưa xác nhận khớp identity.

Sai mật khẩu proxy vẫn phát `PH:READY` trong evidence, rồi request tới site mới lỗi. Điều này không phủ nhận test “không request trực tiếp”; nó chứng minh READY hiện là browser đã khởi động, chưa phải profile đã qua preflight.

**Phải sửa:**

- Agent chọn image bằng digest và build/archive đúng theo metadata; runner/provider kiểm expected build/schema và worker class trước launch. Không migrate ngầm.
- Identity cũ không thay đổi chỉ vì nâng dependency. Kiểm drift của Chromium vẫn cần ở ranh giới build/config/observed fields; câu “không áp dụng drift vì persona truyền thẳng” cần thu hẹp.
- Bind/validate Xvfb geometry từ identity; thiếu/sai PH_SCREEN không được âm thầm dùng default và cấp quyền điều khiển.
- Phân biệt `browser_started` với `operational_ready`. Chỉ cấp control sau restore, identity và browser-side proxy probe đã đạt. Tab đã lưu không tự truy cập website trước preflight.
- Đồng bộ ADR-004 với interface thực tế: observe/overlay hiện ở runner, các method build_launch/health/export/apply trong bảng không trùng Protocol. Không ép tên method; cần rõ bên nào sở hữu và capability nào chưa implement.
- Capability “full config pin” không được diễn giải thành mọi output fingerprint đều bất biến; Camoufox canvas đã được ghi là không cam kết.

**Test bắt buộc:** sai build/schema/worker, sai geometry và proxy lỗi không đạt operational-ready. Hai engine chạy cùng bộ contract tests với khác biệt capability được khai báo.

### V4-05 — Major trước qualification sandbox: giữ seccomp, bổ sung điều kiện vận hành

**Bằng chứng local:** `runtime/seccomp/make_profile.py:20–42`; `runtime/seccomp/browser-userns.json`; `scripts/slice.py:166–171`; `ENGINE_STATUS.md:19`.

Đã xác minh derived JSON giữ nguyên default được ghim và thêm một rule allow `clone/unshare/setns/chroot`. Hướng này có cơ sở: tài liệu Playwright mô tả default seccomp cộng `clone/setns/unshare` để chạy Chromium sandbox bằng user riêng [W1]. Điều đó **không** tự chứng minh bản fork/container của mình đã có đầy đủ sandbox.

**Chấp nhận để tiếp tục DEV/M2 với các điều kiện:**

- Giữ non-root, no-new-privileges, read-only rootfs và vùng ghi riêng. Runtime launch thêm `--cap-drop=ALL` và test lại; lệnh harness đang giao chưa có tùy chọn này dù ADR ghi “không capability”.
- Không dùng privileged, host PID/IPC/network hoặc `--no-sandbox` như cách sửa mặc định. Tiếp tục dùng shared memory riêng phù hợp thay vì mở IPC host.
- Giữ ngoại lệ `chroot` nếu cần cho sandbox thực tế; ghi lý do/test chứng minh. Default ghim hiện cho chroot theo CAP_SYS_CHROOT, còn rule mới cho độc lập với điều kiện đó. Không gọi bốn syscall này là “giữ nguyên default”.
- Thu launch args thực tế và bằng chứng sandbox của renderer/browser: namespace, privilege/capabilities và sandbox status phù hợp engine. `Seccomp: 2` của container một mình không chứng minh filter riêng của browser; không có `--no-sandbox` cũng chưa đủ.
- Ubuntu 24.04: kiểm AppArmor và user namespace trên **host thực tế**. Ubuntu có hạn chế unprivileged userns qua AppArmor [W2, W3]. Nếu có denial, dùng policy giới hạn cho runtime phù hợp; không tắt AppArmor hoặc hạn chế userns toàn host để đổi lấy kết quả pass.
- Ghim và ghi image digest, kernel/AppArmor/runc/Docker/seccomp profile hash của worker được qualify. Mọi lần đổi policy/image có test liên quan.
- Sandbox preflight không đạt thì báo engine chưa sẵn sàng trên worker đó; không giảm sandbox âm thầm.

Sửa `ENGINE_STATUS.md` từ “với browser-userns có đủ” thành “khởi động được với profile này trên DEV; mức sandbox thực tế chờ evidence”. Chỉ kết luận đầy đủ sau S1b. Chromium dùng nhiều lớp sandbox tùy kernel, nên cần đo đúng lớp thay vì suy từ launch [W4].

### V4-06 — Major cho khả năng kiểm chứng, không chặn code độc lập: bổ sung evidence tối thiểu

**Bằng chứng:** `README.md`, `REUSE_MAP.md`, `code/vendor/UPSTREAM.md` và inventory ZIP.

- Gói có vendor LICENSE và UPSTREAM nhưng **không có code vendored đã sửa hoặc test files**. Không thể xác nhận sửa cookie TTL, persona regenerate, launch sandbox args và 203 tests chỉ bằng bảng mô tả.
- Có Dockerfile nhưng thiếu project manifest/source đủ để build lại theo README. Đây là gói evidence phụ thuộc repo hiện có, cần ghi đúng.
- Chưa có overlay apply/recovery, real grant/fencing/lost ACK, production proxy hoặc native x86_64 evidence. Những mục này đã được khai pending, không gọi lại thành “test fail”.
- `ENGINE_STATUS.md:21` ghi outerAfter1s 1265×1420; report hiện tại là 1050×748. Sửa theo raw JSON. Nguyên nhân “chỉ tab automation, không phải tab người dùng” mới là giả thuyết chờ M3.
- Browser crash test dùng chủ động kill browser. Không gọi đó là đã mô phỏng đầy đủ mọi OOM hoặc mọi kiểu crash.

**Giao tiếp theo:** commit/source archive hoặc focused patch chứa runner/snapshot/provider đã sửa, các module vendored liên quan và tests; manifest/hash của lần chạy; lệnh tái chạy theo môi trường. Không cần gửi browser binary lớn, cookie tài khoản thật, khóa snapshot cũ hay secret.

Reuse map đã giữ MIT notice phù hợp với file license được giao. Tiếp tục giữ notice trong bản build có mã sao chép; dependency/browser/font có giấy phép riêng. Chưa kết luận toàn bộ bản phân phối đã được audit license. Không cần audit pháp lý mở rộng để tiếp tục spike nội bộ.

## 5. Chấm riêng từng engine

| Nội dung | Camoufox | fingerprint-chromium |
| --- | --- | --- |
| DEV vertical slice đã giao | **Đạt phạm vi đã đo**: Linux arm64 trên Docker Desktop | **Đạt phạm vi đã đo**: Linux amd64 qua giả lập trên Docker Desktop |
| Phạm vi identity | 1 identity Windows, 4 lần quan sát qua container | 1 identity Windows, 4 lần quan sát qua container |
| Open/close/full restore | Có log và raw data; cookie lâu dài, cookie phiên, localStorage, IndexedDB và tab còn trên TEST-SITE | Tương tự; có ích cho kiểm chứng persistent profile/đường lưu cookie trong setup này |
| Proxy HTTP/SOCKS5 có auth | Có evidence TEST-SITE; SOCKS5 qua bridge | Có evidence TEST-SITE qua bridge |
| Proxy sai/chết | Site nhận 0 request trong mạng test; chưa chứng minh mọi đường egress production | Tương tự |
| Identity hỏng | Bị từ chối; test bỏ font tạo drift cũng bị từ chối | Persona hỏng bị từ chối |
| Geolocation | Đã trả position, accuracy 50 trong raw data | Đã trả position, accuracy 50 trong raw data |
| Canvas | 4 giá trị khác nhau, ghi rõ không cam kết | 1 giá trị trong mẫu này; không suy ra mọi worker/build |
| Full sau kill/browser-crash | Bị từ chối với volume test mới | Bị từ chối với volume test mới |
| Overlay recovery, real commit/fencing | **Pending** | **Pending** |
| Native production x86_64 / AppArmor | **Pending** | **Pending** |
| M2 coding | **Cho tiếp tục với V4-01…06** | **Cho tiếp tục với V4-01…06** |
| Production readiness | **Chưa đạt điều kiện công nhận** | **Chưa đạt điều kiện công nhận** |

Kết quả geolocation đã cải thiện so với S1.1 Node cũ; không tiếp tục dùng lỗi denied của report cũ làm blocker cho case DEV hiện tại. Tuy nhiên probe này chạy trên loopback, không thay probe HTTPS qua proxy production.

Số liệu memory một mẫu không dùng để tính capacity. Bốn observations không phải thử nhiều profile độc lập hoặc handoff giữa hai worker production. Chưa có ICE/STUN/DNS leak measurement thì không kết luận đã leak hoặc hết leak; phần đó vẫn theo lịch test sau bản runnable.

## 6. UI/UX và ghi chú M1

**Chấp nhận hướng UI mới để tiếp tục.** Ảnh cho thấy Profiles, wizard chọn engine, drawer chi tiết, Proxies và trang remote có cấu trúc thống nhất. Có nhãn dữ liệu mẫu/Thử nghiệm, nút mở chưa hoạt động và phần remote giải thích trạng thái chưa có worker. Đây là cách biểu đạt DEV trung thực.

Chỉ kết luận từ ảnh, chưa xác minh source độc lập hoặc tương tác/accessibility:

- Bảng admin có 3.002 profile và màn nhân viên có 1.189 dòng theo bộ fixture; đây không phải benchmark hay bằng chứng server-side RBAC.
- Có trạng thái chưa có r0/đang khởi tạo, phù hợp việc chưa nối worker.
- Khi chuẩn bị cho nhân sự dùng, chuyển thuật ngữ M2/S1.2/r0/build chi tiết khỏi luồng thường sang chẩn đoán; giữ banner kỹ thuật trong DEV. Đây là polish sau, không chặn M2.
- Clipboard hiện mới xác nhận luồng bị chặn theo báo cáo người thực hiện. Kiểm thao tác copy thành công trong HTTPS/browser thật trước nghiệm thu vault UI; không cần hoãn ADR vì mục này.
- Hai profile QA và tài khoản nhân viên thử là dữ liệu DEV được báo cáo. Không xóa tự động trong review; tách seed/test khỏi dữ liệu triển khai.

## 7. Giao việc tiếp cho Claude Code

1. Áp bản review vào ADR-003/004, ADR-002 và các đoạn persistence/readiness tương ứng. Đánh dấu **accepted with required changes**, không để toàn bộ M2 “chờ reviewer” nữa.
2. Làm V4-01/02/04 trước khi nối runner vào coordinator. Code các test race/deadline/receipt/compatibility cùng thay đổi.
3. Implement V4-03: r0, full/overlay lineage, apply/recovery, staged restore; nối commit/quarantine/idempotency với A-02 đã chốt.
4. Dùng local TEST-SITE/Postgres/object-store test để hoàn thiện chức năng và fault tests khi chưa có R2/proxy/VPS thật. Ghi đúng nhãn; bản test local không thay integration cloud thực tế.
5. V4-05: bổ sung cap-drop và sandbox diagnostics; khi có VPS x86_64 mới qualify từng engine trên worker class cụ thể. Sandbox không chứng minh được thì giữ pending.
6. Giao gói diff/evidence nhỏ theo V4-06. Không cần lặp lại toàn bộ tài liệu đã đóng. Nếu muốn đổi invariant lease/death-proof/commit thay vì sửa theo review, trình đúng diff thay đổi đó.
7. Tiếp tục UI/M1 và phần remote độc lập. Chưa pilot hoặc dùng tài khoản vận hành cho tới khi các gate tương ứng đạt.

**Không bắt buộc có đầy đủ VPS/proxy/domain ngay để tiếp tục viết code.** Những đầu vào đó cần cho các phép đo production, không phải điều kiện để sửa guard hoặc viết pipeline/test.

Gói còn chứa `CLOUDFLARE_DIFF_FOR_REVIEW.md`, một diff riêng ngoài 5 mục của prompt V4. Bản review này không xác nhận pricing, cấu hình Access/Tunnel hay offboarding của diff đó đã đạt. Điều này không chặn công việc M2 local; phần Cloudflare giữ ở luồng kiểm chứng hạ tầng/remote tương ứng.

## 8. Kết quả kiểm tra hàm do Codex thực hiện

Phương pháp: chạy nguyên thân hàm từ source giao kèm, cô lập bằng AST; thay provider/HTTP/clock bằng stub, dùng thư mục tạm. Không sửa code đầu vào, không launch browser, không gọi mạng và không giả đây là end-to-end.

| Ca kiểm tra | Kết quả thực tế | Ý nghĩa |
| --- | --- | --- |
| Pack có marker cùng engine nhưng build/runtime/identity cũ | Được nhận; manifest ghi build hiện tại, marker giữ build cũ | Pack thiếu đối chiếu receipt/build/generation |
| Unpack cùng engine/format nhưng build khác, content_sha256 sai | Được nhận | Thiếu build guard và đối chiếu digest manifest ở hàm unpack |
| Unpack khác engine | Ném SnapshotError nhưng data.txt đã được ghi vào đích | Có kiểm engine, nhưng chưa reject/publish atomically |
| h_grant: deadline cũ 90, clock hiện tại 100, seq mới, valid_for_s=30 | HTTP 200 accepted; deadline thành 130 | Grant đã hết hạn vẫn có thể được gia hạn ở hàm hiện tại |

Các kết quả trên xác nhận guard còn thiếu tại các hàm; không chứng minh một client bên ngoài đã khai thác được hệ thống, không kiểm qua lớp envelope GCM và không thay test agent/coordinator.

## 9. Nguồn chính thức cho phần sandbox

Đối chiếu ngày 10/10/2026. Khuyến nghị của reviewer về isolation/qualification được nêu riêng với hành vi tài liệu mô tả.

- **[W1] Playwright Python — Docker:** khuyến nghị user riêng và seccomp cho sandbox; rule ví dụ gồm clone/setns/unshare. [Tài liệu](https://playwright.dev/python/docs/docker).
- **[W2] Ubuntu 24.04 release notes:** có hạn chế unprivileged user namespaces qua AppArmor. [Tài liệu](https://documentation.ubuntu.com/release-notes/24.04/).
- **[W3] Ubuntu security — AppArmor:** policy có thể giới hạn quyền dùng user namespaces. [Tài liệu](https://documentation.ubuntu.com/security/security-features/privilege-restriction/apparmor/).
- **[W4] Chromium — The Linux Sandbox:** mô tả nhiều lớp namespace/seccomp và lựa chọn theo kernel. [Source chính thức](https://chromium.googlesource.com/chromium/src/+/main/sandbox/linux/README.md).

Nguồn Ubuntu đã truy xuất được mô tả chính thức qua kết quả tìm kiếm; mở toàn trang ở lượt đối chiếu gặp HTTP 429. Không lấy lệnh cấu hình AppArmor chưa thử làm bằng chứng runtime đạt.

