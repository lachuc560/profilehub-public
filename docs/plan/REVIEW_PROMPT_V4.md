# Prompt review cho Astra (ChatGPT): plan v4 + S1-ENG

Gửi kèm hai file: `ProfileHub_v4_review.zip` (tài liệu) và `S1_ENG_evidence.zip` (bằng chứng chạy). Dán nguyên phần dưới.

---

Bạn là reviewer kỹ thuật cho ProfileHub (công cụ nội bộ quản lý browser profile, 10–20 nhân sự, vài nghìn profile). Vòng 2 đã chốt các hợp đồng lease, fencing, death proof, maintenance và commit. Task v3 (`plan/TASK_V3_REUSE.md`) yêu cầu ba việc: tái sử dụng FoxProfile (Python, MIT), hỗ trợ cả Camoufox và fingerprint-chromium, và làm UI mới.

Chỉ review **phần thay đổi**, không mở lại các issue đã đóng:

1. **ADR-003** (`adr/ADR-003-persistent-profile-snapshot.md`, có diff ngắn so với CLOUD_SYNC_DESIGN v3). Snapshot `full` là thư mục profile của engine, chỉ đóng gói sau clean close, có marker do runner ghi. `overlay` là storage-state khi phiên đang mở. Ready chỉ sau `full` hoặc recovery đã giải quyết. Lease, fencing và maintenance không đổi. Hỏi: có lỗ hổng nào với hợp đồng A-01/A-02 không? Định nghĩa clean close (context đóng không lỗi + không còn process browser + marker; file `lock` của Firefox không dùng làm tiêu chí vì còn lại sau exit 0) có đủ chặt không?
2. **Seccomp cho sandbox browser** (`adr/ADR-002-runtime-images.md`, R-27). Profile mặc định của Docker được nới đúng `clone/unshare/setns/chroot`, kèm `no-new-privileges`, user không phải root, không dùng `--no-sandbox`. Chấp nhận được không, và cần điều kiện gì thêm cho Ubuntu 24.04 (AppArmor)?
3. **Provider contract và chính sách engine** (`adr/ADR-004-engine-provider-contract.md`). Engine cố định, không fallback, gate theo (engine, build, worker class). Identity ghim fail-closed: Camoufox ghim fpgen + config đã resolve + prefs và kiểm drift trước mỗi lần mở; fingerprint-chromium ghim persona + screen.
4. **Bằng chứng S1-ENG** (`S1_ENG_evidence.zip`: `results/report.json`, log, identity, script, Dockerfile, lock, SHA256SUMS). Đây là DEV: Camoufox arm64 native, fingerprint-chromium amd64 giả lập, coordinator/store MOCK. Chấm từng engine riêng: đạt / chưa đạt / pending, và nêu cái gì còn thiếu để mở M2 cho engine đó.
5. **REUSE_MAP** (`REUSE_MAP.md`, `vendor/UPSTREAM.md` trong zip bằng chứng). Phần lấy lại và phần sửa có hợp lý không? Có rủi ro license hay rủi ro hành vi nào còn sót?

Kết luận theo mẫu: PASS / PASS WITH REQUIRED CHANGES / FAIL cho từng mục 1–5, kèm danh sách sửa bắt buộc (ID, mức độ, việc cần làm). Không đề xuất tích hợp dịch vụ giải CAPTCHA bên thứ ba, né hạn chế nền tảng hay tạo tài khoản hàng loạt.
