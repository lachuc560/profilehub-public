# REVIEW ROUND 2 — ProfileHub / Camofox

Ngày review: 09/10/2026. Reviewer: Astra; Codex đối chiếu độc lập và hoàn thiện báo cáo.

Đầu vào: plan v2, `CHANGES_FROM_REVIEW.md`, `REVIEW_ROUND1.md` bản cuối và prompt vòng 2. ZIP SHA-256: `13d32f9946e4e3f42f3d77d3f95b4bea75a6565c77fe5a806c9d139ea6725dbd`. Số dòng dưới đây thuộc bộ v2. Chỉ review; không chạy script và không sửa plan gốc.

## 1. Kết luận

**PASS WITH REQUIRED CHANGES.** V2 đã xử lý đúng phần lớn review: **11/15 mục đóng ở mức thiết kế; A-01, A-02, A-08, A-13 đóng một phần**. Hai mục cuối chỉ còn sửa câu chữ nhỏ.

Hai Blocker còn lại đã thu hẹp thành các hợp đồng cụ thể: khởi tạo/thu hồi quyền start và bằng chứng dừng; commit recovery sau mất ACK, import không runtime và chuyển về Ready. Chưa thấy lý do đổi hướng kiến trúc hoặc mở rộng scope.

**Cho phép đi tới M2 có điều kiện** sau khi đưa các đoạn sửa §3 dưới đây vào plan và S1 tiên quyết đạt. M3 mở sau Gate 1 cùng S1.4; không cần review kiến trúc vòng 3 chỉ vì code và test chưa được thực hiện. Nếu chọn cách sửa khác làm thay đổi các invariant, cần review phần khác biệt đó.

Không có evidence runtime mới trong gói này. “Đã đóng” dưới đây nghĩa là yêu cầu đã được giải quyết trong thiết kế, **không** có nghĩa gate đã pass hoặc nền tảng thật đã qualified.

## 2. Danh sách vấn đề

### Đối chiếu đủ 15 issue

