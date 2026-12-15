# REVIEW ROUND 1 — ProfileHub / Camofox

Ngày review: **09/10/2026 (Asia/Saigon)**. Review độc lập: **Astra**; đối chiếu bổ sung và biên tập: **Codex**.

Đầu vào: `camofox_profile_tool_review.zip`, SHA-256 `0fb9fc60d2b7649792975ab544125d53a45f4a826d50f5444c68d4f917b63145`. Repo đối chiếu: `jo-inc/camofox-browser@39c82094013480b373df6600d44c7f036f58356e`; dependency đọc trực tiếp: `camoufox-js@0.11.5`.

Cách dùng: gửi file này cho Claude cùng plan gốc; yêu cầu sửa các mục A-xx và tạo `CHANGES_FROM_REVIEW.md`. Vì có sửa Gate 1/1B, gửi lại bộ plan đã sửa để review vòng 2 trước khi triển khai M2/M3. Báo cáo này không xác nhận bất kỳ gate runtime nào đã pass.

Phạm vi: brief V4, cả 8 tài liệu plan, toàn bộ script và JSON trong `spike_evidence`, cùng prompt review. Chỉ review; không chạy script đính kèm và không sửa plan gốc. Số dòng dưới đây là bản đính kèm, trừ nơi ghi rõ source upstream.

## 1. Kết luận

**PASS WITH REQUIRED CHANGES — chấp nhận hướng kiến trúc, chưa cho triển khai toàn bộ Phase 1.**

Một container theo profile đang mở, worker cloud, modular monolith và tách Phase 1/Phase 2 là hướng hợp lý cho quy mô đã nêu. Plan phân biệt khá tốt storage isolation, identity và giới hạn canvas; không lấy kết quả macOS làm bằng chứng production Linux.

Hai phần lõi chưa đủ an toàn để giao code sản phẩm: hợp đồng self-fencing còn cho phép split-brain, và state machine lease/revision/recovery tự mâu thuẫn. Ngoài ra cần sửa xác thực remote, đường kiểm proxy, persistence, rollback và backup trước gate tương ứng.

Các sửa này **đụng Gate 1/1B**, nên theo `REVIEW_PROMPT_CHATGPT.md` phải có bản plan sửa + `CHANGES_FROM_REVIEW.md` và review vòng 2 trước M2/M3. Có thể làm các spike độc lập trên TEST-SITE ngay. Việc Facebook/eBay/TikTok/Etsy chưa thử **không phải lý do đánh trượt core**, nhưng chưa cho phép gọi những nền tảng ấy là đã hỗ trợ vận hành thật.

## 2. Danh sách vấn đề

