# ProfileHub trên Camofox — bộ plan theo brief V4 (v2, sau review vòng 1)

Ngày: 09/10/2026. Trạng thái:

- Review vòng 1: PASS WITH REQUIRED CHANGES (`REVIEW_ROUND1.md`); đã sửa 15 mục.
- Review vòng 2: **PASS WITH REQUIRED CHANGES** (`REVIEW_ROUND2.md`). 11/15 đóng hoàn toàn; phần còn lại của A-01/A-02/A-08/A-13 **đã tích hợp ở bản v3 này**. M2 mở có điều kiện (S1.1/S1.3/S1.6 đạt), M3 sau Gate 1 + S1.4; không cần review kiến trúc vòng 3.
- **Phần Cloudflare** (thêm sau khi gửi bản vòng 2) **chưa được review**: gửi `CLOUDFLARE_DIFF_FOR_REVIEW.md` để duyệt riêng.
- Làm ngay: Gate 0, S1, M1 phần độc lập.
- **Spike S1.1 (S1a, arm64 dev):** review lần đầu (`REVIEW_S1_1.md`) cho PARTIAL vì geolocation và thiếu dữ liệu gốc. Đã chạy lại 09/10/2026 với hai origin. Kết quả: geolocation trên secure context (`http://127.0.0.1`) trả đúng tọa độ ở 9/9 lần, lệch 0°; origin non-secure bị chặn đúng chuẩn W3C. Kỳ vọng/thực tế lệch 0; fail-closed 4/4, không còn process browser sau khi từ chối. Bằng chứng: `spike_evidence/S1_1_REPORT.md` + `S1_1_evidence.zip` (dữ liệu gốc, log, script, patch, fixture, SHA256SUMS). Production x86_64 vẫn NOT QUALIFIED.
- Chưa có gate nào pass.

## Thông tin người dùng đã chốt (09/10/2026)

| Câu hỏi | Trả lời | Hệ quả trong plan |
| --- | --- | --- |
| Hạ tầng, ngân sách, domain | Ngân sách không giới hạn; tool nội bộ; **muốn dùng Cloudflare tối đa** (có domain khi cần). Dashboard vẫn **private** (chỉ qua Access); chỉ probe exit IP là endpoint public | Lên Cloudflare: R2 (lưu phiên/backup), Access + Tunnel (nhân sự đăng nhập HTTPS, không cài app), Worker (probe IP). **Browser vẫn chạy trên VPS Linux**, vì Workers không chạy được Firefox; Cloudflare Containers được thử ở spike S1.8 (IMPLEMENTATION_PLAN §2.0) |
| Quy mô | **Vài nghìn profile, 10–20 nhân sự** | Worker pool nhiều máy, giới hạn slot, tự đóng runtime bỏ quên, bulk tạo profile/proxy, bảng phân trang phía server |
| Việc đầu tiên | **Đăng nhập tài khoản trước, automation để sau** | **Phase 1 = đăng nhập tay + giữ phiên + team.** Runner/lịch/ChallengeManager chuyển sang Phase 2 |

## Executive summary

1. Tool nội bộ quản lý vài nghìn profile cho 10–20 nhân sự. Gồm control plane (TypeScript, Postgres, object storage) và **pool worker Linux** đặt gần nhân sự (đề xuất Singapore). Nhân sự vào tool qua mạng riêng; identity không phụ thuộc máy người xem.
2. Camofox (SHA `39c8209`, v1.18.1) là runtime: **mỗi profile đang mở = một container Camofox riêng**, khởi động khi cần, tự đóng khi bỏ quên, vì fingerprint và proxy nằm ở cấp process (đã đọc code và chạy thử).
3. Upstream random fingerprint mỗi lần mở (đã test). Ghim cấu hình làm 17 trường ổn định qua 3 lần mở (đã test ở cấp thư viện). Canvas không ổn định, ghi là giới hạn.
4. Fork nhỏ gồm P1 ghim identity/managed mode và P3 quyền file; P2 là regression test xác nhận `geoip:false` không fallback. Plugin `profilehub-sync` xử lý export/health theo contract; phần Camofox còn lại tái sử dụng. Không có gói hosted chính thức để mua.
5. Proxy một-một:
   - preflight + probe trong context;
   - network policy chặn đi trực tiếp;
   - WebRTC chặn mặc định.

   Phiên = storageState mã hóa:
   - revision cấp khi commit (idempotent theo `operation_id`);
   - Ready chỉ khi bản cuối đã commit và browser đã dừng.

   Lease + deadline + deadman, và **không tự failover** khi chưa chắc runtime cũ đã dừng. Chuyển quyền có barrier cắt đường nhập liệu cũ.
