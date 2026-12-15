# S1.3 + S1.3E + S1.6 sau REVIEW_V6: DEV

Nhãn: **DEV · TEST-SITE**. Coordinator thật (Postgres 16), object store S3 thật (SeaweedFS thay R2 ở DEV), runtime thật trong container (`--cap-drop=ALL`, read-only, no-new-privileges, seccomp `browser-userns`), agent thật (cổng create/start, journal bền, Docker ba trạng thái, grant tuyệt đối), runner có close barrier, cổng mạng (STARTED → nối mạng → preflight proxy bắt buộc, kiểm egress → READY). **Không qualify production** (S1b, x86_64). `all_pass` của một bộ **không** ghi đè kết quả sandbox (mục riêng bên dưới).

## S1.3 và hồi quy coordinator/agent/runner (pytest, Postgres + S3 thật)

Kết quả: 235 đạt, 0 không đạt. Dòng tổng của pytest: `235 passed, 1 warning in 47.88s`. Danh sách đầy đủ: `s1_3/pytest.txt`, `s1_3/junit.xml`.

## S1.6: fencing với container thật

**Camoufox** (`ph-runtime-camoufox:dev-arm64`, image `sha256:7b40636e3ad6…`, source `f6147bb437175604…`): **19/19** đạt, 346.9 s. TTL 12 s, margin 4.0 s, renew 3.0 s; clock map host→VM offset -194951.084 s (RTT 0.051 s, lấy cận dưới).

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, grant tới runner, đóng, stop proof | ✓ | renewals=7; grants_pushed=6; state_after_stop="recovery_required"; networks_at_started=["phs-isolated"]; preflight={"ok": true, "probe": "http://phslice-site:8000/_egress", "scope": "dev_fixture", "egress_in": ["172.26.0.3"], "egress_not_in": [], "status": 200, "egress_ip": "172.26.0.3", "ms": 54} |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=6.17; last_ping_after_fence_s=-0.27; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="recovery_required" |
| Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner | ✓ | last_ping_after_runner_deadline_s=-0.06; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="recovery_required" |
| Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile | ✓ | last_ping_after_runner_deadline_s=-0.21; runner_deadman_fired=true; second_acquire_while_stopped="lease_held"; old_agent_fenced_after_sigcont="deadline_passed"; state_while_stopped="recovery_required" |
| Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại | ✓ | last_ping_after_runner_deadline_s=-0.16; runner_deadman_fired=true; second_acquire_before_reconcile="lease_held"; gap_between_runtimes_s=13.3; state_after_reconcile="recovery_required"; state_after_admin_accept="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=6.41; last_ping_after_fence_s=-0.25; state_after_proof="recovery_required" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=6.19; last_ping_after_fence_s=-0.33; state_after_proof="recovery_required" |
| `docker pause` container lâu hơn TTL (grant không tới được runner) | ✓ | runner_deadman_fired=false; agent_fenced_while_paused="runner_grant_lapsed"; pings_after_unpause=0; state_after_proof="recovery_required" |
| Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật) | ✓ | pings_after_resume=0; second_acquire_while_suspended="lease_held"; state_after_proof="recovery_required" |
| Khởi động lâu hơn một TTL (renew trong lúc khởi động) | ✓ | renewals_during_start=6; state_after_stop="recovery_required" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | container_started=false; evidence={"never_created": false, "never_started": true}; state_after_proof="ready" |
| Stop chen vào **lúc đang tạo container** | ✓ | stop_waited_for_create_s=5.24; container_started=false; evidence={"never_created": false, "never_started": true, "remove_outcome": "removed"}; state_after_proof="ready" |
| Stop chen vào **sau khi tạo container, lúc browser đang khởi động** | ✓ | pings_after_proof=0; evidence={"never_created": false, "never_started": false, "remove_outcome": "removed"}; state_after_proof="recovery_required" |
| Start trùng | ✓ | containers=1; state_after_stop="recovery_required" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["revoked"]; state_after_proof="ready" |
| Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai | ✓ | second_acquire_meanwhile="lease_held"; first_stop_withheld="docker_unknown"; second_stop_state="recovery_required" |
| Launch spec **thiếu probe preflight** → runner từ chối trước khi mở browser, không READY | ✓ | state_after_stop="recovery_required"; launch_failed="preflight_required"; browser_started=false; ready=false; egress_probes_at_site=0; proxy_auth_rejections=0; heartbeats=0 |
| Probe đi qua proxy thật nhưng **egress khác kỳ vọng** → không READY | ✓ | state_after_stop="recovery_required"; preflight={"status": 200, "egress_ip": "172.26.0.3", "reason": "egress_unexpected", "ms": 48}; launch_failed="proxy_preflight_failed"; browser_started=true; ready=false; egress_probes_at_site=1; proxy_auth_rejections=1; heartbeats=0; proxy_exit_actual=["172.26.0.3"] |
| **Proxy sai mật khẩu** → probe không tới site → không READY, không đi thẳng | ✓ | state_after_stop="recovery_required"; preflight={"reason": "probe_error", "error": "Page.goto: NS_ERROR_PROXY_CONNECTION_REFUSED", "ms": 15}; launch_failed="proxy_preflight_failed"; browser_started=true; ready=false; egress_probes_at_site=0; proxy_auth_rejections=2; heartbeats=0 |

