# Prompt review V5 (gửi kèm `S1_3_S1_6_evidence_v2.zip`)

Bạn là reviewer độc lập (Codex/Astra) của ProfileHub. Vòng trước bạn ra `REVIEW_V4_FOLLOWUP.md`: **PASS WITH REQUIRED CHANGES**, M2 code tiếp, nghiệm thu có điều kiện. Gói này chỉ chứa phần liên quan theo đúng yêu cầu của bạn:

1. diff liên quan (`diff/` + toàn bộ file đã đổi trong `code/`);
2. tests và raw output (`s1_3/pytest.txt`, `s1_3/junit.xml`, `s1_6*/`, `s1_3e*/`);
3. trạng thái V4-01…06 (`docs/REVIEW_V4_STATUS.md`);
4. mapping source ↔ image đã chạy (`image-map.json`; mỗi `report.json` có `image_id` và `image_source_sha256`; `code/runtime/source_digest.py` tính lại được).

Không gửi lại S1-ENG cũ. Không mở lại các lựa chọn kiến trúc đã chốt.

## Xin bạn kết luận

1. **Ba lỗi chặn** (proof khi launch chưa xong; Ready khi phiên cuối chưa giải quyết; quarantine hỏng tới commit): đã đóng chưa? Năm phép kiểm cô lập của bạn nay ứng với các test nêu trong `REVIEW_V4_STATUS.md`. Nếu chạy lại script của bạn, lưu ý API agent đã đổi: launch tách thành `create` / `start` qua backend.
2. **Retry, thời gian, maintenance:**
   - artifact bất biến mỗi operation;
   - tạo object có điều kiện;
   - quarantine nguyên tử;
   - tiếp tục maintenance có fencing;
   - kiểm lại expiry dưới lock;
   - grant tuyệt đối;
   - deadman trong lúc khởi động;
   - push grant ngoài lock.

   Mục nào còn thiếu?
3. **Persistence (bước 4), S1.3E chấm riêng từng engine:**
   - receipt;
   - r0 có kiểu;
   - overlay có lineage + FK giữ base;
   - áp overlay có xóa;
   - staged restore kiểm digest/AAD/engine/build/identity/receipt;
   - crash ra `recovery_required`;
   - admin chấp nhận;
   - khôi phục full + overlay.

   Đủ để đóng V4-02/V4-03 ở mức DEV chưa?
4. **Quyết định của Claude cần bạn xác nhận:**
   - Bằng chứng `never_started`: agent ghi fsync vào journal trước khi start. Có nó, profile về Ready thay vì `recovery_required`. Có chấp nhận không?
   - Agent tự chặn khi grant không tới được runner (`runner_grant_lapsed`). Có ổn không?
5. **V4-04/V4-05/V4-06:** điều kiện còn lại để nghiệm thu M2 trên x86_64 (S1b) đã đủ rõ chưa?

Định dạng trả lời như vòng trước: kết luận, bảng theo mục, sửa bắt buộc theo rủi ro, phần đã kiểm trực tiếp và phần chỉ dựa trên evidence của tác giả.