| ID | Trạng thái vòng 2 | File + mục/dòng | Kết quả đối chiếu |
| --- | --- | --- | --- |
| A-01 | **Đóng một phần — còn Blocker** | `CLOUD_SYNC_DESIGN.md` §5.2–5.3, dòng 203–236; §5.6, 319–351 | Đã có deadline từ lúc gửi, boot ID/sequence, ACK trễ không hồi sinh, deadman theo deadline và không tự failover. Còn thiếu bootstrap cho lease `starting`, chặn start cũ đến muộn sau stop proof, và phạm vi/thời hạn của bằng chứng “host bị cô lập”. Chi tiết bên dưới. |
| A-02 | **Đóng một phần — còn Blocker** | `CLOUD_SYNC_DESIGN.md` §4.2–4.4, 122–185; §5.4, 247–279; §6, 370; `IMPLEMENTATION_PLAN.md` §4, 191–196 | Snapshot/rev đã tách, khóa profile→lease, idempotency operation, quarantine và `binding_conflict` đã rõ. Nhưng recovery operation mới chưa nối với operation gốc mất ACK; import dùng lease không được enum/commit chấp nhận; profile mới và kết thúc maintenance/recovery chưa có đường Ready nhất quán. |
| A-03 | **Đã đóng — thiết kế** | `IMPLEMENTATION_PLAN.md` §2.1, 66–81; `CLOUD_SYNC_DESIGN.md` §5.5, 283–307; `TEAM_APP_SPEC.md` §3, 77–78, §5.3/5.5 | HTTPS/WSS, session/auth epoch, một đường input, barrier trước cấp bên mới, revoke active socket và Tailscale độc lập đã có. Reveal/TOTP đúng là không đòi profile đang mở; inject mới cần control. Cần chứng minh bằng S1.4/Gate 1B. |
| A-04 | **Đã đóng — thiết kế** | `CLOUD_SYNC_DESIGN.md` §3, 69–98; `IMPLEMENTATION_PLAN.md` §2.1, 83; §3.2, 130/152 | Probe public tách control plane; proxy IP pin, network policy và WebRTC mặc định chặn. Đã nói rõ periodic check của agent không phải browser check; chỉ browser check lúc mở được chứng minh đúng đường browser. Domain probe là dependency được ghi rõ, không phải lý do mở public dashboard. |
| A-05 | **Đã đóng — thiết kế** | `CLOUD_SYNC_DESIGN.md` §2, 19–57; §8, 417–425; `OPUS_TASK.md` S1.1, 56 | Tách input/output, pin launch prefs/host class, không suy từ 17 trường thành toàn fingerprint; geometry/history có điều kiện đo; noVNC chỉ scale. Production x86_64/two-worker vẫn phải chạy thật. |
| A-06 | **Đã đóng — thiết kế** | `IMPLEMENTATION_PLAN.md` §3.2, 114–128; `CLOUD_SYNC_DESIGN.md` §4.1, 104; §5.3, 223–235; §5.4, 242–245 | Umask phủ cả nhánh Playwright ghi file; đúng path hash; một owner restore; IndexedDB explicit, không dùng context sibling; required plugin health fail-closed; export lưu đúng snapshot local. Serialization/health cần được thực hiện và test, không phải lỗi kế hoạch còn mở. |
| A-07 | **Đã đóng — thiết kế** | `CLOUD_SYNC_DESIGN.md` §2.4, 59–67; §4.1, 104–118 | Bỏ cam kết rollback JSON hai chiều; migration theo bộ, giữ snapshot cũ; fallback persistent context có ADR/spike và clean-close snapshot. Không bắt build fallback trước khi có nhu cầu thực. |
| A-08 | **Đóng một phần — còn Minor** | `CLOUD_SYNC_DESIGN.md` §7, 384–413; §6, 373 | Backup manifest/GC/key retention/drill bản cũ đã đáp ứng. Riêng câu mất worker “≤10 phút” ở dòng 403 chưa đúng khi checkpoint upload liên tiếp thất bại mà runtime vẫn chạy. Sửa thành tuổi checkpoint cloud thành công cuối. |
| A-09 | **Đã đóng — thiết kế** | `IMPLEMENTATION_PLAN.md` §4, 184/189–190; §4.1, 237–262; `TEAM_APP_SPEC.md` §3–4 | Secret kinds/envelope, API reveal/TOTP/inject, MFA/RBAC/no-store/audit, mask CSV và inject ràng buộc control/hostname đã rõ. XTEST/Unicode/focus thực tế là nội dung S1.4; không coi dự kiến dùng XTEST là đã chứng minh inject hoạt động an toàn. |
| A-10 | **Đã đóng — thiết kế** | `IMPLEMENTATION_PLAN.md` §7, 375–394; `OPUS_TASK.md` §3–4; `PLATFORM_COMPATIBILITY.md` §0, 7–12 | Đã có bảng dependency chính, Gate 4-P1/P2 tách, fencing fail không mở failover một operator, pilot sau safety và trước dashboard lớn. Dùng bảng §7 làm chuẩn; đồng bộ dòng tóm tắt `OPUS_TASK.md:16` để M5 được làm trước cohort import của pilot, tránh đọc mũi tên tóm tắt thành dependency ngược. |
| A-11 | **Đã đóng — thiết kế Phase 2** | `IMPLEMENTATION_PLAN.md` §5.2, 316–322; §6, 354–361 | Runner qua broker với capability/epoch, không cầm key browser; reconcile ba kết quả có evidence, không retry do “không thấy trên UI”, bỏ lời hứa at-most-once. Giữ Phase 2. |
| A-12 | **Đã đóng — thiết kế** | `REPO_AUDIT.md` §1.3, 59–64; `IMPLEMENTATION_PLAN.md` §3.3, 164; `OPUS_TASK.md` §1, 21 | Tách full CI Node phù hợp OpenClaw với runtime Node22 production deps; pin patch/toolchain; không gọi cài đặt chưa chạy là verified. |
| A-13 | **Đóng một phần — còn Minor** | `REPO_AUDIT.md` §1.1, 25; Q5, 121; `IMPLEMENTATION_PLAN.md` §3.2, 113; `README.md:22` | Ngày commit đã ghi cả offset/UTC; P2 ở thiết kế chính đã thành regression test đúng source. README vẫn gọi P2 là patch “tắt fallback GeoIP”; sửa một câu để khỏi giao việc theo summary cũ. |
| A-14 | **Đã đóng — thiết kế** | `TEAM_APP_SPEC.md` §3, 86–90; `CLOUD_SYNC_DESIGN.md:33`; `IMPLEMENTATION_PLAN.md` §8, 425–433 | Đúng phạm vi export permission/identity hash; benchmark→quota thấp→soak→tăng dần, không cam kết 50–100 runtime từ mẫu macOS. |
| A-15 | **Đã đóng — phạm vi** | `CHALLENGE_HANDLING.md` §1, 22–27; `TEAM_APP_SPEC.md:54` | Đã ghi lựa chọn manual-first là quyết định người lập plan, không gán thành lệnh cấm của người dùng; Phase 2 có nhu cầu thì quyết định riêng. Không cần solver để hoàn tất core. |