Chẩn đoán sandbox (`/ph/sandbox`, ca bình thường): `{"processes": 7, "own_user_namespace": 5, "extra_seccomp_filters": 5, "no_new_privs": 7, "zero_capabilities": 7, "capabilities_in_own_user_namespace": 0, "capabilities_in_runner_user_namespace": 0, "apparmor": ["none"]}`

**fingerprint-chromium** (`ph-runtime-fpchromium:dev-amd64`, image `sha256:8acc0e6f145d…`, source `f6147bb437175604…`): **19/19** đạt, 414.9 s. TTL 12 s, margin 4.0 s, renew 3.0 s; clock map host→VM offset -194951.084 s (RTT 0.051 s, lấy cận dưới).

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, grant tới runner, đóng, stop proof | ✓ | renewals=9; grants_pushed=8; state_after_stop="recovery_required"; networks_at_started=["phs-isolated"]; preflight={"ok": true, "probe": "http://phslice-site:8000/_egress", "scope": "dev_fixture", "egress_in": ["172.26.0.3"], "egress_not_in": [], "status": 200, "egress_ip": "172.26.0.3", "ms": 465} |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=8.21; last_ping_after_fence_s=-0.33; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="recovery_required" |
| Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner | ✓ | last_ping_after_runner_deadline_s=-0.24; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="recovery_required" |
| Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile | ✓ | last_ping_after_runner_deadline_s=-0.16; runner_deadman_fired=true; second_acquire_while_stopped="lease_held"; old_agent_fenced_after_sigcont="deadline_passed"; state_while_stopped="recovery_required" |
| Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại | ✓ | last_ping_after_runner_deadline_s=0.24; runner_deadman_fired=true; second_acquire_before_reconcile="lease_held"; gap_between_runtimes_s=17.86; state_after_reconcile="recovery_required"; state_after_admin_accept="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=5.24; last_ping_after_fence_s=-0.34; state_after_proof="recovery_required" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=5.3; last_ping_after_fence_s=-0.17; state_after_proof="recovery_required" |
| `docker pause` container lâu hơn TTL (grant không tới được runner) | ✓ | runner_deadman_fired=false; agent_fenced_while_paused="runner_grant_lapsed"; pings_after_unpause=0; state_after_proof="recovery_required" |
| Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật) | ✓ | pings_after_resume=1; second_acquire_while_suspended="lease_held"; state_after_proof="recovery_required" |
| Khởi động lâu hơn một TTL (renew trong lúc khởi động) | ✓ | renewals_during_start=7; state_after_stop="recovery_required" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | container_started=false; evidence={"never_created": false, "never_started": true}; state_after_proof="ready" |
| Stop chen vào **lúc đang tạo container** | ✓ | stop_waited_for_create_s=5.25; container_started=false; evidence={"never_created": false, "never_started": true, "remove_outcome": "removed"}; state_after_proof="ready" |
| Stop chen vào **sau khi tạo container, lúc browser đang khởi động** | ✓ | pings_after_proof=0; evidence={"never_created": false, "never_started": false, "remove_outcome": "removed"}; state_after_proof="recovery_required" |
| Start trùng | ✓ | containers=1; state_after_stop="recovery_required" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["revoked"]; state_after_proof="ready" |
| Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai | ✓ | second_acquire_meanwhile="lease_held"; first_stop_withheld="docker_unknown"; second_stop_state="recovery_required" |
| Launch spec **thiếu probe preflight** → runner từ chối trước khi mở browser, không READY | ✓ | state_after_stop="recovery_required"; launch_failed="preflight_required"; browser_started=false; ready=false; egress_probes_at_site=0; proxy_auth_rejections=0; heartbeats=0 |
| Probe đi qua proxy thật nhưng **egress khác kỳ vọng** → không READY | ✓ | state_after_stop="recovery_required"; preflight={"status": 200, "egress_ip": "172.26.0.3", "reason": "egress_unexpected", "ms": 451}; launch_failed="proxy_preflight_failed"; browser_started=true; ready=false; egress_probes_at_site=1; proxy_auth_rejections=0; heartbeats=0; proxy_exit_actual=["172.26.0.3"] |
| **Proxy sai mật khẩu** → probe không tới site → không READY, không đi thẳng | ✓ | state_after_stop="recovery_required"; preflight={"reason": "probe_error", "error": "Page.goto: net::ERR_INVALID_AUTH_CREDENTIALS at http://phslice-site:8000/_egress", "ms": 254}; launch_failed="proxy_preflight_failed"; browser_started=true; ready=false; egress_probes_at_site=0; proxy_auth_rejections=1; heartbeats=0 |