| ID | Mức | File + mục | Vấn đề | Bằng chứng | Sửa đề nghị |
| --- | --- | --- | --- | --- | --- |
| A-01 | Blocker | `CLOUD_SYNC_DESIGN.md` §5.6, dòng 193–201; `OPUS_TASK.md` dòng 61, 146 | TTL 30 / kill 22 / chờ thêm 15 giây không chứng minh runtime cũ đã chết. Reset timer theo lúc nhận ACK trễ có thể kéo dài sự sống quá lease. Deadman chỉ nhìn file heartbeat, không ràng buộc lease; pause cả container/VM dừng cả watcher, rồi browser cũ có thể gửi request ngay khi resume. Một operator vẫn có thể tạo hai runtime qua failover. | **Suy luận từ giao thức được viết**, không phải kết quả test. Plan chỉ yêu cầu kill/SIGSTOP agent, không thử ACK trễ hoặc pause cả host/container. Không có cơ chế external fencing hoặc trạng thái ngăn takeover khi không xác nhận dừng. | Deadline renewal bảo thủ, token/sequence/boot ID; heartbeat không gia hạn ngoài deadline; `recovery_required` nếu chưa chứng minh runtime cũ dừng. Phase 1 ưu tiên không tự failover khi host không xác minh được, thay vì thêm hệ thống fencing phức tạp. |
| A-02 | Blocker | `CLOUD_SYNC_DESIGN.md` §4.2–5.4, dòng 94–179; `IMPLEMENTATION_PLAN.md` dòng 166 | Giao thức commit/close/recovery chưa nhất quán: checkpoint đặt `synced` khi runtime còn sống; `sync_pending` chặn mở nhưng không được commit vì SQL chỉ nhận `active`; acquire chỉ kiểm lease `active`; orphan dùng cùng `(profile, rev)` có thể đụng revision đã commit. Mất ACK commit chưa có idempotency, retry dễ thành conflict giả. | Dòng 116 đặt `sync_state='synced'`, nhưng 126 nói chỉ khi không có runtime; 112 chỉ nhận `active` nhưng 179 chuyển `sync_pending`; 158 không bao gồm `releasing/sync_pending`; 96 unique revision và 120 ghi orphan sau rollback. `base_rev=head hiện tại` ở 175 chưa phân biệt expected base của snapshot với rebase mù quáng. | Tách object/snapshot ID với số committed revision; thêm operation ID; serialize commit; Ready chỉ sau snapshot close commit và xác nhận runtime đã dừng; quarantine là recovery durable riêng, không dựa vào lease hết hạn để chặn mở. |
| A-03 | Major | `CLOUD_SYNC_DESIGN.md` §5.5 dòng 188; `TEAM_APP_SPEC.md` §5.5 dòng 166–174; `IMPLEMENTATION_PLAN.md` §2.1 dòng 68–71 | Ticket và đóng websocket chưa định nghĩa điểm hiệu lực thu hồi trên kết nối đang mở, đường REST, input đã queue hay paste credential. Cấp control mới sau transaction trong khi WS cũ còn nhận input có thể tạo cửa sổ hai bên điều khiển. HTTPS đang là tùy chọn dù có vault và clipboard. | Plan có ý định revoke đúng, nhưng S1.4 cho cắt WS ≤2 giây mà chưa có barrier input. Dòng 69 cho phép chỉ dùng mã hóa WireGuard. Đây là **khoảng thiếu contract**, không khẳng định implementation đã hở. | Bắt buộc HTTPS/WSS; kiểm session/RBAC/lease/control epoch ở server cho mọi đường input. Barrier thu hồi cắt hoặc vô hiệu hóa đường cũ trước khi bên mới nhận control; Tailscale là lớp mạng bổ sung. |
| A-04 | Major | `CLOUD_SYNC_DESIGN.md` §3 dòng 68–74; `IMPLEMENTATION_PLAN.md` §2.1 dòng 68; R-04 dòng 383 | `ipcheck` nằm trên control plane chỉ truy cập Tailscale nhưng request qua proxy public cần endpoint proxy truy cập được. Chỉ preflight cũng chưa thực hiện policy dừng khi static exit IP đổi giữa phiên. Fail-closed hiện dựa vào cấu hình proxy và test đơn lẻ, chưa có ranh giới egress thực thi cho IPv4/IPv6/DNS/WebRTC. | Mâu thuẫn địa chỉ/routing ngay trong plan; **suy luận** proxy người dùng không phải node trong tailnet. Spike dead-proxy chứng minh một navigation thất bại, không chứng minh mọi đường egress đều qua proxy. | Endpoint probe Internet tách biệt, không mang API/secret control plane; network policy runtime chỉ đi proxy được bind; WebRTC chặn mặc định; định nghĩa chu kỳ kiểm exit và hành vi khi lỗi. |
| A-05 | Major | `CLOUD_SYNC_DESIGN.md` §2.2, §8 dòng 37–39, 231; `OPUS_TASK.md` S1.1 dòng 55; `spike_evidence/probe.js` dòng 13–23 | Gate yêu cầu đo “mọi trường Ghim” bằng probe hiện không đo được fonts, audio, geolocation, WebGL2/capabilities và nhiều trường khác. Ghim input config bị lẫn với giữ output quan sát. `history.length`/window geometry có thể đổi hợp lệ theo thao tác; hai profile khác UA/screen/hc/WebGL không đồng nghĩa identity duy nhất ở quy mô hàng nghìn. | JSON có 17 giá trị ổn định, canvas khác; `audioSum='not_measured_xray'`; probe chỉ đọc WebGL vendor/renderer. `camoufox-js@0.11.5/dist/utils.js:521–528` còn lấy `webgl.enable-webgl2` ngoài `camou_config`. | Ma trận riêng: input đã lưu, output đo được trong điều kiện chuẩn, output chưa kiểm, output không cam kết. Mở rộng probe và pin/validate launch preferences liên quan; không mở rộng cam kết từ 17 trường lên toàn bộ fingerprint. |
| A-06 | Major | `IMPLEMENTATION_PLAN.md` §3.2 dòng 100–105; `CLOUD_SYNC_DESIGN.md` §5.3 dòng 165–169 | P3 không phủ nhánh Playwright tự ghi file; restore root path khác layout hash. Quan trọng hơn, sync plugin không đọc được `ctx.persistenceStorageStateOptions` do persistence plugin đặt trên context riêng; IndexedDB có thể bị bỏ âm thầm. Startup chưa fail-closed nếu plugin sync không load. | **Đối chiếu source:** `lib/persistence.js:60–85`; persistence hook dòng 109–118; `lib/plugins.js:194–205` tạo `Object.create(ctx)` riêng mỗi plugin, `:131–133` chạy hook song song, `:211–213` log lỗi load rồi tiếp tục. `plugins/persistence/index.js:62` ghi option lên context riêng. | Config IndexedDB explicit chung; một owner restore; health xác nhận required capabilities; không dựa thứ tự hook; file0600/dir0700/umask077 cho mọi nhánh. |
| A-07 | Major | `CLOUD_SYNC_DESIGN.md` §2.4 dòng 53–60, §4.1 dòng 81–83; `IMPLEMENTATION_PLAN.md` R-05 dòng 384 | Khẳng định storageState là JSON nên tương thích hai chiều khi nâng/hạ engine không có cơ sở. Copy mọi config rồi chỉ thay version UA cũng chưa chứng minh schema/property còn hợp lệ. Fallback full profile được nêu nhưng chưa có quyết định tối thiểu về snapshot khi đóng, migration và gate. | Câu khẳng định trực tiếp ở dòng 60; **suy luận kỹ thuật** JSON là định dạng, không phải bảo đảm semantic compatibility hoặc phiên server còn hợp lệ. Plan đã có R-05 nhưng không có acceptance riêng của fallback. | Rollback gắn image + identity + snapshot tương thích đã kiểm, giữ revision trước migration; nền tảng cần full profile đi ADR/spike riêng và chỉ backup thư mục sau khi browser dừng. Không đổi engine âm thầm. |
| A-08 | Major | `CLOUD_SYNC_DESIGN.md` §7 dòng 222–225 | Giữ DB backup 8 tuần nhưng session retention chủ yếu 30 ngày; GC có thể xóa object mà dump DB còn tham chiếu. Chưa có manifest nối DB, object và key version; restore drill một lần ngay sau backup không bắt lỗi này. | **Suy luận từ các retention đã viết.** Không có quy tắc pin object theo DB backup hoặc checkpoint manifest. | Bộ backup nhất quán với manifest, object/key version cần thiết và GC bảo vệ cho đến khi mọi backup tham chiếu hết hạn; nêu RPO/RTO và restore backup cũ sau GC. |
| A-09 | Major | `IMPLEMENTATION_PLAN.md` data model dòng 157, 162; `TEAM_APP_SPEC.md` dòng 77, 97, 103, 127; `CLOUD_SYNC_DESIGN.md` §4.2 | Vault có mã hóa và quyền cơ bản nhưng hợp đồng tự mâu thuẫn: secret “không trả plaintext qua API” trong khi UI cần copy password; `secret.kind` thiếu account password/recovery. Dán vào remote chưa ràng buộc holder/epoch/destination; CSV preview và clipboard có thể làm lộ secret dù log không chứa. Envelope snapshot chưa chỉ rõ metadata giải mã/key version. | Trích các dòng nêu trên. Đây là thiếu đặc tả, chưa phải bằng chứng rò rỉ. | Tách API secret tổng quát với endpoint reveal/TOTP/inject có quyền và audit; import mask, không cache/log; inject cần control hợp lệ; schema envelope và key version cụ thể, default MFA cho admin/vault. |
| A-10 | Major | `OPUS_TASK.md` §2, §3, §4 dòng 45, 130–146; `IMPLEMENTATION_PLAN.md` §7 dòng 318–324; `PLATFORM_COMPATIBILITY.md` §0 | Thứ tự gate mâu thuẫn: chưa code khi S1.1–1.3 chưa có kết quả nhưng vẫn cho M1 khi S1.1 fail; Gate 4 của Phase 1 bao gồm DST/challenge loop/job timeout của Phase 2; fallback “một operator” khi fencing fail vẫn không giải split-brain. Pilot sau 1B hoặc sau 4A chưa thống nhất. | Các dòng nêu trên là mâu thuẫn văn bản, không phải thiếu runtime evidence. | Một bảng dependency duy nhất; Gate 4-P1 chỉ tiêu Phase 1, Gate 4-P2 thêm automation; pilot test sớm sau gate safety tương ứng, bulk production sau qualification. |
| A-11 | Major (Phase 2) | `IMPLEMENTATION_PLAN.md` §5.2 dòng 253–257, §6 dòng 287–295 | Runner gọi thẳng Camofox với key toàn container sẽ khó enforce control epoch/capability ở mỗi lệnh. Node permission không tự biến toàn REST Camofox thành SDK giới hạn. `reconcile=false` có thể chỉ là chưa quan sát thấy side-effect; câu “at-most-once” không đúng nếu retry khi kết quả chưa chắc. | **Suy luận kiến trúc** từ “chỉ thấy cổng API container tương ứng”; upstream key là global auth, không biết holder/epoch. Dòng 292 cho retry sau false và 295 hứa at-most-once. | Agent broker cho runner với token job/profile/lease/epoch và allowlist; reconcile ba trạng thái confirmed_done / confirmed_not_done / unknown; không hứa exactly-once/at-most-once chung. Không kéo runner lên Phase 1. |
| A-12 | Minor | `REPO_AUDIT.md` dòng 59, 214; `OPUS_TASK.md` dòng 23; `IMPLEMENTATION_PLAN.md` dòng 137 | Đổi từ Node25 sang Node22 không giải được devdependency OpenClaw yêu cầu Node≥24.16<25 hoặc ≥26.1. Runtime Node22 production khác môi trường full unit test. | `package-lock.json:6964–7043` tại commit đã pin ghi engine OpenClaw nói trên. Audit tự trích cùng range nhưng kết luận “dùng Node22”. | Tách runtime Node22 với CI đầy đủ dùng Node được dev tree hỗ trợ; pin patch version/toolchain và chạy unit tests trước cập nhật, không gọi Node22 full npm ci đã verified. |
| A-13 | Minor | `IMPLEMENTATION_PLAN.md` §3.2 dòng 99; `REPO_AUDIT.md` §1.1 dòng 25 | P2 được ghi như patch cần thiết dù upstream đã throw khi `geoip:false`; ngày commit trong audit lệch metadata commit UTC được đối chiếu. | `server.js:1110–1123`: `if (!baseOptions.geoip || !isCamoufoxGeoipError(err)) throw err`. Metadata commit cho thấy 2026-10-05 UTC, audit ghi 2026-10-04. | P2 chuyển thành invariant/regression test nếu không có lý do sửa khác; sửa ngày và trích nguồn. Giữ fork tối thiểu, không cố đạt số patch/dòng dự kiến. |
| A-14 | Minor | `TEAM_APP_SPEC.md` §3; `IMPLEMENTATION_PLAN.md` R-18; §8 | `can_export_session` chỉ chặn đường export chính thức, không bảo đảm người được điều khiển browser không lấy dữ liệu qua trang/devtools. `identity_hash` chứa seeds chặn duplicate cấu hình nhưng không bảo đảm profile nhìn khác ở các trường phổ biến. | **Suy luận về ranh giới quyền và entropy**; không nói API hiện đã bị vượt. Số đo 1–8 instance cũng chưa đủ xác nhận 50–100 runtime toàn fleet. | Viết đúng phạm vi RBAC/identity uniqueness. Giữ quota thấp từ benchmark, tăng dần qua soak test; không mua số worker theo RSS macOS hoặc phép nhân giả định. |
| A-15 | Minor | `CHALLENGE_HANDLING.md` §1 dòng 22–30; `TEAM_APP_SPEC.md` dòng 50–54; brief §4A dòng 144 | Manual-first phù hợp Phase 1, nhưng câu “theo brief” dễ biến quyết định người lập plan không tích hợp resolver thành quyết định người dùng đã cấm vĩnh viễn. | Brief cho phép đánh giá resolver có hỗ trợ thực tế **hoặc** operator; các thông tin người dùng chốt thêm chưa xác nhận lệnh cấm toàn bộ. | Ghi “Phase 1 chọn manual; không tích hợp dịch vụ bên thứ ba trong scope hiện tại. Phase 2 nếu có nhu cầu thì quyết định capability/evidence/scope riêng”. Không cần xây solver hay thiết kế bypass để pass core. |