Không mở issue ID mới. Những phần còn lại của A-01/A-02 là lỗi nối các hợp đồng vừa sửa, không phải yêu cầu thêm tính năng.

### Phần còn lại của hai Blocker

**A-01 — bootstrap và stop proof chưa khép kín (suy luận từ plan).**

- Acquire tạo lease `starting` tại dòng 219, nhưng renew chỉ nhận `active/closing` tại 322. Deadman thiếu file thì kill tại 335, trong khi file chỉ được ghi sau ACK hợp lệ tại 334. Chưa có deadline/grant đầu tiên trước khi start; một phiên khởi động lâu có thể không bao giờ tới `active` đúng giao thức.
- “Docker không chạy” tại 343–344 chỉ là ảnh chụp một thời điểm nếu lệnh start cũ vẫn có thể đang queue hoặc tới muộn. Plan yêu cầu start hợp lệ nhưng chưa nói agent kiểm tính hợp lệ **lúc thực thi**, serialize start/stop và vô hiệu hóa start cũ trước khi phát stop proof. Một trace cần loại: inspect chưa có container → cấp runtime mới → start cũ tới agent → browser cũ chạy.
- Bằng chứng (c) tại 345 “host đã tắt hoặc bị cô lập” chưa phân biệt mất đường control với mất toàn bộ đường tới website/proxy, cũng chưa giữ fencing đến lúc process cũ bị hủy. Tạm cắt mạng rồi reconnect một VM còn browser sống không phải bằng chứng runtime đã dừng.

**A-02 — idempotency recovery và trạng thái maintenance còn mâu thuẫn (suy luận từ plan).**

- Trace mất ACK: operation đóng `opA` đã commit r13, agent vẫn giữ quarantine; coordinator cấp recovery `opB` theo 267. SQL chỉ tìm operation hiện tại tại 146, không thấy `opB`, rồi expected base r12 xung đột head r13. Kết quả có thể là conflict giả thay vì xác nhận r13. Cần resolve `opA` trước, không chỉ viết “recovery idempotent”.
- Import tại 279 dùng “lease kiểu import, không runtime”; enum ở 203 không có kind ấy, guard commit tại 148–150 chỉ chấp nhận runtime active/closing hoặc recovery và đòi runtime ID khớp. Chưa có guard thống nhất cho initial/import/restore.
- Điều kiện Ready tại 179–183 yêu cầu final close commit hoặc admin chấp nhận head cũ, nhưng chưa có trường hợp profile mới/chưa từng chạy và maintenance thành công. Bảng reboot tại 370 lại chuyển thẳng Ready từ checkpoint dù chưa có quyết định chấp nhận mất thay đổi. Recovery/import thành công cũng chưa chỉ rõ transaction kết thúc operation, nhả lease và đổi state. Giữ `binding_conflict` chặn mở như v2 là đúng, không gỡ chỉ vì snapshot đã sync.

## 3. Nội dung thay thế viết sẵn

### A-01 — bổ sung vào `CLOUD_SYNC_DESIGN.md` §5.3/§5.6; đồng bộ agent interface