Chẩn đoán sandbox (`/ph/sandbox`, ca bình thường): `{"processes": 10, "own_user_namespace": 6, "extra_seccomp_filters": 0, "no_new_privs": 10, "zero_capabilities": 9, "capabilities_in_own_user_namespace": 1, "capabilities_in_runner_user_namespace": 0, "apparmor": ["none"]}` · `chrome://sandbox`: Sandbox Status Layer 1 Sandbox Namespace PID namespaces Yes Network namespaces Yes Seccomp-BPF sandbox No Seccomp-BPF sandbox supports TSYNC No Ptrace Protection with Yama LSM (Broker) No Ptrace Protection with Yama LSM (Non-broker) No You are NOT adequately sandboxed.

Cách đọc: `last_ping_*` âm = ping cuối của runtime tới site **trước** mốc đó. `second_acquire_*` = kết quả khi thử cấp runtime thứ hai trong lúc sự cố (`lease_held`/`runtime_unconfirmed` = bị từ chối). Sau review, runtime đã chạy mà chưa lưu bản full cuối luôn ra `recovery_required` (đúng theo V4-03); chỉ runtime chưa từng chạy mới về `ready`. Ba kịch bản `preflight_*`: `egress_probes_at_site` = số request probe site nhận được; `proxy_auth_rejections` = số lần proxy test trả 407 (Firefox luôn gửi request đầu không kèm auth, nhận 407 rồi mới gửi lại có auth, nên 1 lần 407 ở ca egress sai là bình thường).

## S1.3E: vòng đời phiên đầu-cuối, chấm riêng từng engine

**Camoufox** (`camoufox@156.0.1-beta.36+a1`, image `sha256:7b40636e3ad6…`, source `f6147bb437175604…`): **26/26** bước đạt, 82.9 s.

