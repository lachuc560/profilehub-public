# S1.3 + S1.3E + S1.6 sau REVIEW_V5: DEV

Nhãn: **DEV · TEST-SITE**. Coordinator thật (Postgres 16), object store S3 thật (SeaweedFS thay R2 ở DEV), runtime thật trong container (`--cap-drop=ALL`, read-only, no-new-privileges, seccomp `browser-userns`), agent thật (cổng create/start, journal bền, Docker ba trạng thái, grant tuyệt đối), runner có close barrier, cổng mạng (STARTED → nối mạng → preflight proxy → READY). **Không qualify production** (S1b, x86_64).

## S1.3 và hồi quy coordinator/agent/runner (pytest, Postgres + S3 thật)

Kết quả: 189 đạt, 0 không đạt. Dòng tổng của pytest: `189 passed, 1 warning in 58.46s`. Danh sách đầy đủ: `s1_3/pytest.txt`, `s1_3/junit.xml`.

## S1.6: fencing với container thật

**Camoufox** (`ph-runtime-camoufox:dev-arm64`, image `sha256:f5389ece98a0…`, source `05f51b0aef1760a3…`): **16/16** đạt, 388.8 s. TTL 12 s, margin 4.0 s, renew 3.0 s; clock map host→VM offset -194951.078 s (RTT 0.058 s, lấy cận dưới).

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, grant tới runner, đóng, stop proof | ✓ | renewals=8; grants_pushed=7; state_after_stop="recovery_required"; networks_at_started=["phs-isolated"]; preflight={"ok": true, "status": 200, "ms": 172} |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=7.09; last_ping_after_fence_s=-0.54; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="recovery_required" |
| Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner | ✓ | last_ping_after_runner_deadline_s=-0.11; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="recovery_required" |
| Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile | ✓ | last_ping_after_runner_deadline_s=0.03; runner_deadman_fired=true; second_acquire_while_stopped="lease_held"; old_agent_fenced_after_sigcont="deadline_passed"; state_while_stopped="recovery_required" |
| Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại | ✓ | last_ping_after_runner_deadline_s=0.18; runner_deadman_fired=true; second_acquire_before_reconcile="lease_held"; gap_between_runtimes_s=15.38; state_after_reconcile="recovery_required"; state_after_admin_accept="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=7.62; last_ping_after_fence_s=-0.44; state_after_proof="recovery_required" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=5.78; last_ping_after_fence_s=-0.5; state_after_proof="recovery_required" |
| `docker pause` container lâu hơn TTL (grant không tới được runner) | ✓ | runner_deadman_fired=false; agent_fenced_while_paused="runner_grant_lapsed"; pings_after_unpause=0; state_after_proof="recovery_required" |
| Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật) | ✓ | pings_after_resume=0; second_acquire_while_suspended="lease_held"; state_after_proof="recovery_required" |
| Khởi động lâu hơn một TTL (renew trong lúc khởi động) | ✓ | renewals_during_start=6; state_after_stop="recovery_required" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | container_started=false; evidence={"never_created": false, "never_started": true}; state_after_proof="ready" |
| Stop chen vào **lúc đang tạo container** | ✓ | stop_waited_for_create_s=5.4; container_started=false; evidence={"never_created": false, "never_started": true, "remove_outcome": "removed"}; state_after_proof="ready" |
| Stop chen vào **sau khi tạo container, lúc browser đang khởi động** | ✓ | pings_after_proof=0; evidence={"never_created": false, "never_started": false, "remove_outcome": "removed"}; state_after_proof="recovery_required" |
| Start trùng | ✓ | containers=1; state_after_stop="recovery_required" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["revoked"]; state_after_proof="ready" |
| Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai | ✓ | second_acquire_meanwhile="lease_held"; first_stop_withheld="docker_unknown"; second_stop_state="recovery_required" |

Chẩn đoán sandbox (`/ph/sandbox`, ca bình thường): `{"processes": 7, "own_user_namespace": 5, "extra_seccomp_filters": 5, "no_new_privs": 7, "zero_capabilities": 7}`