> **Cấp quyền khởi động và gia hạn:** lease runtime được renew ở các trạng thái `starting`, `active`, `closing`; tất cả đều yêu cầu đúng runtime/token/worker boot ID, lease chưa hết hạn và không bị thu hồi. Trước khi tạo container, agent xin xác nhận grant đầu tiên cho lease `starting`, đo `t_send` bằng cùng CLOCK_BOOTTIME, nhận ACK còn hạn và đặt deadline bảo thủ theo chính `t_send`. Ghi deadline/token/sequence trước khi browser có thể chạy. Chưa có grant hoặc grant hết hạn thì không tạo/khởi động browser. Startup kéo dài vẫn phải renew; chưa có kết quả proxy/health/identity thì chưa cấp control cho operator.
>
> **Start/stop là operation idempotent được serialize trên agent theo runtime ID.** Agent kiểm grant còn hiệu lực lúc thực thi start, không chỉ lúc nhận request. Request trùng chỉ trả lại runtime hiện có; không tạo container thứ hai. Token/boot ID/deadline cũ bị từ chối. Khi stop/fence bắt đầu, vô hiệu hóa quyền start của runtime đó, hủy start đang queue, chặn retry/start tới muộn và dừng container nếu đã tạo. Agent restart phải reconcile trước khi nhận start; không dùng grant đã cache để tự chạy lại browser.
>
> Stop evidence phải bind đúng profile/runtime/token/worker boot ID và phát **sau** barrier start/stop cùng kiểm tra container không còn chạy. `docker inspect` thấy chưa có container mà một start cũ còn có thể thực thi thì chưa đủ bằng chứng. Sau khi proof được chấp nhận, coordinator không phát lại grant cho runtime ID cũ.
>
> **Bằng chứng hạ tầng (c):** chấp nhận xác nhận host đã bị power-off/terminate thực sự khiến process cũ không còn chạy; suspend/pause hay mất Tailscale/control-plane connection không đủ. Nếu dùng network fencing thay vì power-off, phải là biện pháp độc lập với worker, chặn mọi đường tới website/proxy và được giữ đến khi runtime cũ đã bị hủy/xác nhận dừng; không tháo fencing để host cũ resume browser. Nếu chưa chứng minh được điều kiện này thì không dùng nhánh network fencing ở Phase 1, giữ `recovery_required`. Không cần xây hệ thống auto-failover mới.
>
> S1.6 thêm khởi động lâu hơn một TTL; grant đầu tiên thiếu/trễ; start đến sau stop proof; duplicate start; agent restart giữa start/stop; host bị cô lập chỉ đường control; resume sau fencing. Bằng chứng pass phải loại được hai runtime có khả năng thao tác website cùng profile, không chỉ cho thấy đã gửi lệnh kill.

Các mốc 30/10/22/15 giây giữ là tham số thử nghiệm như v2. Không dùng thay điều kiện xác nhận dừng.

### A-02 — bổ sung/thay phần guard của `CLOUD_SYNC_DESIGN.md` §4.3 và kết thúc §5.4; sửa bảng §6

> **Idempotency là theo thao tác dữ liệu gốc.** Quarantine luôn giữ `original_operation_id`, snapshot ID, expected base và checksum của thao tác đã export. Recovery attempt có thể có ID riêng để audit nhưng phải liên kết `source_operation_id`; không tạo một thao tác dữ liệu mới chỉ vì agent không nhận ACK.
>
> Trong transaction khóa profile→lease, sau kiểm quyền và operation thuộc đúng profile/snapshot, tìm revision theo `original_operation_id` trước. Nếu đã committed, trả revision đó, reconcile metadata và tiếp tục xác nhận dừng/cleanup; không CAS lại bằng base cũ, không tạo revision hoặc conflict mới, không lùi head nếu đã có revision mới hơn. Nếu chưa committed, recovery authorization cho phép hoàn tất **cùng thao tác gốc**, cùng snapshot và expected base sau khi có stop proof. Unique operation ID của revision bảo vệ cả retry thường và retry recovery. Head khác thật sự mà operation gốc chưa commit mới thành conflict. Admin chủ động restore một bản cũ là thao tác mới, snapshot/operation mới và expected base mới, có audit rõ ràng.
>
> **Hai loại lease độc quyền:** thêm `lease_kind=runtime|maintenance`; state vẫn mô tả vòng đời lease, không dùng `import` làm state. Runtime lease có runtime ID/boot ID và guard hiện hành. Maintenance lease dùng cho `initial/import/restore/recovery`, có operation ID, mục đích, fencing token và thời hạn, không được dùng để launch browser; guard yêu cầu không có runtime chưa xác nhận dừng và profile đang được chính operation đó giữ độc quyền. Thêm lifecycle `maintenance` cho khoảng operation này đang giữ profile, gồm cả khởi tạo initial; đây là trạng thái không runnable. Recovery chỉ đổi lease cũ sang maintenance sau stop proof, trong transaction profile→lease; tăng token khi cấp quyền giữ lease mới. Token cấp quyền recovery tách khỏi token nguồn đã ghi trong snapshot gốc, không sửa nội dung/checksum/AAD của snapshot để đổi token. Mọi đường mở đều tiếp tục bị chặn trong thời gian maintenance; lease hết hạn không tự biến operation chưa resolve thành Ready.
>
> `checkpoint_operation.kind` và snapshot kind thống nhất `initial/checkpoint/close/import/restore/recovery` theo vai trò của record; recovery-attempt record phải có source operation. Với initial/import/restore không runtime, `runtime_id`/`worker_boot_id` nullable theo schema, không giả tạo runtime ID để qua guard; fencing token của lease cấp quyền thao tác vẫn bắt buộc. Commit kiểm lease phù hợp loại operation, auth, expected base, object/checksum; không áp riêng điều kiện runtime active/closing cho mọi thao tác.
>
> Profile mới giữ trạng thái không runnable cho đến khi snapshot r0 rỗng hợp lệ đã commit (`initial`); sau đó mới Ready. Quy định rõ nhánh initial: head và expected base đều `null`, revision đầu là 0; các commit sau dùng `head + 1`. Với import/restore/recovery, transaction hoàn tất operation phải đồng thời cập nhật head nếu có, đóng pending recovery, nhả maintenance lease và tính lại trạng thái. Chỉ Ready khi không deleted, không binding conflict, không lease/operation đang giữ, không runtime chưa có stop proof, không recovery/conflict cần giải quyết; và dữ liệu là initial đã commit, maintenance đã commit, final close đã commit, hoặc head cũ đã được admin chấp nhận có audit. Cleanup file quarantine đã xử lý có thể retry theo operation ID; không commit lại dữ liệu vì cleanup trễ.
>
> Worker reboot/stop proof chỉ giải quyết điều kiện **runtime đã dừng**. Nó không tự xác nhận final snapshot đã lưu. Nếu chỉ còn checkpoint cũ, tiếp tục `recovery_required` cho tới khi recovery snapshot hoàn tất hoặc admin chấp nhận mất phần sau checkpoint. Sửa dòng reboot ở §6 theo quy tắc này; không tự chuyển Ready.