Các điểm không cần đổi hướng: mỗi profile mở một process/container là hợp lý; proxy simple một-một và tắt GeoIP khi pin identity là đúng; không coi context là fingerprint riêng; storageState-first có thể chấp nhận với điều kiện qualification; Tailscale phù hợp tool nội bộ; CAPTCHA manual là lựa chọn hợp lệ theo nhánh “hoặc chuyển operator” của brief §4A. Không cần SaaS, Kubernetes, cloud phone hay workflow builder để sửa các vấn đề trên.

## 3. Nội dung thay thế viết sẵn

### A-01 — thay `CLOUD_SYNC_DESIGN.md` §5.6 bằng

**Stale runtime và điều kiện cấp lease mới**

Fencing token ở DB chỉ ngăn ghi cloud; website bên ngoài không kiểm token nên chưa ngăn browser cũ tiếp tục chạy. Các mốc TTL 30 giây, renew 10 giây và self-fence 22 giây là tham số ban đầu cần đo, không phải bằng chứng dừng chắc chắn.

Mỗi renewal có `runtime_id`, `fencing_token`, `worker_boot_id`, `renew_sequence`. Chỉ một renewal đang bay trên mỗi runtime; DB chỉ renew token hiện hành chưa hết hạn, không hồi sinh lease cũ. Agent đo mốc từ **lúc gửi** request renewal bằng đồng hồ phù hợp có xét suspend; ACK chỉ được chấp nhận nếu cùng token/sequence và chưa quá deadline bảo thủ. ACK trễ không tạo thêm 22 giây kể từ lúc nhận. Khi deadline hết hoặc renewal bị từ chối, đóng mọi input, kill toàn cây container, đánh dấu runtime fenced; ACK đến sau không được hồi sinh nó.

Deadman nhận deadline/sequence được agent xác nhận từ lease, không chỉ nhận tín hiệu “agent vẫn sống”. Agent không gia hạn heartbeat/deadline khi lease chưa được xác nhận. Watcher phải xử lý heartbeat mất, stale, token khác hoặc deadline hết theo fail-closed. Entrypoint không được tự khởi động lại browser đã bị fenced; mọi restart cần lệnh start hợp lệ mới từ coordinator. Chỉ file mtime và timer cùng container không được coi là bảo vệ khỏi pause cả container/VM.

**Mặc định Phase 1:** khi lease hết hạn, profile vào `recovery_required`. Không cấp runtime mới chỉ vì đã qua `expires_at + 15s`. Chỉ mở lại sau khi có xác nhận runtime cũ đã dừng và không thể tự resume: agent/host đã kill container và kiểm nó không còn chạy trong boot hiện tại, hoặc hạ tầng đã xác nhận host cũ tắt/fenced. Host không liên lạc được thì giữ profile khóa, admin xử lý; không có nút force-unlock bỏ qua bằng chứng. Khoảng chờ 15 giây là lớp bổ sung sau điều kiện này. Nếu sau này cần tự failover trong partition phải thêm external fencing đã kiểm chứng; không coi đó là điều kiện bắt buộc để ship bản nội bộ ban đầu.

S1.6 thử riêng: network partition; mất request renewal; mất ACK; ACK trễ/đảo thứ tự; kill/SIGSTOP agent; pause toàn container; suspend/resume hoặc mô phỏng host restart; coordinator/DB restart. Test site ghi runtime ID và thời điểm request. Không được có hai runtime cùng hoạt động cho một profile; request đã tới website trước fencing có thể hoàn tất sau đó và cần reconcile trong Phase 2.

Sửa đồng bộ `OPUS_TASK.md` §4: nếu fencing fail chỉ được tiếp tục test cô lập **không failover, không mở runtime thứ hai**, không tuyên bố “một operator” là phương án vận hành an toàn.

### A-02 — thay `CLOUD_SYNC_DESIGN.md` §4.2–4.4 và §5.4 bằng

**Snapshot, revision và commit**

Mỗi lần xuất có `snapshot_id` UUID và `operation_id` idempotent riêng, gắn cố định với `profile_id`, `runtime_id`, token, `expected_base_rev`, thời điểm export và loại checkpoint. Object bất biến được đặt theo snapshot ID; số `rev` chỉ cấp khi commit thành công. Object/orphan chưa commit không chiếm `(profile_id, rev)` của lịch sử đã commit.

