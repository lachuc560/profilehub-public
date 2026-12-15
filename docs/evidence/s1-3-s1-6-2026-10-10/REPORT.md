# S1.3 (phiên/commit) + S1.6 (fencing): DEV

Nhãn: **DEV · TEST-SITE**. Coordinator thật (Postgres 16), object store S3 thật (SeaweedFS, thay cho R2 ở DEV), runtime Camoufox thật trong container. Agent là prototype có công tắc tiêm lỗi. **Không qualify production** (S1b, x86_64).

## S1.3: phiên, revision, commit (14 test, Postgres + S3)

| Kịch bản | Kết quả |
| --- | --- |
| Profile mới chỉ Ready sau r0; maintenance lease không cấp quyền mở browser | Đạt |
| Checkpoint r1, close r2; commit lại cùng operation trả đúng revision cũ | Đạt |
| Một pipeline snapshot mỗi profile | Đạt |
| Mất ACK của close → agent restart → resolve ra cùng revision; recovery cho operation đã commit bị từ chối | Đạt |
| Upload lỗi → quarantine → stop proof → recovery commit đúng operation gốc | Đạt |
| Crash giữa transaction commit → rollback; retry commit đúng một lần | Đạt |
| Đọc lại thấy sai checksum → không bao giờ commit | Đạt |
| Base lệch → orphan + conflict, không rebase, bản quarantine giữ cho admin | Đạt |
| Checkpoint lỗi rồi host reboot → stop proof (boot mới, đã reconcile) vẫn không Ready giả; admin chấp nhận mất có ghi nhận | Đạt |
| Renew: sai token/boot, sequence cũ/lặp, hết hạn đều bị từ chối; không hồi sinh; không có lối tắt 'hết hạn + 15 s' | Đạt |
| Start tới sau stop proof bị từ chối | Đạt |
| Quy tắc stop proof (a)/(c): thiếu thu hồi start, container còn chạy/không rõ, sai boot đều bị từ chối | Đạt |
| Worker chưa reconcile không nhận start | Đạt |
| Tối đa một runtime chưa có stop proof mỗi profile (ràng buộc DB) | Đạt |

Object store: `chrislusf/seaweedfs@sha256:4e61d15fd35994cb1e43e1e553dff106794841fd9a99ade2fc8c8bfce4d7872d`. Upload được xác minh bằng cách đọc lại bytes và so SHA-256.

## S1.6: fencing với container thật

Tham số rút ngắn để lỗi diễn ra trong vài giây: TTL 12 s, margin 4.0 s, renew mỗi 3.0 s (production 30/8/10). Trang heartbeat ping mỗi 250 ms qua proxy; site ghi `runtime_id` và thời điểm từng ping. Đồng hồ agent: monotonic (macOS host, DEV only); runner: CLOCK_BOOTTIME (Linux VM). Lệch đồng hồ site so với host: -0.002 s. Thời gian chạy 234.2 s. Checksum `report.json`: `40feb1de0876bed8ec1f7d21671e7a9c144eaa740b76fefaccf90bfb523bbf9d`.

**Camoufox** (`ph-runtime-camoufox:dev-arm64`, arm64 native, 234.2 s):

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, đóng, stop proof → Ready | ✓ | renewals=6; state_after_stop="ready" |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=7.02; last_ping_after_fence_s=-0.17; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="ready" |
| Agent bị treo (tương đương SIGSTOP): chỉ còn deadman trong container | ✓ | last_ping_after_runner_deadline_s=0.04; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=7.07; last_ping_after_fence_s=-0.17; coordinator_lease_meanwhile={"state": "active", "renew_sequence": 6}; state_after_proof="ready" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=6.89; last_ping_after_fence_s=-0.23; coordinator_lease_meanwhile={"state": "expired", "renew_sequence": 5}; state_after_proof="ready" |
| `docker pause` container lâu hơn TTL | ✓ | runner_deadman_fired=true; pings_after_unpause=1; state_after_proof="ready" |
| Giả lập host suspend: agent và container cùng đóng băng lâu hơn TTL | ✓ | pings_after_resume=1; second_acquire_while_suspended="lease_held"; state_while_suspended="recovery_required"; state_after_proof="ready" |
| Khởi động lâu hơn một TTL | ✓ | renewals_during_start=6; state_after_stop="ready" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | state_after_proof="ready" |
| Start trùng | ✓ | containers=1; state_after_stop="ready" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["no_lease"]; state_after_proof="ready" |