Đồng bộ enum/nullability/unique constraints trong `IMPLEMENTATION_PLAN.md` §4 và bỏ đường state-machine “lỗi → nhả lease” nếu chưa thỏa stop proof/recovery. Những sửa này chỉ nối các lifecycle đã có; không cần thêm service.

### Hai sửa Minor còn lại

- **A-08 — thay `CLOUD_SYNC_DESIGN.md:403`:** “Mất worker có thể mất thay đổi sau **checkpoint cloud đã commit thành công cuối**. 10 phút là chu kỳ mục tiêu khi hệ thống khỏe, không phải cận trên khi checkpoint/upload thất bại; UI/cảnh báo hiện tuổi checkpoint thành công cuối. Quarantine chưa upload có thể mất cùng worker.”
- **A-13 — thay `README.md:22`:** “Fork nhỏ gồm P1 ghim identity/managed mode và P3 quyền file; P2 là regression test xác nhận `geoip:false` không fallback. Plugin `profilehub-sync` xử lý export/health theo contract; phần Camofox còn lại tái sử dụng.”

Đồng bộ các câu tóm tắt với đặc tả chính: `OPUS_TASK.md:16` cho M5 trước cohort import pilot; README/domain summary phân biệt dashboard private với probe public. Đây là chỉnh tài liệu, không mở thêm gate.

## 4. Spike hoặc bằng chứng còn thiếu

Đã đối chiếu: cả **10 file** trong `spike_evidence` của gói v2 giống hệt từng byte với gói vòng 1; không có kết quả chạy mới. Việc changelog nói S1a đang làm không thay một báo cáo kết quả đã giao. Không cần coi sự thiếu evidence này là lỗi kiến trúc mới.

| Spike/gate | Bằng chứng tiếp theo phải giao |
| --- | --- |
| S1.6 → Gate 1B | Giữ fault matrix v2, thêm initial grant/start kéo dài, start trùng/đến muộn sau stop proof, cô lập control khác với fencing toàn egress; test không cấp runtime thứ hai khi proof chưa hợp lệ. |
| S1.3 → Gate 1/1B | Lost ACK của close **rồi** agent restart **rồi** recovery; trả cùng revision. Initial profile r0; import/restore dưới maintenance; commit thành công nhưng cleanup/release ACK mất; checkpoint failures rồi reboot không Ready giả. |
| S1.1 / S1.2 | Fork + Linux x86_64 production host class, probe identity đúng ma trận; hai proxy thật, browser exit, fail-closed egress. Thiếu VPS/proxy/domain ghi pending; chưa dùng kết quả arm64 làm qualification x86_64. |
| S1.4 | Bridge/barrier với WS/input đang mở, auth/control epoch cũ, revoke/reconnect; inject XTEST/Unicode và xác định đúng tab/focus/hostname; không chứng minh được inject thì phải reject, không âm thầm bỏ điều kiện. |
| S1.5 / Gate 4-P1 | Benchmark và soak số slot định ship; restore backup mới/cũ sau GC, key rotation, upgrade/rollback theo bộ; RPO báo theo checkpoint thành công thực tế. |
| S1.7 / pilot | Cookie import schema và isolation; login/import cohorts riêng, close/reopen/cross-worker/24 giờ/7 ngày với tài khoản test được chỉ định. Mỗi nền tảng chưa có evidence tiếp tục Unverified. |