Envelope có `format_version`, thuật toán AES-256-GCM, nonce, tag, wrapped data key, wrapping key version và checksum ciphertext. AAD gắn workspace/profile/snapshot/identity version để phát hiện gán nhầm. Data key ngẫu nhiên theo snapshot; mọi metadata cần giải mã đi cùng manifest/DB và backup. HEAD/ETag không tự chứng minh SHA-256: dùng checksum do object store hỗ trợ đã kiểm, hoặc đọc lại bytes.

Mỗi profile chỉ có một pipeline checkpoint. Chụp snapshot lấy `expected_base_rev` từ commit đã được runtime xác nhận, không đổi base của snapshot cũ sang head mới chỉ để retry thành công. Trong một transaction khóa theo thứ tự cố định profile rồi lease: kiểm operation đã commit; nếu có thì trả kết quả cũ; nếu chưa thì kiểm token/state/expiry, runtime, expected base, checksum/object tồn tại và cấp `head+1`. Mọi acquire/release/restore/import dùng cùng thứ tự khóa. Retry sau mất ACK trả cùng revision. Token cũ hoặc base thật sự xung đột tạo orphan record theo snapshot ID, không ghi đè head.

Checkpoint khi runtime còn sống cập nhật head, `last_checkpoint_at/rev`, nhưng UI vẫn là `live_unsynced` sau checkpoint theo nghĩa runtime đang hoạt động; không hứa theo dõi chính xác mọi thay đổi browser. `Ready/synced` yêu cầu đồng thời: không runtime active/starting/closing/unknown, không pending recovery, final snapshot đã commit hoặc admin đã xác nhận dùng head cũ. Backend kiểm điều kiện này; không chỉ tắt nút trên UI.

**Đóng và phục hồi**

Close có operation ID. Đóng input theo barrier control, serialize với checkpoint khác, export final snapshot, mã hóa và lưu trạng thái tiến độ. Chỉ nhả lease/hiện Ready sau commit và xác nhận browser/container dừng. Nếu upload/commit chưa hoàn tất thì đóng browser có kiểm soát sau khi đã lưu bản mã hóa bền vững ở quarantine, giữ profile `recovery_required/sync_error`; không giữ browser sống vô hạn và không dựa vào một lease TTL để giữ khóa dữ liệu.

Quarantine có manifest gồm snapshot/operation/profile/runtime IDs, expected base, token cũ, checksum, envelope/key version, identity, kích thước và phase đã hoàn tất; chmod0600, directory0700, có giới hạn dung lượng/cảnh báo. Agent restart và coordinator reconcile trạng thái theo manifest. Khi runtime cũ chắc chắn dừng, retry commit dùng recovery operation do coordinator cấp, vẫn CAS trên expected base và idempotent; không giả mạo token active cũ. Head đã đổi thì giữ orphan và yêu cầu admin quyết định.

Admin có thể retry, chọn restore thành **revision mới**, hoặc chấp nhận mất phần chưa lưu và mở từ head cũ; mọi lựa chọn có audit. Nếu worker/quarantine mất trước khi upload thành công, nêu rõ mất thay đổi sau checkpoint, không báo final close đã sync. Acquire phải chặn mọi runtime chưa xác nhận dừng và mọi `recovery_required/conflict/sync_error` cần xử lý, kể cả lease cũ hết hạn hay ở trạng thái khác `active`. Profile phục hồi từ trash có account/proxy đã gắn nơi khác phải ở `binding_conflict`, không runnable dù snapshot đã synced; phiên cũ vẫn có thể chứa login account ấy. Không chỉ cảnh báo UI rồi cho mở.

### A-03 — thay đoạn truy cập ở `IMPLEMENTATION_PLAN.md` §2.1 và handoff/offboarding tương ứng bằng

Dashboard dùng **HTTPS và WSS bắt buộc từ Phase 1**, qua Tailscale Serve/certificate hoặc CA nội bộ được máy nhân sự tin cậy. Không cần domain public, không public dashboard. WireGuard/Tailscale mã hóa đường mạng nhưng không thay browser secure context hay xác thực ứng dụng. Session cookie `Secure`, `HttpOnly`, SameSite phù hợp; có CSRF protection cho mutation, WS Origin validation, thời hạn idle/absolute và rate limit login/reveal. Không tắt TLS verification.

Mọi route điều khiển, checkpoint/close, paste credential, ảnh preview, download/export đều kiểm quyền tương ứng phía backend. Remote ticket sống ngắn, dùng một lần, bind operator session/client/profile/runtime/fencing token/control epoch và scope; không chứa secret và không ghi vào access log. Ticket hết hạn chỉ chặn handshake mới; active socket còn phải chịu revoke/epoch/lease checks.

Handoff có trạng thái `switching`: gateway ngừng nhận input cũ, agent vô hiệu hóa kết nối/queue cũ và xác nhận barrier; sau đó mới công bố control mới và cấp remote ticket mới. Không cấp B control trong khi A còn có đường input hợp lệ. Input tới trước barrier có thể đã áp dụng, nhưng sau barrier mọi input epoch cũ bị loại. Nếu không xác nhận barrier, đóng kết nối và giữ control unassigned, không fail-open. Paste/inject và REST điều khiển cùng chịu runtime/control epoch. Reveal mật khẩu hoặc xem mã TOTP kiểm session, auth epoch và quyền vault, không bắt buộc profile phải đang mở hay người xem đang giữ control. Chụp màn hình chỉ xem vẫn kiểm quyền, nhưng không được có kênh input.

Offboarding transaction vô hiệu hóa login sessions/tokens, tăng auth epoch và thu hồi control; gateway cắt socket đang mở hoặc vô hiệu hóa ngay đường input, mục tiêu thời gian cắt transport ≤2 giây. Reconnect bằng tab/ticket cũ thất bại. Thu hồi Tailscale chạy kèm nhưng lỗi Tailscale không trì hoãn thu hồi ở ứng dụng. Profile thuộc workspace; runtime có thể giữ chạy dưới control unassigned theo policy idle. Phase 2 giữ chính sách job hệ thống tiếp tục chỉ nếu đó là policy workspace được chốt, với quyền job được xác định rõ.

### A-04 — thay `CLOUD_SYNC_DESIGN.md` §3 bằng

Mỗi profile bind một ProxyReference và một credential. Runtime không dùng backconnect random session hoặc pool nhiều port. Provider sticky vẫn có thể đổi IP; binding proxy không đồng nghĩa IP bất biến.

`ipcheck` là endpoint HTTPS tối giản mà **proxy Internet truy cập được**, tách khỏi dashboard/API/control plane chỉ ở tailnet. Có thể dùng một probe service riêng do mình kiểm soát hoặc dịch vụ được chọn trong spike; không gửi cookies đăng nhập, credential, tên profile hay dữ liệu tài khoản tới probe. Endpoint trả source IP tại socket; không tin `X-Forwarded-For` từ client. Nếu sau reverse proxy, chỉ tin header từ đúng hop đã cấu hình. Request có nonce để tránh cache. Country/ASN lấy từ nguồn dữ liệu được pin và ghi ngày, không suy ra từ timezone browser.

