# Trạng thái V4-01…06 sau REVIEW_V4_FOLLOWUP (10/10/2026)

> **Đã có bản mới hơn:** `REVIEW_V5_STATUS.md` (sau REVIEW_V5). Bảng dưới là trạng thái lúc gửi gói v2. Theo V5 §7, cách gọi đúng là "flow DEV đã pass, module còn required changes", không phải "đã sửa toàn bộ".

Nguồn: `REVIEW_V4_FOLLOWUP.md` (PASS WITH REQUIRED CHANGES). `REVIEW_V4.md` (bản review V4 gốc) lúc đó chưa có trên máy; nay đã có và được đối chiếu trong `REVIEW_V5_STATUS.md`.

**Quyết định áp dụng:** M2 được code tiếp, **nghiệm thu có điều kiện**. Câu "pipeline commit chờ reviewer mở M2" đã bỏ khỏi ADR-003 và plan. Không đổi kiến trúc: Python/FoxProfile reuse, hai engine, UI v2, worker tập trung.

Bằng chứng nằm ở `S1_3_S1_6_evidence_v2.zip`: source, SQL, tests, raw output, image id và `ph.source_sha256` của image đã chạy.

## Ba nhóm lỗi chặn

| Lỗi reviewer tái hiện | Sửa | Hồi quy (tên test) |
| --- | --- | --- |
| Stop gửi proof khi launch chưa xong; browser sinh ra sau proof | Cổng create + cổng start trong `agent/fencing.py`. Ý định ghi fsync vào journal **trước** khi container có thể tồn tại hoặc chạy. Stop thu hồi dưới cùng lock, chờ create đang chạy kết thúc, xóa container rồi mới chứng minh nó không còn | `test_agent.py::test_stop_during_create_waits_for_it_then_removes_before_any_proof`, `::test_stop_during_start_removes_the_container_and_no_browser_follows_the_proof`, `::test_stop_before_the_create_gate_means_never_created_and_ready`, `::test_a_late_start_after_the_stop_never_creates`; S1.6 `stop_during_create`, `stop_during_browser_start` (Docker thật) |
| Registry RAM rỗng bị hiểu là "never started"; lỗi Docker bị hiểu là "đã dừng" | `agent/journal.py`: journal bền, khóa độc quyền một agent mỗi worker, ghi pgid để dọn tiến trình con mồ côi. `agent/docker.py`: ba trạng thái running/stopped/absent + unknown; chỉ "no such object/container" mới là absent; kill/rm trả kết quả. Agent mới (cùng boot) phải reconcile (`worker.agent_instance`) trước khi nhận start | `test_agent.py::test_agent_restart_on_the_same_boot_reconciles_a_live_container`, `::test_docker_without_a_clear_answer_never_yields_a_proof`, `::test_inspect_is_tri_state`, `::test_real_docker_cli_against_an_unreachable_daemon_is_unknown`, `test_coordinator.py::test_agent_restart_on_the_same_boot_must_reconcile_again`; S1.6 `agent_sigkill_then_reconcile` (SIGKILL tiến trình thật), `docker_unavailable_no_proof` |
| Ready khi phiên cuối chưa được giải quyết | `runtime.data_state` (`unstarted`/`dirty`/`never_started`/`final_committed`/`accepted_loss`). Ready chỉ khi không còn runtime `dirty`. `accept_head` không xóa `binding_conflict`, không ghi thẳng Ready | `test_coordinator.py::test_crash_before_first_checkpoint_is_not_ready`, `::test_changes_after_a_committed_checkpoint_then_crash_are_not_ready`, `::test_close_without_receipt_is_not_a_final_full`, `::test_never_started_needs_the_evidence_and_no_activation`, `::test_accept_head_does_not_clear_a_binding_conflict`, `::test_stop_proof_rules` (expectation cũ "Ready sau power_off" đã sửa thành `recovery_required`); S1.3E `crash_after_checkpoint_is_recovery_required` |
| Quarantine hỏng vẫn upload và commit với hash cũ | `Quarantine.read` kiểm size + sha256 với manifest bất biến trước upload; bản hỏng chuyển sang `corrupt/`. Digest upload đã xác minh phải bằng manifest trước khi đăng ký và commit. Manifest phải khớp snapshot coordinator đã gắn | `test_coordinator.py::test_damaged_quarantine_is_never_uploaded_or_committed[replace,truncate]` (gồm cả agent restart) |

