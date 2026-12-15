# S1.3 + S1.3E + S1.6 sau REVIEW_V4_FOLLOWUP: DEV

Nhãn: **DEV · TEST-SITE**. Coordinator thật (Postgres 16), object store S3 thật (SeaweedFS thay R2 ở DEV), runtime thật trong container (`--cap-drop=ALL`, read-only, no-new-privileges, seccomp `browser-userns`), agent thật (cổng create/start, journal bền, Docker ba trạng thái, grant tuyệt đối). **Không qualify production** (S1b, x86_64).

## S1.3 và hồi quy coordinator/agent/runner (pytest, Postgres + S3 thật)

Kết quả: 142 đạt, 0 không đạt. Dòng tổng của pytest: `142 passed, 1 warning in 42.40s`. Danh sách đầy đủ: `s1_3/pytest.txt`, `s1_3/junit.xml`.

## S1.6: fencing với container thật

**Camoufox** (`ph-runtime-camoufox:dev-arm64`, image `sha256:2bb961792d77…`, source `918efd6e88c865ef…`): **16/16** đạt, 329.3 s. TTL 12 s, margin 4.0 s, renew 3.0 s; clock map host→VM offset -194951.081 s (RTT 0.054 s, lấy cận dưới).

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, grant tới runner, đóng, stop proof | ✓ | renewals=6; grants_pushed=6; state_after_stop="recovery_required" |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=6.25; last_ping_after_fence_s=-0.2; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="recovery_required" |
| Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner | ✓ | last_ping_after_runner_deadline_s=0.0; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="recovery_required" |
| Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile | ✓ | last_ping_after_runner_deadline_s=0.14; runner_deadman_fired=true; second_acquire_while_stopped="lease_held"; old_agent_fenced_after_sigcont="deadline_passed"; state_while_stopped="recovery_required" |
| Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại | ✓ | last_ping_after_runner_deadline_s=0.04; runner_deadman_fired=true; second_acquire_before_reconcile="lease_held"; gap_between_runtimes_s=12.2; state_after_reconcile="recovery_required"; state_after_admin_accept="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=6.95; last_ping_after_fence_s=-0.36; state_after_proof="recovery_required" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=6.39; last_ping_after_fence_s=-0.3; state_after_proof="recovery_required" |
| `docker pause` container lâu hơn TTL (grant không tới được runner) | ✓ | runner_deadman_fired=false; agent_fenced_while_paused="runner_grant_lapsed"; pings_after_unpause=0; state_after_proof="recovery_required" |
| Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật) | ✓ | pings_after_resume=0; second_acquire_while_suspended="lease_held"; state_after_proof="recovery_required" |
| Khởi động lâu hơn một TTL (renew trong lúc khởi động) | ✓ | renewals_during_start=6; state_after_stop="recovery_required" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | container_started=false; evidence={"never_created": false, "never_started": true}; state_after_proof="ready" |
| Stop chen vào **lúc đang tạo container** | ✓ | stop_waited_for_create_s=5.23; container_started=false; evidence={"never_created": false, "never_started": true, "remove_outcome": "removed"}; state_after_proof="ready" |
| Stop chen vào **sau khi tạo container, lúc browser đang khởi động** | ✓ | pings_after_proof=0; evidence={"never_created": false, "never_started": false, "remove_outcome": "removed"}; state_after_proof="recovery_required" |
| Start trùng | ✓ | containers=1; state_after_stop="recovery_required" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["revoked"]; state_after_proof="ready" |
| Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai | ✓ | second_acquire_meanwhile="lease_held"; first_stop_withheld="docker_unknown"; second_stop_state="recovery_required" |

**fingerprint-chromium** (`ph-runtime-fpchromium:dev-amd64`, image `sha256:a5da1d7302d4…`, source `918efd6e88c865ef…`): **16/16** đạt, 364.6 s. TTL 12 s, margin 4.0 s, renew 3.0 s; clock map host→VM offset -194951.076 s (RTT 0.055 s, lấy cận dưới).

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, grant tới runner, đóng, stop proof | ✓ | renewals=7; grants_pushed=7; state_after_stop="recovery_required" |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=7.35; last_ping_after_fence_s=-0.28; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="recovery_required" |
| Agent đứng (công tắc trong tiến trình, không phải SIGSTOP): chỉ còn deadman của runner | ✓ | last_ping_after_runner_deadline_s=0.13; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="recovery_required" |
| Agent là tiến trình thật bị **SIGSTOP**; sau SIGCONT agent tự chặn; agent mới reconcile | ✓ | last_ping_after_runner_deadline_s=0.16; runner_deadman_fired=true; second_acquire_while_stopped="lease_held"; old_agent_fenced_after_sigcont="deadline_passed"; state_while_stopped="recovery_required" |
| Agent là tiến trình thật bị **SIGKILL** khi container còn sống; agent mới (cùng boot) reconcile; admin chấp nhận; chạy lại | ✓ | last_ping_after_runner_deadline_s=0.06; runner_deadman_fired=true; second_acquire_before_reconcile="lease_held"; gap_between_runtimes_s=14.16; state_after_reconcile="recovery_required"; state_after_admin_accept="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=7.07; last_ping_after_fence_s=-0.23; state_after_proof="recovery_required" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=7.06; last_ping_after_fence_s=-0.25; state_after_proof="recovery_required" |
| `docker pause` container lâu hơn TTL (grant không tới được runner) | ✓ | runner_deadman_fired=false; agent_fenced_while_paused="runner_grant_lapsed"; pings_after_unpause=0; state_after_proof="recovery_required" |
| Công tắc đứng agent + `docker pause` (giả lập, không phải suspend VM thật) | ✓ | pings_after_resume=1; second_acquire_while_suspended="lease_held"; state_after_proof="recovery_required" |
| Khởi động lâu hơn một TTL (renew trong lúc khởi động) | ✓ | renewals_during_start=6; state_after_stop="recovery_required" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | container_started=false; evidence={"never_created": false, "never_started": true}; state_after_proof="ready" |
| Stop chen vào **lúc đang tạo container** | ✓ | stop_waited_for_create_s=5.21; container_started=false; evidence={"never_created": false, "never_started": true, "remove_outcome": "removed"}; state_after_proof="ready" |
| Stop chen vào **sau khi tạo container, lúc browser đang khởi động** | ✓ | pings_after_proof=0; evidence={"never_created": false, "never_started": false, "remove_outcome": "removed"}; state_after_proof="recovery_required" |
| Start trùng | ✓ | containers=1; state_after_stop="recovery_required" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["revoked"]; state_after_proof="ready" |
| Docker không trả lời: không gửi stop proof, không cấp runtime thứ hai | ✓ | second_acquire_meanwhile="lease_held"; first_stop_withheld="docker_unknown"; second_stop_state="recovery_required" |

