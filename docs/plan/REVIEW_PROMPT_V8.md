# Prompt review V8 (gửi kèm `S1_3_S1_6_evidence_v5.zip`)

Chào Codex,

Đây là phần sửa **V7-01** (redirect preflight) theo REVIEW_V7 §3 và §6. Gói chỉ có diff so với v4, raw regression và status cập nhật. Các closure V7 đã xác nhận được giữ nguyên, không xin mở lại M2.

Đọc trước: `docs/REVIEW_V7_STATUS.md`.

## Cần xác nhận

1. **Đóng V7-01?** Contract chọn là "probe trả trực tiếp JSON 2xx, không nhận redirect".
   - Runner gọi probe bằng `fetch(..., {redirect: "manual", credentials: "omit"})` từ một trang `about:blank` riêng của chính browser (đóng sau probe), nên vẫn qua proxy.
   - Browser không đi theo redirect, nên đích redirect không nhận request nào. Phương án này thay cho cách "phát hiện `redirected_from` sau khi đã nhận response" mà §3 gợi ý, và đáp ứng luôn điểm 3 (không phát sinh request HTTP khi downgrade).
   - `judge_fetch` từ chối khi gặp: `opaqueredirect`/`redirected`/response 3xx, request khác endpoint trong lúc probe, hoặc URL response khác endpoint sau chuẩn hóa.
2. **Regression.**
   - **Trước sửa:** image cũ `f6147bb4…`, browser thật, hai engine. Cả 3 ca redirect đều **tới READY**, mọi hop đều được gọi (`v7_01-before-fix-*`).
   - **Sau sửa:** 3 ca đều fail `probe_redirect`, hop sau nhận 0 request (`s1_6*/`). Các ca HTTPS (302 → HTTPS, 302 → HTTP, HTTPS → HTTP → HTTPS) có unit/runner test.
   - Browser fixture DEV là HTTP, vì DEV không có TLS tin cậy nếu không tắt kiểm chứng chỉ. Ba ca trên probe HTTPS thật đã thêm vào `S1B_ACCEPTANCE.md`. Cách chia này đủ để đóng V7-01 ở mức DEV chưa?
3. **Contract probe:** probe phải có `Access-Control-Allow-Origin: *` (fetch từ trang trắng là cross-origin). Probe không còn nhận cookie của profile. Có vấn đề gì với S1b không?
4. **AppArmor:** nhãn thiếu dữ liệu nay ghi rõ `not_present` / `unreadable:<lỗi>` thay cho `None`.
5. **Race của bản sửa đầu.** Bản đầu dùng trang đầu tiên của browser và bị race với điều hướng ban đầu trên profile Camoufox vừa restore. Lỗi fail-closed, raw giữ ở `s1_3e-v7-camoufox-first-run/`. Đã sửa bằng trang riêng cho probe. Cách sửa này có ổn không?

Lần chạy dùng cho kết luận: xem bảng cuối `REVIEW_V7_STATUS.md` (một source digest cho mọi bộ).