## Retry, object store, maintenance, thời gian

| Yêu cầu | Sửa | Hồi quy |
| --- | --- | --- |
| Một artifact bất biến mỗi operation | Resolve trước, seal một lần, khóa flock theo operation. Unique `session_snapshot(operation_id)`. Trigger bất biến cho snapshot và operation đã kết thúc. Đăng ký lại phải khớp mọi metadata | `::test_two_exporters_of_one_operation_bind_one_snapshot_and_one_revision`, `::test_retry_of_the_whole_export_reuses_the_artifact[5 điểm lỗi]`, `::test_different_content_for_the_same_operation_is_refused`, `::test_a_second_snapshot_cannot_bind_to_an_operation`, `::test_snapshot_and_finished_operation_rows_are_immutable` |
| Không ghi đè object; chỉ NotFound là chưa có | `If-None-Match: *` (đã đo SeaweedFS trả `PreconditionFailed`). Lỗi HEAD khác thì không PUT. Object đã có thì kiểm bytes | `test_store.py::test_a_head_error_that_is_not_not_found_never_leads_to_a_put`, `::test_create_is_conditional_and_read_back_verified`, `::test_an_existing_object_is_verified_never_overwritten`, `::test_losing_a_conditional_create_race_verifies_the_winner` |
| Quarantine nguyên tử, manifest hỏng không làm mất pending khác | Temp + fsync + rename, ciphertext trước manifest. Scan cô lập manifest hỏng | `test_store.py::test_a_lone_ciphertext_without_manifest_is_not_pending`, `::test_damaged_manifests_are_isolated_and_do_not_hide_other_entries`, `::test_quarantine_refuses_bytes_that_do_not_match_the_manifest`, `::test_a_second_artifact_for_one_operation_is_refused` |
| Maintenance hết hạn tiếp tục có fencing | Chỉ qua recovery attempt mới của đúng operation gốc; attempt cũ `superseded`; token cũ không commit | `test_coordinator.py::test_expired_initial_maintenance_continues_only_as_a_fenced_recovery_attempt` |
| Expiry tick kiểm lại dưới lock | `expire_leases` kiểm lại `expires_at` sau khi khóa | `::test_expiry_tick_rechecks_the_deadline_under_the_lock` |
| Managed launch bắt buộc có grant; deadline tuyệt đối; deadman trong lúc khởi động | `runtime/grant.py`: deadline tuyệt đối trên CLOCK_BOOTTIME + boot id + runtime id, sequence chỉ tăng, hết hạn là chốt, có giới hạn trên. Runner: control API lên trước, deadman chạy từ đầu và hủy được lần khởi động, watchdog cứng bằng thread (`os._exit`, runner là PID 1). Spike không grant phải khai `unmanaged_spike` | `test_runtime_grant.py` (16 ca: grant đến trễ giữ deadline tuyệt đối, chốt hết hạn, sai runtime/boot, NaN/bool/chuỗi, quá xa, deadman hủy khởi động 30 s, watchdog cứng) |
| `push_grant` không chặn watchdog | Đẩy grant trên thread riêng, ngoài lock. Agent theo dõi deadline runner đang giữ; grant không tới runner thì chặn đúng lúc deadman của runner kích | `test_agent.py::test_a_stuck_grant_push_never_delays_the_kill`, `::test_grants_that_stop_reaching_the_runner_fence_at_the_runner_deadline`, `::test_grant_payload_is_an_absolute_worker_deadline`, `::test_clock_map_keeps_the_lower_bound`; S1.6 `container_paused_past_ttl` |
| Guard grant hết hạn ở runner (đã sửa vòng trước) | Giữ, chuyển vào `GrantState` | `test_runtime_grant.py::test_once_lapsed_nothing_revives_the_grant` |