Preflight proxy và browser probe dùng cùng ProxyReference. Probe trong chính context xác nhận source IP, UA navigation/fetch, Accept-Language; JavaScript probe riêng đo timezone/locale. Chỉ sau khi đạt mới cấp remote control và cho mở trang tài khoản. Agent control traffic tách khỏi browser egress. Network policy container chặn đi Internet trực tiếp, private/tailnet/metadata endpoints không cần thiết, UDP/IPv6 không được hỗ trợ; chỉ cho đường tới proxy đã bind và DNS tối thiểu đã xác minh. Nếu SOCKS5 auth/DNS của loại proxy thực tế không hỗ trợ thì đánh dấu unsupported, không tự chuyển direct.

WebRTC chặn mặc định ở Phase 1. Chỉ bật nếu có nhu cầu và S1.2 chứng minh không lộ địa chỉ host qua mọi candidate liên quan. Static-IP profile kiểm exit định kỳ, mặc định 60 giây, và trước thao tác nhạy cảm do hệ thống khởi tạo. Lệch IP hoặc không kiểm được thì ngừng input/automation, dừng runtime theo policy và báo `error_proxy`; không thử proxy khác. Với country/sticky, ghi thay đổi và hành vi cảnh báo/dừng được cấu hình rõ. Việc kiểm định kỳ không bảo đảm phát hiện thay đổi tức thì; báo đúng giới hạn đó.

### A-05 — thay `CLOUD_SYNC_DESIGN.md` §2.2 và tiêu chí identity §8.1 bằng

Identity gồm hai lớp: **cấu hình đầu vào bất biến** và **thuộc tính browser quan sát được trong điều kiện kiểm chuẩn**. Checksum file chỉ chứng minh đọc đúng cấu hình, không thay probe browser.

| Lớp | Quy tắc / bằng chứng |
| --- | --- |
| Input được pin | Lưu canonical camou_config, target OS, locale/timezone/geolocation, cặp WebGL, image/build và các Firefox launch preferences ảnh hưởng identity. Bỏ đường dẫn/runtime IP; regenerate chúng theo policy. Validate schema và kiểm output launch options thực tế trước mỗi engine upgrade. |
| Observed baseline đã có bằng chứng đính kèm | 17 trường trong pinned-results ổn định qua 3 launch ở macOS, cấp thư viện, một identity. Chưa suy ra Linux/server/cross-worker. |
| Observed baseline phải kiểm ở S1.1 | UA navigation/fetch/navigator, Accept-Language/languages, platform/oscpu/hardware concurrency, timezone, screen/DPR/geometry ban đầu, maxTouchPoints/history ban đầu, WebGL1/2 availability/vendor/renderer/parameter/extension hash, geolocation với permission chuẩn, font availability và audio khi đo được. Mỗi trường ghi getter, điều kiện đo, kỳ vọng, kết quả và giới hạn. |
| Không cam kết | Canvas hash và render output phụ thuộc engine/hardware đã nêu; fields không đo được giữ Unverified. Geometry/history được so ở trang probe mới, không buộc bất biến khi người dùng resize/navigate. |

Gate so ít nhất 3 lần restart qua fork server trên production Linux x86_64 và ít nhất hai worker tương thích, rồi handoff hai máy operator. Hai profile test chọn cấu hình có khác biệt quan sát được để chứng minh binding riêng; không yêu cầu mỗi profile trong hàng nghìn profile có UA/screen/WebGL độc nhất. Unique identity_hash chỉ chống clone cấu hình do lỗi. Nếu một trường dự định cam kết không ổn định, báo nguyên nhân, giới hạn target OS hoặc thu hẹp contract có review trước khi pass; không xóa âm thầm khỏi báo cáo.

`webgl_config` và toàn bộ `camou_config` có khả năng bảo toàn cấu hình theo source 0.11.5, nhưng vẫn phải kiểm WebGL2 preference và output; không coi vendor/renderer là toàn bộ WebGL. Cặp đã pin lấy row xác định theo DB/build, chưa thấy bằng chứng random lại cặp đó. Cùng image digest chưa đủ mô tả CPU architecture/GPU/driver/render backend của host; pool production chỉ nhận host class đã qualified. Remote client resize mặc định scale màn hình hiển thị, không tự đổi viewport/identity profile. `timezone != timezone operator` chỉ là cách chọn fixture test để phát hiện phụ thuộc client; không cấm operator và profile tình cờ cùng timezone khi vận hành.

### A-06 — thay P3 và contract plugin ở `IMPLEMENTATION_PLAN.md` §3.2 bằng

**P3/persistence:** entrypoint đặt `umask 077` trước mọi process. Tất cả state/upload/trace/temp directories chứa phiên là tmpfs riêng, mode0700; snapshot/meta/temp files mode0600. P3 phủ cả nhánh được cung cấp storageState và nhánh tự gọi Playwright: lấy state không `path`, ghi file tạm0600 rồi rename atomic, hoặc chứng minh cơ chế khác tạo file0600 ngay từ đầu. Không chỉ chmod sau khi file đã có một khoảng thời gian world-readable. Test lần tạo mới, thay file và checkpoint qua mọi hook.

**Plugin `profilehub-sync`:** một profile/userId duy nhất, reject userId khác. Chọn một đường restore trước `newContext`: agent đưa cloud state vào chính path hash do `getUserPersistencePaths(profileDir, profileId)` tạo, rồi để persistence hook nạp; hoặc plugin riêng inject state và tắt đường restore trùng. S1.3 ghi rõ lựa chọn, thứ tự plugin và expected state checksum, không để hai hook ghi đè `contextOptions.storageState` của nhau.

Export lấy snapshot đúng context qua `storageState` với IndexedDB flag đã pin cho profile và truyền explicit qua shared config/schema; không đọc option từ context riêng của plugin khác. Các mutating hook chạy song song nên không dựa thứ tự đăng ký để thắng ghi đè. `/ph/health` phải xác nhận plugin/version/schema/IndexedDB capability, single-user binding và restore checksum; thiếu required plugin/capability thì start thất bại, không cấp control.

Export trả snapshot ID/checksum và phát hook lưu **chính snapshot đó** vào local persistence path để recovery của Camofox không nạp một bản cũ hơn cloud checkpoint. Có serialization để export không đua với destroy/reset/import. Không có API import storageState vào context đang mở ở Phase 1. Import cookie/state chỉ khi profile đóng, dưới exclusive lifecycle/permission, commit revision mới rồi restore khi mở lần kế tiếp; mọi import vào profile đang running/closing/recovery bị từ chối. Routes sync chỉ agent được gọi; operator không nhận Camofox master key.

P1 phải fail-closed khi identity file thiếu/lỗi trong managed mode, không chỉ khi file tồn tại nhưng JSON lỗi. `geoip:false` là invariant đã được upstream helper tôn trọng; P2 chỉ cần regression test nếu không có thay đổi khác được chứng minh cần thiết.

### A-07 — thay `CLOUD_SYNC_DESIGN.md` §2.4 và bổ sung cuối §4.1 bằng

