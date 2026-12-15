# ADR-005: Kênh worker ↔ coordinator, xác thực worker, khóa dữ liệu

Trạng thái: **Đề xuất, đang làm** (10/10/2026, M2). Sẽ gửi review cùng bằng chứng S1b.

## Bối cảnh

- Plan chỉ ghi: "agent nối ra control plane qua mạng riêng; control plane gọi agent qua kênh đó" (`IMPLEMENTATION_PLAN.md` §1). Chưa chốt giao thức, xác thực hay cách giao lệnh.
- Hôm nay agent gọi thẳng các hàm `coordinator/core.py` trong một transaction DB (chỉ đủ cho DEV/spike).
- Snapshot đang được seal bằng **master key**. Nếu worker làm việc này thì worker phải giữ master key, cũng là khóa của vault. Một worker bị chiếm sẽ lộ toàn bộ credential.

## Quyết định

1. **Worker luôn kết nối ra.** Coordinator có một ASGI app riêng cho worker (`create_worker_app`), nghe trên listener riêng của mạng nội bộ. App này không gắn vào API của nhân sự, và không bao giờ publish qua Cloudflare Access hay Internet. Worker không mở cổng nào. Production chạy HTTPS trên mạng riêng/tunnel, kiểm chứng chỉ đầy đủ.
2. **Xác thực:** mỗi worker có một token ngẫu nhiên 32 byte.
   - Coordinator chỉ lưu SHA-256 của token (`worker_credential`), có thu hồi và xoay vòng.
   - Admin tạo token bằng CLI, ghi ra file mode 600; không in ra màn hình, không gửi qua chat.
   - Mỗi request mang `Authorization: Bearer`. Server suy ra `worker_id` **từ token**, không tin `worker_id` client gửi.
   - Mọi lệnh theo runtime/operation đều kiểm runtime đó thuộc đúng worker đã xác thực.
3. **Giao lệnh bằng long-poll.** Worker gọi `POST /worker/v1/poll` (chờ tối đa ~20 s) để nhận lệnh `start`/`stop`/`checkpoint` dành cho nó.
   - Lệnh nằm trong bảng `worker_command` của Postgres (không Redis, ADR-001).
   - Poll cũng là heartbeat: cập nhật `last_seen_at`.
   - Lệnh idempotent theo `command_id`. Nhận lệnh không có nghĩa đã làm: kết quả đi qua các lời gọi coordinator (renew, activate, confirm_stop…).
4. **Ánh xạ 1-1 với `coordinator/core.py`.** Mỗi endpoint gọi đúng một hàm core trong một transaction, giữ nguyên ngữ nghĩa và tính idempotent đã review (lease, fencing, receipt, data_state). `CoordinatorError(code)` trả về HTTP 409 `{code}`, và client dựng lại đúng exception. Lỗi mạng hay 5xx là "coordinator không trả lời": agent xử lý như mất kết nối (không renew được thì deadline tự hết, không bao giờ tự gia hạn).
5. **Khóa dữ liệu theo operation.** Worker không bao giờ giữ master key.
   - Khi worker bắt đầu một operation dữ liệu (checkpoint/close/initial), coordinator **cấp artifact** cho nó: `snapshot_id`, `object_key`, một DEK ngẫu nhiên (chỉ gửi qua kênh worker), và envelope có DEK đã bọc bằng master key.
   - Bản ghi cấp phát là bất biến (`operation_artifact`). `register_snapshot` qua kênh worker bắt buộc khớp snapshot_id, key và DEK đã bọc.
   - Khi restore, coordinator mở DEK của đúng các snapshot trong kế hoạch restore. Chỉ cho worker đang giữ lease của profile đó.
   - Worker bị chiếm chỉ lấy được DEK của các profile đang được giao cho nó.
6. **Object store qua URL ký sẵn.** Worker không có credential của object store.
   - Coordinator ký URL `HEAD`/`PUT`/`GET` cho đúng `object_key` của artifact, hết hạn sau 15 phút. Worker giữ `If-None-Match: *` khi PUT và kiểm digest đọc lại như pipeline hiện tại.
   - Không có URL `DELETE`. GC chỉ chạy ở coordinator (M6).
7. **DEV/spike giữ adapter DB trực tiếp.** `DbCoordinator(tx)` dùng chung interface `CoordinatorClient` với `HttpCoordinator`. Test và spike S1.3E/S1.6 tiếp tục chạy; `HttpCoordinator` có test riêng qua worker app thật.

## Hệ quả

- Thêm migration: `worker_credential`, `worker_command`, `operation_artifact`, cột worker cho image digest và heartbeat.
- `Agent` nhận `CoordinatorClient` thay cho `tx`. Pipeline có thêm đường seal bằng DEK được cấp, tách khỏi đường dùng master key (chỉ còn ở coordinator và DEV).
- Remote view (M3) đi chung kênh này, có xác thực riêng cho từng phiên điều khiển.
- Rủi ro còn lại:
  - Worker bị chiếm vẫn đọc được phiên của profile đang chạy trên nó (bản chất của việc chạy browser).
  - Token worker lộ: xử lý bằng thu hồi, và lệnh chỉ đi tới worker đã xác thực.