Cách đọc: `last_ping_*` âm = ping cuối của runtime tới site **trước** mốc đó. `second_acquire_*` = kết quả khi thử cấp runtime thứ hai trong lúc sự cố (`lease_held`/`runtime_unconfirmed` = bị từ chối). Sau review, runtime đã chạy mà chưa lưu bản full cuối luôn ra `recovery_required` (đúng theo V4-03); chỉ runtime chưa từng chạy mới về `ready`.

## S1.3E: vòng đời phiên đầu-cuối, chấm riêng từng engine

**Camoufox** (`camoufox@156.0.1-beta.36+a1`, image `sha256:2bb961792d77…`, source `918efd6e88c865ef…`): **22/22** bước đạt, 56.6 s.

| Bước | Đạt |
| --- | --- |
| r0 kiểu `initial-empty/v1` đi qua đủ pipeline → Ready | ✓ |
| Runtime A mở từ r0 (staged restore, grant tuyệt đối) | ✓ |
| Checkpoint overlay r1 (`storage-state/v1`, base r0) | ✓ |
| Sửa + xóa dữ liệu sau checkpoint (đọc lại từ browser) | ✓ |
| Đóng sạch → receipt → pack full → commit r2 → runtime `final_committed` | ✓ |
| Stop proof → **Ready** (phiên cuối đã lưu) | ✓ |
| Object bị sửa 1 bit → restore từ chối, volume staging bị xóa | ✓ |
| Identity không khớp → restore từ chối | ✓ |
| Runtime B mở từ full r2 trên **volume mới** | ✓ |
| Dữ liệu sau handoff đúng: cập nhật còn, mục đã xóa vẫn xóa | ✓ |
| Checkpoint overlay r3 trên full r2 | ✓ |
| Thay đổi sau r3 rồi container chết → `recovery_required` (không Ready giả) | ✓ |
| Không cấp runtime khi phiên chưa giải quyết | ✓ |
| Admin chấp nhận head r3 (mất thay đổi sau r3, có ghi nhận) | ✓ |
| Runtime C mở từ **full r2 + overlay r3** | ✓ |
| Dữ liệu = đúng lúc checkpoint r3 (gồm mục đã xóa), thay đổi sau r3 không có | ✓ |
| Đóng sạch → full r4 | ✓ |
| Ready sau r4 | ✓ |
| Runtime D mở chỉ từ full r4 | ✓ |
| Trạng thái áp từ overlay được giữ qua full r4 | ✓ |
| Đóng sạch r5 → Ready | ✓ |
| Quarantine trống, không manifest hỏng | ✓ |

Revision: r0 initial `initial-empty/v1`, r1 checkpoint `storage-state/v1` (base r0), r2 close `camoufox-profile/v1` +receipt, r3 checkpoint `storage-state/v1` (base r2), r4 close `camoufox-profile/v1` +receipt, r5 close `camoufox-profile/v1` +receipt

**fingerprint-chromium** (`fingerprint_chromium@148.0.7778.215+a1`, image `sha256:a5da1d7302d4…`, source `918efd6e88c865ef…`): **22/22** bước đạt, 92.9 s.

| Bước | Đạt |
| --- | --- |
| r0 kiểu `initial-empty/v1` đi qua đủ pipeline → Ready | ✓ |
| Runtime A mở từ r0 (staged restore, grant tuyệt đối) | ✓ |
| Checkpoint overlay r1 (`storage-state/v1`, base r0) | ✓ |
| Sửa + xóa dữ liệu sau checkpoint (đọc lại từ browser) | ✓ |
| Đóng sạch → receipt → pack full → commit r2 → runtime `final_committed` | ✓ |
| Stop proof → **Ready** (phiên cuối đã lưu) | ✓ |
| Object bị sửa 1 bit → restore từ chối, volume staging bị xóa | ✓ |
| Identity không khớp → restore từ chối | ✓ |
| Runtime B mở từ full r2 trên **volume mới** | ✓ |
| Dữ liệu sau handoff đúng: cập nhật còn, mục đã xóa vẫn xóa | ✓ |
| Checkpoint overlay r3 trên full r2 | ✓ |
| Thay đổi sau r3 rồi container chết → `recovery_required` (không Ready giả) | ✓ |
| Không cấp runtime khi phiên chưa giải quyết | ✓ |
| Admin chấp nhận head r3 (mất thay đổi sau r3, có ghi nhận) | ✓ |
| Runtime C mở từ **full r2 + overlay r3** | ✓ |
| Dữ liệu = đúng lúc checkpoint r3 (gồm mục đã xóa), thay đổi sau r3 không có | ✓ |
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