**fingerprint-chromium** (`ph-runtime-fpchromium:dev-amd64`, amd64 qua giả lập, 263.5 s):

| Kịch bản | Đạt | Số đo |
| --- | --- | --- |
| Bình thường: renew đều, đóng, stop proof → Ready | ✓ | renewals=7; state_after_stop="ready" |
| Mất kết nối tới coordinator (request renew bị rơi) | ✓ | fenced_after_cut_s=8.18; last_ping_after_fence_s=-0.25; second_acquire_during_outage="lease_held"; state_during_outage="recovery_required"; state_after_proof="ready" |
| Agent bị treo (tương đương SIGSTOP): chỉ còn deadman trong container | ✓ | last_ping_after_runner_deadline_s=0.68; runner_deadman_fired=true; second_acquire_during_freeze="lease_held"; state_after_proof="ready" |
| Coordinator renew nhưng ACK bị mất | ✓ | fenced_after_fault_s=7.48; last_ping_after_fence_s=-0.15; coordinator_lease_meanwhile={"state": "active", "renew_sequence": 7}; state_after_proof="ready" |
| ACK về trễ quá deadline | ✓ | fenced_after_fault_s=7.55; last_ping_after_fence_s=-0.22; coordinator_lease_meanwhile={"state": "expired", "renew_sequence": 6}; state_after_proof="ready" |
| `docker pause` container lâu hơn TTL | ✓ | runner_deadman_fired=true; pings_after_unpause=1; state_after_proof="ready" |
| Giả lập host suspend: agent và container cùng đóng băng lâu hơn TTL | ✓ | pings_after_resume=1; second_acquire_while_suspended="lease_held"; state_while_suspended="recovery_required"; state_after_proof="ready" |
| Khởi động lâu hơn một TTL | ✓ | renewals_during_start=6; state_after_stop="ready" |
| Khởi động chậm và mất kết nối giữa chừng | ✓ | state_after_proof="ready" |
| Start trùng | ✓ | containers=1; state_after_stop="ready" |
| Start tới sau stop proof | ✓ | containers_created=0; start_refused=["no_lease"]; state_after_proof="ready" |

Cách đọc: `last_ping_after_fence_s` âm nghĩa là ping cuối của runtime tới site **trước** lúc agent kill container. `second_acquire_*` = kết quả khi thử cấp runtime thứ hai trong lúc sự cố: `lease_held` nghĩa là bị từ chối. `state_*_outage` = trạng thái profile trong lúc sự cố.

## Kết luận

- S1.3: 14/14 kịch bản đạt, gồm các mục vòng 2 yêu cầu: mất ACK của close rồi agent restart, r0, maintenance lease, mất ACK cleanup, checkpoint lỗi liên tiếp rồi reboot.
- S1.6: Camoufox 11/11, fingerprint-chromium 11/11 kịch bản đạt. Trong mọi sự cố, coordinator **không** cấp runtime thứ hai khi chưa có stop proof. Ping cuối tới site nằm trong giới hạn của deadline (agent kill hoặc deadman của runner). Có một ping tới site đúng lúc container được unpause, trước khi deadman đóng browser. Request này của chính runtime cũ, không có runtime khác chạy song song.

## Chưa làm / giới hạn

- Agent chạy trên host macOS nên dùng đồng hồ monotonic. Worker Linux production phải dùng `CLOCK_BOOTTIME`; runner trong container đã dùng.
- Agent ↔ coordinator gọi trực tiếp vào DB (cùng transaction như API sẽ dùng), chưa qua mạng thật. Partition và mất ACK được tiêm ở lớp `Net`.
- Chưa thử: coordinator/DB restart giữa chừng, `kill -9` agent rồi agent mới reconcile container cũ, reboot thật của VM Docker, và network fencing toàn bộ egress. Các mục này cần worker Linux thật (S1b).
- Camoufox chạy arm64 native, fingerprint-chromium chạy amd64 qua giả lập. Cả hai cần chạy lại trên worker x86_64.
- Đây là prototype cho spike. Pipeline commit chưa nối vào sản phẩm cho tới khi M2 mở (ADR-003 + gate).