Upgrade là migration bộ `(image digest, engine/dependency versions, identity version, snapshot format/options)`. Cấu hình cũ phải được validate với schema mới; không mặc định chỉ sửa chuỗi Firefox version là đủ. Smoke/canary kiểm cả identity, restore session, IndexedDB nếu dùng, API và remote. Mọi thay đổi trường được lập diff, audit; engine compatibility chưa được chứng minh thì không thêm vào allowlist.

Trước migration giữ một revision trước nâng cấp cùng image/identity cũ. Rollback mặc định dùng bộ cũ đã kiểm; thay đổi sau migration có thể mất và phải báo/được quyết định. Chỉ dùng snapshot do engine mới xuất cho engine cũ nếu chính cặp phiên bản và loại storage đó đã vượt bài test đọc hai chiều. JSON không phải bảo đảm tương thích engine hoặc hiệu lực phiên website. Không hứa rollback khôi phục được token mà website đã thu hồi/rotate.

storageState-first là quyết định có điều kiện. S1.3 chứng minh engine lưu được dữ liệu được hỗ trợ trên TEST-SITE; pilot nền tảng kiểm đủ login/close/reopen/cross-worker/24 giờ/7 ngày. Nếu một nền tảng cần trạng thái ngoài snapshot, ghi rõ thiếu thành phần nào; thử IndexedDB khi phù hợp. Nếu vẫn fail, nền tảng ấy chưa qualified nhưng core độc lập có thể tiếp tục.

Fallback persistent context cần ADR/review riêng trước triển khai: xác minh API thực tế của camoufox-js/Playwright đã pin; mỗi runtime một thư mục profile riêng; chỉ chụp full-directory snapshot **sau khi browser dừng sạch**, không sync live directory; lease/fencing, mã hóa/revision, binding image/OS/architecture và migration/rollback vẫn áp dụng. Crash recovery không được gọi clean-close snapshot. Chạy spike retention/cross-worker/upgrade cho fallback trước quyết định chuyển adapter; không tự bỏ server Camofox hoặc xây hai hệ thống production cùng lúc.

### A-08 — thay `CLOUD_SYNC_DESIGN.md` §7 bằng

Backup gồm một DB dump nhất quán, bản copy/version của mọi object được dump tham chiếu và khóa/key versions tương ứng. Mỗi bộ backup có manifest được kiểm checksum, thời điểm bắt đầu/kết thúc, DB snapshot ID và danh sách object/key cần restore. Có thể pin object trước dump rồi copy async, nhưng không đánh dấu bộ backup usable cho đến khi manifest đầy đủ và xác minh được.

GC không xóa object đang là head, base của runtime/job, recovery/quarantine đang xử lý, revision trước migration được giữ, hoặc được bất kỳ backup chưa hết retention tham chiếu. Retention 14 ngày + 8 tuần cho DB phải đi cùng retention object/key của các bộ đó; quy tắc session 10 revision/30 ngày không được ghi đè quy tắc backup.

Master key có ít nhất hai bản offline kiểm được; key rotation có version và không hủy key cũ trước khi hết mọi dữ liệu/backup tham chiếu. Một bucket khác chưa đủ chống xóa nhầm nếu dùng cùng quyền delete; backup sử dụng credential/policy tách biệt phù hợp deployment.

Mục tiêu ban đầu phải ghi rõ: mất worker có thể mất thay đổi sau checkpoint cuối; mất toàn control plane dùng backup hằng ngày có RPO tối đa mục tiêu 24 giờ khi backup thành công. RTO đặt sau restore drill, không bịa số. Nếu mức mất dữ liệu này không chấp nhận được thì thêm PITR/backup thường xuyên trước rollout, không coi là yêu cầu mua sẵn.

Gate 4-P1 restore trong môi trường sạch bộ mới nhất và ít nhất một bộ cũ sau khi đã chạy GC mô phỏng retention; xác minh DB+object+key, restore revision đúng, identity đúng và trường hợp khóa thiếu/sai. Snapshot ở quarantine chưa upload không được tính là đã backup lên cloud.

### A-09 — thay contract vault ở `IMPLEMENTATION_PLAN.md` §4 và bổ sung `TEAM_APP_SPEC.md` §3 bằng

`secret.kind` gồm `proxy_password`, `account_password`, `account_totp_seed`, `account_recovery`, `operator_totp_seed`, `script_secret`. Mỗi secret có envelope version/nonce/tag/wrapped DEK/key version, AAD theo workspace/secret ID/kind, owner reference và rotation metadata. Master key không vào DB/worker; worker chỉ nhận secret tối thiểu cần cho runtime được phép. Không dùng note tự do làm chỗ chứa mật khẩu.

API secret tổng quát không reveal plaintext. Endpoint nghiệp vụ `reveal-password`, `current-totp`, `inject-credential` là ngoại lệ rõ ràng: yêu cầu login còn hiệu lực, quyền `can_view_credentials` trên đúng profile, rate limit, `Cache-Control: no-store`, audit actor/client/profile/account/action/result mà không ghi giá trị. TOTP seed không trả về UI; chỉ trả mã hiện tại. Reveal password được hiểu là operator có thể giữ bản đã xem, revoke không thu hồi bản copy đó.

Inject credential yêu cầu thêm quyền control hiện hành với runtime/fencing token/control epoch; người dùng xác nhận đang focus đúng trường trên remote và thấy hostname đích. Request hết epoch/revoke trước inject bị từ chối; không tự tìm/dán sau khi navigation đổi đích. Ưu tiên dán qua kênh remote trực tiếp được kiểm quyền, không tự đưa secret vào OS clipboard. Nếu người dùng chủ động Copy, thông báo đó là clipboard cục bộ; không hứa xóa sạch clipboard history. Không log, record request body, trace hay screenshot các luồng reveal/import/inject.

CSV account import có quyền admin, giới hạn dung lượng/schema; preview mask mật khẩu/seed; staging được mã hóa hoặc xử lý bộ nhớ giới hạn, có expiry và cleanup cả khi job fail. Dữ liệu secret không nằm trong localStorage, URL, analytics hoặc error report. Default yêu cầu MFA cho admin và người có quyền vault khi rollout; recovery/admin reset được audit. Gate 4A kiểm trực tiếp API với quyền thiếu, profile khác, session đã revoke và epoch stale, không chỉ kiểm nút ẩn trên UI.

### A-10 — thay bảng thứ tự triển khai trong `OPUS_TASK.md` bằng