**fingerprint-chromium** (`ph-runtime-fpchromium:dev-amd64`, image `sha256:c3b69a742bab…`, source `05f51b0aef1760a3…`): **16/16** đạt, 413.5 s. TTL 12 s, margin 4.0 s, renew 3.0 s; clock map host→VM offset -194951.084 s (RTT 0.061 s, lấy cận dưới).

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, grant tới runner, đóng, stop proof | ✓ | renewals=9; grants_pushed=9; state_after_stop="recovery_required"; networks_at_started=["phs-isolated"]; preflight={"ok": true, "status": 200, "ms": 533} |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=7.38; last_ping_after_fence_s=-0.27; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="recovery_required" |
| Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner | ✓ | last_ping_after_runner_deadline_s=-0.14; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="recovery_required" |
| Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile | ✓ | last_ping_after_runner_deadline_s=-0.16; runner_deadman_fired=true; second_acquire_while_stopped="lease_held"; old_agent_fenced_after_sigcont="deadline_passed"; state_while_stopped="recovery_required" |
| Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại | ✓ | last_ping_after_runner_deadline_s=0.09; runner_deadman_fired=true; second_acquire_before_reconcile="lease_held"; gap_between_runtimes_s=18.05; state_after_reconcile="recovery_required"; state_after_admin_accept="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=7.37; last_ping_after_fence_s=-0.29; state_after_proof="recovery_required" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=7.49; last_ping_after_fence_s=-0.39; state_after_proof="recovery_required" |
| `docker pause` container lâu hơn TTL (grant không tới được runner) | ✓ | runner_deadman_fired=false; agent_fenced_while_paused="runner_grant_lapsed"; pings_after_unpause=0; state_after_proof="recovery_required" |
| Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật) | ✓ | pings_after_resume=1; second_acquire_while_suspended="lease_held"; state_after_proof="recovery_required" |
| Khởi động lâu hơn một TTL (renew trong lúc khởi động) | ✓ | renewals_during_start=7; state_after_stop="recovery_required" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | container_started=false; evidence={"never_created": false, "never_started": true}; state_after_proof="ready" |
| Stop chen vào **lúc đang tạo container** | ✓ | stop_waited_for_create_s=5.31; container_started=false; evidence={"never_created": false, "never_started": true, "remove_outcome": "removed"}; state_after_proof="ready" |
| Stop chen vào **sau khi tạo container, lúc browser đang khởi động** | ✓ | pings_after_proof=0; evidence={"never_created": false, "never_started": false, "remove_outcome": "removed"}; state_after_proof="recovery_required" |
| Start trùng | ✓ | containers=1; state_after_stop="recovery_required" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["revoked"]; state_after_proof="ready" |
| Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai | ✓ | second_acquire_meanwhile="lease_held"; first_stop_withheld="docker_unknown"; second_stop_state="recovery_required" |

Chẩn đoán sandbox (`/ph/sandbox`, ca bình thường): `{"processes": 10, "own_user_namespace": 6, "extra_seccomp_filters": 0, "no_new_privs": 10, "zero_capabilities": 9}` · `chrome://sandbox`: Sandbox Status Layer 1 Sandbox Namespace PID namespaces Yes Network namespaces Yes Seccomp-BPF sandbox No Seccomp-BPF sandbox supports TSYNC No Ptrace Protection with Yama LSM (Broker) No Ptrace Protection with Yama LSM (Non-broker) No You are NOT adequately sandboxed.

Cách đọc: `last_ping_*` âm = ping cuối của runtime tới site **trước** mốc đó. `second_acquire_*` = kết quả khi thử cấp runtime thứ hai trong lúc sự cố (`lease_held`/`runtime_unconfirmed` = bị từ chối). Sau review, runtime đã chạy mà chưa lưu bản full cuối luôn ra `recovery_required` (đúng theo V4-03); chỉ runtime chưa từng chạy mới về `ready`.

## S1.3E: vòng đời phiên đầu-cuối, chấm riêng từng engine

