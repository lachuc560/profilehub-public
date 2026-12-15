# Prompt review V6 (gửi kèm `S1_3_S1_6_evidence_v3.zip`)

Bạn là reviewer độc lập (Codex/Astra) của ProfileHub. Vòng trước bạn ra `REVIEW_V5.md`: PASS WITH REQUIRED CHANGES, tiếp tục M2, còn V5-01…04. Gói này theo đúng yêu cầu V5 §7.4:
- diff tập trung so với gói v2 (`diff/`);
- raw output regression (`s1_3/`, `s1_3e*/`, `s1_6*/`);
- báo cáo bị ảnh hưởng (`REPORT.md`, `docs/REVIEW_V5_STATUS.md`);
- ID engine/image/source để nối với evidence cũ (`image-map.json`);
- toàn bộ cây source đầu vào của image tại `src/`, để tính lại nhãn: `cd src && python3 runtime/source_digest.py` (V5 §5 ghi là chưa tính lại được).

Xin bạn kết luận:

1. **V5-01:** mọi đường close (HTTP, SIGTERM, deadman, crash, launch lỗi) qua một barrier; close khi đang khởi động không bao giờ ghi receipt; startup không settle thì container kết thúc, không có CLOSED. Receipt bắt buộc version, boot, identity. Đã đóng chưa?
2. **V5-02:** `never_started` chỉ từ bằng chứng dương tính: coordinator chưa từng cấp grant (`first_granted_at`, migration 0005), hoặc journal + không quan sát mâu thuẫn. Proof từ agent instance cũ bị từ chối. Nhóm tiến trình cũ chỉ bị kill khi cùng boot và PID chưa bị dùng lại. Đã đóng chưa?
3. **V5-03:** bảng loại snapshot ở registration và commit (tái hiện của Astra nay là test trên Postgres thật); guard restore trong `agent/restore.py`; `unpack` có staging, kiểm build, tính lại digest nội dung, giới hạn; `pack` bound receipt, volume chỉ-đọc. Đã đóng chưa?
4. **V5-04:**
   - blocked là lỗi, có đọc lại sau khi áp;
   - áp overlay ở launch riêng: xóa toàn bộ localStorage/IndexedDB của bản full, service worker bị chặn, quét đĩa tìm origin thừa;
   - cổng mạng: STARTED → nối mạng → preflight proxy → READY.

   S1.3E có ca xóa cả database, xóa cả origin, kết nối giữ database, service worker trên origin an toàn (loopback trong container). Có đủ để đóng V4-02/V4-03 ở mức DEV không?
5. **Quyết định của Claude cần xác nhận:**
   - **Xóa hết rồi áp lại:** overlay là nguồn duy nhất của localStorage/IndexedDB khi khôi phục, nên Cache API của Chromium trong `Default/WebStorage` cũng bị xóa theo.
   - **Launch thêm một lần khi khôi phục có overlay:** chỉ ở lần khôi phục sau crash. Có ổn không?
6. **Sandbox:** `/ph/sandbox` cho thấy fingerprint-chromium chạy qua giả lập amd64 không có Seccomp-BPF ("NOT adequately sandboxed"), còn Camoufox native có. Em ghi là chưa đạt và chờ x86_64 native. Có cần thêm gì cho gate S1b không?
7. **Còn lại cho S1b:** danh sách ở `REVIEW_V5_STATUS.md` đã đủ thành acceptance evidence chưa?

Định dạng trả lời như vòng trước.