6. **Phase 1 (làm trước):**
   - Profile/Proxy Manager có bulk;
   - vault tài khoản (mật khẩu, mã 2FA) có quyền xem riêng;
   - mở profile và đăng nhập tay qua màn hình từ xa;
   - lưu phiên lên cloud;
   - chuyển quyền giữa nhân sự;
   - import cookie (thử trước trên vài tài khoản);
   - pilot đăng nhập trên Facebook/eBay/TikTok/Etsy bằng tài khoản test.
7. **Phase 2:** runner script, lịch, batch, API token, ChallengeManager cho job tự động.
8. Challenge khi đăng nhập tay do nhân sự tự xử lý trong profile. **Không tích hợp dịch vụ giải CAPTCHA bên thứ ba.**
9. Core không phụ thuộc nền tảng nào. Các nền tảng hiện là Unverified cho tới khi pilot có evidence.
10. Thứ tự:
    - **Phase 1:** review vòng 2 → S1 (Docker Mac = dev; VPS x86_64 = quyết định) → M1 → Gate 1 → 1B → pilot nhỏ → Gate 4A → Gate 4-P1 → rollout từng nền tảng.
    - **Phase 2:** automation.

Bảng chọn tính năng từ GoLogin/Multilogin/Dolphin Anty ở **TEAM_APP_SPEC §2**.

## Tài liệu

| File | Nội dung |
| --- | --- |
| [REVIEW_PROMPT_CHATGPT.md](REVIEW_PROMPT_CHATGPT.md) | **Cách gửi ChatGPT review** (prompt vòng 1 và vòng 2) |
| [REVIEW_ROUND1.md](REVIEW_ROUND1.md) | Kết quả review vòng 1 (Astra/Codex) |
| [CHANGES_FROM_REVIEW.md](CHANGES_FROM_REVIEW.md) | Từng mục A-xx đã sửa ở đâu, sửa thế nào |
| [REPO_AUDIT.md](REPO_AUDIT.md) | SHA/version/license, 11 câu hỏi, capability, phát hiện F-xx, chưa kiểm U-xx |
| [TEAM_APP_SPEC.md](TEAM_APP_SPEC.md) | Scope theo phase, bảng chọn tính năng, quyền, màn hình, luồng operator |
| [CLOUD_SYNC_DESIGN.md](CLOUD_SYNC_DESIGN.md) | Identity/version, runtime, revision, lease/fencing, handoff, phục hồi |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | Kiến trúc, fork boundary, data model, state machine, milestone theo phase, chi phí, rủi ro |
| [CHALLENGE_HANDLING.md](CHALLENGE_HANDLING.md) | Challenge khi đăng nhập tay (Phase 1) và trong job (Phase 2), định nghĩa Cloudflare |
| [PLATFORM_COMPATIBILITY.md](PLATFORM_COMPATIBILITY.md) | Pilot đăng nhập theo nền tảng (hiện tất cả Unverified) |
| [OPUS_TASK.md](OPUS_TASK.md) | Giao việc triển khai: spike trước, gate, quy tắc dừng |
| [spike_evidence/](spike_evidence/) | Script + kết quả spike đã chạy thật trên macOS |