| Bước | Đạt |
| --- | --- |
| r0 kiểu `initial-empty/v1` đi qua đủ pipeline → Ready | ✓ |
| Runtime A mở từ r0 (restore qua `agent/restore.py`, cổng mạng, preflight proxy) | ✓ |
| Checkpoint overlay r1 (`storage-state/v1`, base r0) | ✓ |
| Sửa + xóa dữ liệu; thêm database `phold`, origin thứ hai, service worker trên origin an toàn (loopback) | ✓ |
| Đóng sạch → receipt → pack (đối chiếu receipt mong đợi, volume chỉ-đọc) → full r2 → `final_committed` | ✓ |
| Stop proof → **Ready** (phiên cuối đã lưu) | ✓ |
| `pack` từ chối receipt của lần chạy khác (V4-02) | ✓ |
| Object bị sửa 1 bit → restore từ chối, volume staging bị xóa | ✓ |
| Identity không khớp → restore từ chối | ✓ |
| Runtime B mở từ full r2 trên **volume mới** | ✓ |
| Sau handoff: dữ liệu, database, origin thứ hai và service worker đều còn | ✓ |
| Xóa hẳn database `phold` và toàn bộ origin thứ hai → checkpoint overlay r3 | ✓ |
| Thay đổi sau r3 rồi container chết → `recovery_required` | ✓ |
| Không cấp runtime khi phiên chưa giải quyết | ✓ |
| Admin chấp nhận head r3 (mất thay đổi sau r3, có ghi nhận) | ✓ |
| Runtime C: full r2 + overlay r3, áp ở launch riêng (service worker bị chặn), mạng lúc STARTED chỉ là mạng cô lập, 0 request tới site trước khi nối mạng; request đầu tiên sau cổng là probe preflight `/_egress` | ✓ |
| Dữ liệu = đúng checkpoint r3: database và origin đã xóa **không** sống lại; thay đổi sau r3 không có | ✓ |
| Service worker của bản full vẫn còn; origin của nó có đúng giá trị checkpoint | ✓ |
| Probe âm: gọi helper áp overlay thật trên browser đang chạy, database bị giữ → helper báo lỗi **blocked**, database vẫn còn (V5-04; không phải managed startup bị chặn READY; chạy trên origin riêng) | ✓ |
| Đã **thu** chẩn đoán sandbox từ kernel cho từng tiến trình browser (V4-05; ok = đã thu, không phải sandbox đạt) | ✓ |
| Đóng sạch → full r4 | ✓ |
| Ready sau r4 | ✓ |
| Runtime D mở chỉ từ full r4 | ✓ |
| Full r4 giữ đúng trạng thái checkpoint đã khôi phục (so với dump ngay trước close **và** với checkpoint gốc) | ✓ |
| Đóng sạch r5 → Ready | ✓ |
| Quarantine trống, không manifest hỏng | ✓ |

Chẩn đoán sandbox S1.3E (runtime C, một thời điểm riêng, không gộp với S1.6): `{"processes": 8, "own_user_namespace": 6, "extra_seccomp_filters": 6, "no_new_privs": 8, "zero_capabilities": 8, "capabilities_in_own_user_namespace": 0, "capabilities_in_runner_user_namespace": 0, "apparmor": ["none"]}`

Revision: r0 initial `initial-empty/v1`, r1 checkpoint `storage-state/v1` (base r0), r2 close `camoufox-profile/v1` +receipt, r3 checkpoint `storage-state/v1` (base r2), r4 close `camoufox-profile/v1` +receipt, r5 close `camoufox-profile/v1` +receipt

**fingerprint-chromium** (`fingerprint_chromium@148.0.7778.215+a1`, image `sha256:8acc0e6f145d…`, source `f6147bb437175604…`): **26/26** bước đạt, 151.2 s.