| Bước | Được làm / điều kiện |
| --- | --- |
| Review sửa lõi | Đóng A-01/A-02 và các contract liên quan, nộp CHANGES_FROM_REVIEW; review vòng 2 trước M2/M3. |
| S1 prototype | Làm ngay TEST-SITE, dữ liệu giả, fork nhỏ để kiểm giả thuyết; arm64 là môi trường phát triển, không qualify production x86_64. Không gọi spike code là sản phẩm đã pass. |
| M1 độc lập | Auth/RBAC/schema/CRUD/audit/test-site và UI tối thiểu được thiết kế sau khi hợp đồng liên quan đã sửa; không cho dùng tài khoản thật để “test sớm” khi gate safety chưa đạt. |
| M2 / Gate 1 | Sau review lõi và S1.1–1.3/S1.6 trên môi trường phù hợp; làm lifecycle/sync/lease. Thiếu proxy thật thì chỉ pass mục TEST-SITE, các mục proxy production còn blocked. |
| M3 / Gate 1B | Sau Gate 1; chứng minh two-worker/two-client, revoke active input, stale token, upload/commit recovery. |
| Pilot nhỏ | Sau Gate 1/1B và quyền/secret tối thiểu của luồng pilot đã qua test; 2–3 tài khoản test được chỉ định, import Hidemium riêng. Không cần chờ dashboard/bulk hoàn chỉnh để phát hiện storage incompatibility. |
| M4–M6 / Gate 4A / Gate 4-P1 | Product/team/vault/backup/upgrade/chaos của Phase 1. Tài khoản nền tảng chưa cấp vẫn Unverified, không cản core test-site acceptance. Rollout nền tảng nào chỉ sau qualification của nền tảng ấy. |
| Phase 2 | Gate 2/3/1A và Gate 4-P2 bổ sung runner, scheduler/DST, side-effect timeout/reconcile, challenge budget/cancel/resume. Không đưa các tiêu chí này thành dependency bắt buộc để hoàn tất Phase 1. |

Gate fail dừng phần phụ thuộc, tiếp tục đúng phần độc lập trong bảng này. Fencing fail không được mở failover production, kể cả chỉ một operator. Chưa có kết quả spike là gate chưa chạy; lỗi thiết kế A-xx phải sửa bằng plan/code thích hợp, không được đổi tên thành “rủi ro đã chấp nhận” để pass.

### A-11 — thay đoạn runner security và retry/reconcile của `IMPLEMENTATION_PLAN.md` §5.2/§6 bằng

Phase 2 runner không nhận Camofox bearer key toàn container và không gọi API browser trực tiếp. Agent broker cấp token ngắn hạn bind job/script version/profile/runtime/fencing token/control epoch và allowlist capability. Mỗi lệnh kiểm runtime lease/control và job state; pause/handoff/revoke vô hiệu hóa token và queue cũ. Broker thực thi giới hạn session export/reset/evaluate/upload/download theo capability; chỉ cho file ID/secret refs đã cấp, không cho đường dẫn tùy ý. Container networking, filesystem permissions và resource limits là lớp isolation; Node permission là defense-in-depth, không phải sandbox đủ cho code không tin cậy.

Step side-effect lỗi/timeout chuyển `unknown`. `reconcile` trả một trong `confirmed_done`, `confirmed_not_done`, `unknown`, kèm evidence. Chỉ retry tối đa policy nếu `confirmed_not_done` là bằng chứng có thẩm quyền rằng thao tác chưa xảy ra và không còn request cũ có thể hoàn tất, hoặc website hỗ trợ cùng idempotency key. “Không tìm thấy trên UI ngay lúc này” không đủ; chờ hữu hạn rồi `needs_action`. Không submit lại do challenge detector hay operator bấm resume. Resume bỏ step đã hoàn thành bằng durable output; script phải tuân replay contract, không đặt side-effect ngoài `ctx.step`. Không hứa exactly-once hay at-most-once tổng quát cho website không hỗ trợ.

## 4. Spike hoặc bằng chứng còn thiếu

Đã **đọc** script/results, không tự chạy chúng. JSON đính kèm nhất quán với kết luận giới hạn: 17 trường trong bảng pinned stable qua 3 lần launch, canvas khác; A/B trong cùng process tách cookie/localStorage nhưng chia sẻ nhiều thuộc tính fingerprint; restart sau SIGTERM giữ cookie/localStorage; dead proxy trả `NS_ERROR_PROXY_CONNECTION_REFUSED` nhưng vẫn launch và localhost bypass. Đó là evidence do người lập plan cung cấp, không phải tái lập độc lập; thiếu raw logs đầy đủ/checksum môi trường để tự chứng thực toàn bộ lần chạy.

| Spike/gate | Bằng chứng cần bổ sung |
| --- | --- |
| Gate 0 | Build/CI toolchain thực sự cài được full dependencies; source/tag/digest manifest; P1/P3 unit tests, P2 invariant test. Audit ngày commit và source claims sửa đúng. |
| S1.1 / Gate 1 | Fork server + Linux/Xvfb trên production x86_64; target OS từng loại; ma trận trường A-05; missing/malformed identity fail-closed; cùng image trên hai worker; WebGL2 prefs/actual caps, fonts/audio chưa có evidence. |
| S1.2 / Gate 1 | Hai proxy thật cùng loại dự kiến dùng, đúng auth protocol; browser exit probe reachable; DNS/IPv4/IPv6/WebRTC; proxy chết/sai password/mất giữa phiên; egress logs chứng minh không direct; provider đổi IP và policy phản ứng. |
| S1.3 / Gate 1B | Path restore/hook order, cookie+localStorage+IndexedDB; periodic/close/import/recovery checkpoints; simultaneous checkpoint, lost commit ACK, repeated operation ID, corrupt/partial upload, S3 outage, crash ở từng ranh giới transaction; quarantine retry sau agent restart. |
| S1.4 / Gate 1B / 4A | HTTPS secure context, noVNC paste thực tế, Unicode/clipboard; hai client đang mở rồi revoke/handoff; epoch cũ/WS cũ/REST/paste/socket reconnect đều bị chặn đúng; cắt route bypass container; throughput 1/10 streams. |
| S1.5 / rollout capacity | RAM PSS/RSS, CPU, startup/close latency, I/O snapshot, peak concurrency và queue; mỗi instance với nhiều tab theo workload thực. Test 1/3/5/8 là bước đầu, soak ở số slot định ship rồi tăng dần. Chưa có bằng chứng 50–100 runtime; không cam kết số worker từ ví dụ. |
| S1.6 / Gate 1B | Các fault ở A-01, đặc biệt ACK trễ, pause container/host và resume sau khi lease khác lẽ ra được cấp. Negative assertion: không tự cấp runtime mới khi không xác nhận dừng cũ. Đo bằng log test-site/runtime IDs, không chỉ log agent “đã gửi kill”. |
| S1.7 / M5 | Cookie Netscape/JSON/Hidemium thực; domain/path/expiry/session-cookie/SameSite/httpOnly/secure, unsupported fields và malformed rows; quyền, isolation, no overwrite live. Import cookie không mang cả localStorage/IndexedDB/fingerprint Chromium. |
| Pilot | Login tay/import tách hai cohort, close/reopen/cross-worker, 24 giờ và theo dõi 7 ngày; 2–3 tài khoản mỗi nền tảng là pilot phát hiện lỗi, không là thống kê tỷ lệ pass đại diện. |
| M6 / Gate 4-P1 | Restore backup cũ sau GC, key rotation/recovery, migration/rollback trước/sau snapshot; secrets không vào logs/traces/import staging; container/tmps không lẫn profile. |
| Phase 2 | Broker auth/capability, blocked old epoch khi handoff, side-effect timeout rồi request cũ hoàn tất trễ, authoritative reconcile, DST và duplicate delivery. Các bài này không chặn core Phase 1. |