Không tái mở các issue đã đóng chỉ vì implement chưa tồn tại. S1/Gate dùng để kiểm hợp đồng trong code và runtime; nếu test phát hiện contract cần đổi thì chỉ review phần thay đổi đó.

## 5. Gate được phép triển khai

| Bước theo `IMPLEMENTATION_PLAN.md` §7 | Quyết định sau vòng 2 |
| --- | --- |
| Sửa hợp đồng A-01/A-02 và hai câu Minor; Gate 0; S1 | **Được làm ngay.** Dùng các đoạn sửa trên làm yêu cầu triển khai và ghi cập nhật vào CHANGES_FROM_REVIEW. |
| M1 | **Được làm ngay** phần auth/RBAC/MFA/CRUD/vault/audit/test-site độc lập. Phần schema lifecycle phải theo A-02 bổ sung trước khi migration được coi là chốt. |
| M2 / triển khai Gate 1 | **Được mở có điều kiện:** plan tích hợp A-01/A-02 bổ sung, S1.1/S1.3/S1.6 đạt các tiêu chí liên quan trên môi trường phù hợp. Không cần một vòng kiến trúc toàn bộ nữa nếu giữ nguyên các invariant này. Bản v2 chưa sửa không được dùng nguyên để code phần lõi. |
| M3 / triển khai Gate 1B | **Được phép tiếp theo**, khi Gate 1 đạt và S1.4 chứng minh đường remote/barrier khả thi. Để hoàn tất Gate 1B phải có hai worker production tương thích và hai client, chạy lại các fault cần thiết trên x86_64. |
| Thiếu proxy/VPS/domain probe | Có thể tiếp tục TEST-SITE/phần độc lập; các mục production proxy và chạy LIVE chưa mở. Đây là thiếu đầu vào thực nghiệm, không phải yêu cầu review lại kiến trúc. |
| M5 và pilot nhỏ | M5 sau M2/S1.7, trước cohort import. Pilot sau Gate 1 + 1B và quyền/vault của luồng pilot đã test; chưa cần dashboard/bulk đầy đủ. |
| M4 / M6 / Gate 4A / Gate 4-P1 | Theo dependency v2; thực hiện sau các gate tương ứng. Rollout theo đợt nhỏ chỉ sau Gate 4-P1 và qualification nền tảng đó. |
| Phase 2 | Giữ sau Phase 1. Thiết kế A-11 đã được chấp nhận nhưng review này không biến runner/scheduler/challenge thành công việc phải code ngay. |

**Mở bước triển khai không đồng nghĩa pass gate.** Nếu chọn phương án khác cho death proof, recovery/idempotency hoặc maintenance guards, nộp diff ngắn để duyệt phần ấy trước khi làm phần phụ thuộc; không cần gửi lại toàn bộ bộ tài liệu không đổi.

## 6. Điểm không kiểm được

- Không chạy script, fork, Docker/noVNC/Tailscale, proxy, database/object store hoặc chaos test; không xác nhận một gate runtime nào đã pass. Không có live platform evidence mới.
- Các kết luận A-01/A-02 là trace và mâu thuẫn suy ra từ chính plan v2, không phải sự cố đã tái hiện trên code.
- Kế thừa đối chiếu source đúng commit/package của vòng 1: plugin contexts/hooks/load failure, persistence path/write branches, GeoIP guard và OpenClaw engines. Các trích mới trong audit v2 khớp phần source đã đọc; không tái audit toàn repo hoặc giả rằng source unchanged đồng nghĩa fork tương lai đúng.
- Chưa biết performance, recovery latency, số lần operator phải xử lý `recovery_required`, độ tin cậy inject, mức giữ login từng nền tảng và capacity 50–100 runtime. Những điểm này ở đúng S1/pilot/ops gate, không được điền số ước lượng thành kết quả.