| Bước | Đạt |
| --- | --- |
| r0 kiểu `initial-empty/v1` đi qua đủ pipeline → Ready | ✓ |
| Runtime A mở từ r0 (restore qua `agent/restore.py`, cổng mạng, preflight proxy) | ✓ |
| Checkpoint overlay r1 (`storage-state/v1`, base r0) | ✓ |
| Sửa + xóa dữ liệu; thêm database `phold`, origin thứ hai, service worker trên origin an toàn (loopback) | ✓ |
| Đóng sạch → receipt → pack (đối chiếu receipt mong đợi, volume chỉ-đọc) → full r2 → `final_committed` | ✓ |
| Stop proof → **Ready** (phiên cuối đã lưu) | ✓ |
| `pack` từ chối receipt của lần chạy khác (V4-02) | ✓ |
| Object bị sửa 1 bit → restore từ chối, volume staging bị xóa | ✓ |
| Identity không khớp → restore từ chối | ✓ |
| Runtime B mở từ full r2 trên **volume mới** | ✓ |
| Sau handoff: dữ liệu, database, origin thứ hai và service worker đều còn | ✓ |
| Xóa hẳn database `phold` và toàn bộ origin thứ hai → checkpoint overlay r3 | ✓ |
| Thay đổi sau r3 rồi container chết → `recovery_required` | ✓ |
| Không cấp runtime khi phiên chưa giải quyết | ✓ |
| Admin chấp nhận head r3 (mất thay đổi sau r3, có ghi nhận) | ✓ |
| Runtime C: full r2 + overlay r3, áp ở launch riêng (service worker bị chặn), mạng lúc STARTED chỉ là mạng cô lập, 0 request tới site trước khi nối mạng; request đầu tiên sau cổng là probe preflight `/_egress` | ✓ |
| Dữ liệu = đúng checkpoint r3: database và origin đã xóa **không** sống lại; thay đổi sau r3 không có | ✓ |
| Service worker của bản full vẫn còn; origin của nó có đúng giá trị checkpoint | ✓ |
| Probe âm: gọi helper áp overlay thật trên browser đang chạy, database bị giữ → helper báo lỗi **blocked**, database vẫn còn (V5-04; không phải managed startup bị chặn READY; chạy trên origin riêng) | ✓ |
| Đã **thu** chẩn đoán sandbox từ kernel cho từng tiến trình browser (V4-05; ok = đã thu, không phải sandbox đạt) | ✓ |
| Đóng sạch → full r4 | ✓ |
| Ready sau r4 | ✓ |
| Runtime D mở chỉ từ full r4 | ✓ |
| Full r4 giữ đúng trạng thái checkpoint đã khôi phục (so với dump ngay trước close **và** với checkpoint gốc) | ✓ |
| Đóng sạch r5 → Ready | ✓ |
| Quarantine trống, không manifest hỏng | ✓ |

Chẩn đoán sandbox S1.3E (runtime C, một thời điểm riêng, không gộp với S1.6): `{"processes": 12, "own_user_namespace": 8, "extra_seccomp_filters": 0, "no_new_privs": 12, "zero_capabilities": 11, "capabilities_in_own_user_namespace": 1, "capabilities_in_runner_user_namespace": 0, "apparmor": ["none"]}`

Revision: r0 initial `initial-empty/v1`, r1 checkpoint `storage-state/v1` (base r0), r2 close `chromium-user-data/v1` +receipt, r3 checkpoint `storage-state/v1` (base r2), r4 close `chromium-user-data/v1` +receipt, r5 close `chromium-user-data/v1` +receipt

## Sandbox: kết luận riêng, không suy từ all_pass

| Engine (môi trường đo) | Kết luận |
| --- | --- |
| Camoufox (arm64 native, DEV) | Bằng chứng DEV được công nhận; worker production native **Pending** (S1b) |
| fingerprint-chromium (amd64 **giả lập**, DEV) | **FAIL sandbox trên môi trường này** (`Seccomp-BPF sandbox: No`, Chromium báo không đủ sandbox). Đã quan sát trong môi trường giả lập; nguyên nhân chưa xác minh. Native x86_64 **Pending** |

Số liệu sandbox của S1.6 và S1.3E là hai thời điểm và hai tập tiến trình khác nhau; không cộng gộp.

## Chưa làm / giới hạn

- Agent chạy trên host macOS nên dùng đồng hồ monotonic; runner dùng `CLOCK_BOOTTIME` của VM Docker, deadline map qua cận dưới của offset. Worker Linux production: agent và runner cùng kernel, map là đồng nhất.
- Agent ↔ coordinator gọi trực tiếp vào DB (cùng transaction như API sẽ dùng), chưa qua mạng thật. Partition/mất ACK tiêm ở lớp `Net`.
- Chưa thử: coordinator/DB restart giữa chừng, reboot thật của VM Docker, suspend host thật, network fencing toàn bộ egress, AppArmor trên Ubuntu 24.04. Các mục này cần worker Linux thật (S1b).
- Camoufox chạy arm64 native, fingerprint-chromium chạy amd64 qua giả lập. Cả hai phải chạy lại trên worker x86_64.
- S1.3E dùng site TEST-SITE và proxy test; chưa có proxy thật, chưa có tài khoản thật (đúng phạm vi).