## Trạng thái từng ID

| ID | Trạng thái sau đợt này | Còn lại |
| --- | --- | --- |
| **V4-01** lifecycle/grant/fencing | **Partial** (V5 công nhận nhiều nhánh; close barrier và never_started sửa ở đợt V5) | Đo lại trên worker Linux: CLOCK_BOOTTIME ở agent, reboot/suspend thật, coordinator restart giữa chừng (S1b) |
| **V4-02** clean-close receipt | **Đã sửa:** receipt nguyên tử gắn profile/runtime/generation/build/identity/boot. Coordinator kiểm khi đăng ký. Process không đọc được tính là còn chạy. Đóng không sạch thì kill phần còn lại | Kiểm receipt với browser crash giữa lúc đóng trên x86_64 |
| **V4-03** persistence/recovery | **Đã sửa + có E2E DEV:** data resolution, toàn vẹn quarantine, artifact bất biến, r0 có kiểu, lineage overlay, áp overlay có xóa, staged restore, giữ base bằng FK, maintenance tiếp tục có fencing. S1.3E chạy riêng từng engine | GC thật (chưa code, FK đã chặn xóa base); backup set M6 |
| **V4-04** compatibility/readiness | **Một phần:** restore kiểm engine/build/format/identity/receipt; lineage cùng build | Bảng `engine_qualification` theo worker class; operational-ready với proxy thật (S1.2) |
| **V4-05** sandbox | **Một phần:** mọi container runtime ở S1.6/S1.3E chạy `--cap-drop=ALL` + no-new-privileges + read-only + seccomp `browser-userns`; cả hai engine chạy được | Chẩn đoán sandbox hiệu lực bên trong browser; AppArmor Ubuntu 24.04; qualify trên worker production |
| **V4-06** evidence/reproducibility | **Một phần:** image gắn nhãn `ph.source_sha256`; mọi báo cáo ghi image id + source digest; gói có source, SQL, tests, raw output, SHA256SUMS | Build tái lập từ lockfile trên máy sạch; bản gốc `REVIEW_V4.md` để đối chiếu đủ điều kiện |

## Nhãn đã chỉnh theo reviewer

- `agent_frozen_sigstop` → `agent_frozen_shim` (công tắc trong tiến trình). Ca **SIGSTOP thật** mới là `agent_sigstop_real`.
- Host suspend → `host_suspend_shim_and_pause` (không phải suspend VM thật).
- "Agent restart" của S1.3 trong pytest là cùng tiến trình. Restart OS thật nằm ở S1.6 `agent_sigkill_then_reconcile`.
- Pause/resume: báo cáo đo số ping sau resume và thời điểm deadman, không tuyên bố "0 egress sau deadline".
- `runner_deadline_*` lấy từ chính runner (`grant_remaining_s`) hoặc deadline grant tuyệt đối, không còn là ước tính sau HTTP call.

## Sau khi đóng gói bằng chứng (không thuộc các lượt chạy trên)

- Chỉnh UI theo §5 của review:
  - trạng thái "Đã dừng, cần khôi phục" mô tả đúng luật mới;
  - bỏ mã M2/M3/S1.2 trên luồng của nhân viên (giữ ở trang Cài đặt/chẩn đoán);
  - câu về font chỉ khẳng định trong phạm vi đã đo;
  - profile chưa có proxy được ghi rõ là "chưa đủ cấu hình để mở".
- `services/profiles.request_open` từ chối profile chưa có proxy bằng 409 `proxy_required`, trước cả 503 `runtime_unavailable`. Có test API.
- Hai image đã build lại cho khớp mã nguồn hiện tại `ph.source_sha256 = 2247c0eb…`. Các lượt chạy trong gói dùng `918efd6e…`; giữa hai bản chỉ khác `services/profiles.py`, file runner/agent/coordinator không dùng.