Không yêu cầu build full-profile fallback ngay. Chỉ mở spike fallback khi storageState thất bại ở flow cần hỗ trợ và có evidence chỉ ra thiếu trạng thái, thay vì suy đoán cứ full profile là giữ login chắc chắn.

## 5. Gate được phép triển khai

| Hạng mục | Quyết định vòng 1 |
| --- | --- |
| Sửa plan và Gate 0 audit | **Được bắt đầu ngay.** Giữ hướng kiến trúc, sửa contract và lập CHANGES_FROM_REVIEW theo từng A-xx. |
| S1a/S1b prototype TEST-SITE | **Được bắt đầu ngay trong phạm vi spike.** Dữ liệu giả/test được chỉ định; môi trường hoặc proxy chưa có ghi pending, không bịa pass. Spike auth/fencing phải dùng contract đã sửa, không lặp test yếu cũ rồi coi đủ. |
| M1/schema/UI nền | Có thể làm phần độc lập sau khi cập nhật contract liên quan; không biến việc cho phép M1 thành phê duyệt runtime/core. |
| M2/M3; Gate 1/1B production | **Chưa được mở theo plan hiện tại.** Cần review vòng 2 đóng lỗi lõi và evidence S1 tương ứng; triển khai gate khác với tuyên bố gate đã pass. |
| Gate 4A, pilot nhỏ | Sau Gate 1/1B và kiểm quyền/secret cần thiết. Tài khoản test/flow cụ thể do người dùng cấp; thiếu credential không đánh trượt core. |
| Gate 4-P1 / rollout | Sau sửa backup, upgrade/rollback, recovery và có evidence drill; nền tảng nào chưa qualified vẫn ghi rõ chưa hỗ trợ vận hành. |
| Gate 2/3/1A, Gate 4-P2 | Giữ Phase 2, sau Phase 1; sửa A-11 trước code runner. Không triển khai automation hoặc optional platform modules trong đợt review này. |

Không coi bất kỳ gate nào đã pass chỉ từ hồ sơ macOS đính kèm. Ngân sách không giới hạn cho phép có dư tài nguyên, không thay bằng chứng correctness, compatibility hoặc throughput.

## 6. Điểm tôi không kiểm được

- Không tái chạy Camofox, fork P1–P3, container Linux/Xvfb/noVNC, proxy thật, Tailscale, database/object store hoặc fault injection. Không có live account evidence; không biết tỷ lệ giữ login/challenge trên Facebook/eBay/TikTok/Etsy.
- Đã tự đọc source exact commit do lượt review tải về và package `camoufox-js@0.11.5`: launch/proxy/GeoIP helper, merge/set config, WebGL sampling/preferences, persistence hooks/path/file-writing và lockfile OpenClaw. Những điểm này là **đối chiếu source**, không phải runtime test. Không kiểm mọi route/file trong repo hay tái thực hiện toàn bộ audit license/hosted-market search.
- JSON kết quả nhất quán với script ở mức cấu trúc/hành vi được ghi; không thể chứng minh lịch sử chạy, kernel/browser binary thực sự dùng hay logs đã bị lược bỏ. Các script thiếu manifest tự chứng thực build; cần thêm trong báo cáo S1 mới.
- Không chứng minh tất cả field identity thật sự pin được trên Linux, renderer khác host, cross-worker, engine upgrade hay rollback. Không suy từ canvas seed đã lưu rằng canvas hash cố định.
- Không có số đo production cho 50–100 runtime, độ trễ thực từ nhân sự, snapshot size/latency, tỷ lệ import Hidemium thành công, RTO hoặc chi phí nhà cung cấp. Mọi công thức sizing hiện chỉ là công thức.
- Các phát hiện split-brain, transaction, backup retention, quyền/epoch là suy luận từ contract plan. Chúng chỉ ra điều phải sửa hoặc đo, không cáo buộc implementation chưa tồn tại đã xảy ra sự cố.


**Nguồn chính đã đối chiếu trong vòng review này**

Các link source dưới đây được ghim đúng commit/version. Kết luận về split-brain, transaction và retention là suy luận từ plan đính kèm; chúng không phải lỗi đã quan sát trên một implementation đang chạy.

| Nguồn | Phần đối chiếu / issue |
| --- | --- |
| [Commit Camofox](https://github.com/jo-inc/camofox-browser/commit/39c82094013480b373df6600d44c7f036f58356e) | SHA tồn tại; author và committer timestamp đều `2026-10-05T02:30:55Z`; A-13. |
| [server.js — launch/GeoIP](https://github.com/jo-inc/camofox-browser/blob/39c82094013480b373df6600d44c7f036f58356e/server.js#L1110-L1199) | GeoIP fallback chỉ áp dụng khi geoip bật; ghim P1 cần sửa launch inputs, P2 có thể chỉ là regression test. |
| [lib/persistence.js](https://github.com/jo-inc/camofox-browser/blob/39c82094013480b373df6600d44c7f036f58356e/lib/persistence.js#L5-L92) | Path theo hash userId; hai nhánh ghi snapshot, trong đó Playwright tự ghi file; A-06. |
| [Plugin persistence](https://github.com/jo-inc/camofox-browser/blob/39c82094013480b373df6600d44c7f036f58356e/plugins/persistence/index.js#L59-L159) | IndexedDB opt-in, option trên context plugin, restore và checkpoint hooks; A-06. |
| [Plugin loader/events](https://github.com/jo-inc/camofox-browser/blob/39c82094013480b373df6600d44c7f036f58356e/lib/plugins.js#L122-L215) | Hook async song song, mỗi plugin có context kế thừa riêng; lỗi load thông thường được log rồi tiếp tục; A-06. |
| [Lockfile](https://github.com/jo-inc/camofox-browser/blob/39c82094013480b373df6600d44c7f036f58356e/package-lock.json#L6964-L7043) | Engine requirement OpenClaw devdependency; A-12. Camoufox-js 0.11.5 và playwright-core 1.62.1 cũng được kiểm trong lockfile. |
| [Gói camoufox-js 0.11.5 từ npm registry](https://registry.npmjs.org/camoufox-js/-/camoufox-js-0.11.5.tgz) | Đọc `dist/utils.js` (merge/set, GeoIP, WebGL preferences), `dist/webgl/sample.js` (cặp pin) và `dist/locale.js`; chưa chạy engine. |
| [Tailscale: HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates) | HTTPS cho hostname đầy đủ của node trong tailnet; không bắt buộc public dashboard; cert file cần quy trình gia hạn; A-03. |
| [MDN: Clipboard API](https://developer.mozilla.org/en-US/docs/Web/API/Clipboard_API) | Async Clipboard API yêu cầu secure context; VPN không tự làm trang HTTP trở thành HTTPS; A-03/A-09. |
| [Playwright authentication](https://playwright.dev/docs/auth) và [storageState](https://playwright.dev/docs/api/class-browsercontext#browser-context-storage-state) | Ranh giới trạng thái đăng nhập, IndexedDB opt-in và giới hạn sessionStorage. Tài liệu online có thể mới hơn dependency ghim: không suy ra tính năng mới đã có trong build đang audit; A-06/A-07. |