**Camoufox** (`camoufox@156.0.1-beta.36+a1`, image `sha256:f5389ece98a0…`, source `05f51b0aef1760a3…`): **26/26** bước đạt, 130.5 s.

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
| Runtime C: full r2 + overlay r3, áp ở launch riêng (service worker bị chặn), mạng lúc STARTED chỉ là mạng cô lập, 0 request tới site trước cổng | ✓ |
| Dữ liệu = đúng checkpoint r3: database và origin đã xóa **không** sống lại; thay đổi sau r3 không có | ✓ |
| Service worker của bản full vẫn còn; origin của nó có đúng giá trị checkpoint | ✓ |
| Xóa IndexedDB bị **blocked** → helper báo lỗi, database vẫn còn (V5-04) | ✓ |
| Chẩn đoán sandbox từ kernel cho từng tiến trình browser (V4-05) | ✓ |
| Đóng sạch → full r4 | ✓ |
| Ready sau r4 | ✓ |
| Runtime D mở chỉ từ full r4 | ✓ |
| Trạng thái áp từ overlay được giữ qua full r4 | ✓ |
| Đóng sạch r5 → Ready | ✓ |
| Quarantine trống, không manifest hỏng | ✓ |

Revision: r0 initial `initial-empty/v1`, r1 checkpoint `storage-state/v1` (base r0), r2 close `camoufox-profile/v1` +receipt, r3 checkpoint `storage-state/v1` (base r2), r4 close `camoufox-profile/v1` +receipt, r5 close `camoufox-profile/v1` +receipt

**fingerprint-chromium** (`fingerprint_chromium@148.0.7778.215+a1`, image `sha256:c3b69a742bab…`, source `05f51b0aef1760a3…`): **26/26** bước đạt, 220.1 s.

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
| Runtime C: full r2 + overlay r3, áp ở launch riêng (service worker bị chặn), mạng lúc STARTED chỉ là mạng cô lập, 0 request tới site trước cổng | ✓ |
| Dữ liệu = đúng checkpoint r3: database và origin đã xóa **không** sống lại; thay đổi sau r3 không có | ✓ |
| Service worker của bản full vẫn còn; origin của nó có đúng giá trị checkpoint | ✓ |
| Xóa IndexedDB bị **blocked** → helper báo lỗi, database vẫn còn (V5-04) | ✓ |
| Chẩn đoán sandbox từ kernel cho từng tiến trình browser (V4-05) | ✓ |
| Đóng sạch → full r4 | ✓ |
| Ready sau r4 | ✓ |
| Runtime D mở chỉ từ full r4 | ✓ |
| Trạng thái áp từ overlay được giữ qua full r4 | ✓ |
| Đóng sạch r5 → Ready | ✓ |
| Quarantine trống, không manifest hỏng | ✓ |

Revision: r0 initial `initial-empty/v1`, r1 checkpoint `storage-state/v1` (base r0), r2 close `chromium-user-data/v1` +receipt, r3 checkpoint `storage-state/v1` (base r2), r4 close `chromium-user-data/v1` +receipt, r5 close `chromium-user-data/v1` +receipt

## Chưa làm / giới hạn

- Agent chạy trên host macOS nên dùng đồng hồ monotonic; runner dùng `CLOCK_BOOTTIME` của VM Docker, deadline map qua cận dưới của offset. Worker Linux production: agent và runner cùng kernel, map là đồng nhất.
- Agent ↔ coordinator gọi trực tiếp vào DB (cùng transaction như API sẽ dùng), chưa qua mạng thật. Partition/mất ACK tiêm ở lớp `Net`.
- Chưa thử: coordinator/DB restart giữa chừng, reboot thật của VM Docker, suspend host thật, network fencing toàn bộ egress, AppArmor trên Ubuntu 24.04. Các mục này cần worker Linux thật (S1b).
- Camoufox chạy arm64 native, fingerprint-chromium chạy amd64 qua giả lập. Cả hai phải chạy lại trên worker x86_64.
- S1.3E dùng site TEST-SITE và proxy test; chưa có proxy thật, chưa có tài khoản thật (đúng phạm vi).

