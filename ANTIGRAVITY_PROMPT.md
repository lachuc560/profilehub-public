# Prompt cho Google Antigravity — tiếp nhận ProfileHub

Dán toàn bộ file này vào Antigravity ở đầu phiên làm việc. Nó là brief, không phải tài liệu tham khảo:
Antigravity phải đọc repo trước khi sửa, và phải giữ nguyên các luật ở mục 3.

---

## 1. Bối cảnh

Repo: `ProfileHub` — công cụ quản lý profile chống nhận diện (antidetect browser manager) cho nội bộ công ty,
tương đương Dolphin Anty / GoLogin / Multilogin nhưng tự dựng. Người dùng cuối là nhân viên vận hành nhiều tài khoản
trên eBay / Etsy / Poshmark / Facebook / TikTok. Chủ dự án là Sabo (người Việt, xưng "anh"), agent xưng "em",
báo cáo bằng tiếng Việt, ngắn, có bảng, kết thúc bằng danh sách việc chỉ anh ấy làm được.

Kiến trúc: control plane FastAPI + Postgres + object store S3; agent chạy trên máy từng người, mở
`fingerprint-chromium 148` bằng Playwright với persona riêng (1 seed/profile), proxy riêng, snapshot mã hoá
(AES-256-GCM, DEK bọc bằng master key) lên S3 hoặc thư mục local.

## 2. Trạng thái hiện tại (20/11/2026)

- pytest: **631 passed, 21 skipped** (cần Docker `ph-pg-dev` + `ph-s3-dev` đang chạy).
- macOS: `build/ProfileHub.app` chạy được, cửa sổ WKWebView, có icon.
- Windows: `build/ProfileHub-Setup-0.1.0.exe` (55 MB) cài được, chế độ local tự tạo key + tự chạy PostgreSQL,
  `health 200` sau ~3 giây trong VM. **Chưa test GUI trong phiên desktop.**
- Đã sửa lỗi rò IP qua WebRTC (browserleaks: No Leak).
- Còn bị CreepJS gắn cờ `suspicious gpu` / `suspicious capabilities` (bộ tham số WebGL không khớp thiết bị thật).

Đọc `docs/HANDOFF_2026-11-20.md` để có bảng đầy đủ "đã làm / chưa làm", và `AGENTS.md` cho luật cứng.

## 3. Luật cứng — không được vi phạm

1. Không in, log, commit hay dán vào chat: mật khẩu, token, cookie, master key, khoá S3, mã TOTP.
   Bí mật dev ở `.dev/` (mode 600, đã gitignore).
2. Không tắt kiểm TLS, không `--no-sandbox`, không container privileged/SYS_ADMIN.
3. Identity, preflight, restore đều **fail-closed**: thiếu thì từ chối mở, không đoán.
4. Không dùng dịch vụ giải CAPTCHA; không bot giả hành vi người; không đăng bài bằng điều khiển trình duyệt
   (chỉ qua API chính thức).
5. Không đổi lặng lẽ các bất biến đã review: lease, fencing token, death proof, receipt đóng sạch, staged restore,
   DEK theo operation. Muốn đổi → viết ADR mới trong `docs/adr/`.
6. Migration chỉ thêm mới, số tiếp theo là `0019_*.sql`; không sửa migration cũ.
7. Comment/docstring tiếng Anh; tài liệu `docs/` tiếng Việt; UI tiếng Việt.
8. Chỉ commit khi chủ dự án yêu cầu.

## 4. Việc cần làm ngay (theo thứ tự ưu tiên)

### P0 — Windows GUI end-to-end (1 ngày)
1. Trong Windows 11 (Parallels), đăng nhập desktop, chạy `C:\Users\<user>\AppData\Local\Programs\ProfileHub\ProfileHub.exe`.
2. Xác nhận cửa sổ WebView2 hiện dashboard, đăng nhập bằng `%LOCALAPPDATA%\ProfileHub\login.txt`.
3. Tạo profile (preset tuỳ ý), mở bằng engine fpc Windows, kiểm whoer.net hiện IP đúng.
4. Nếu lỗi: ghi log `%LOCALAPPDATA%\ProfileHub\app.log` + `postgres.log`, sửa, thêm test.
Tiêu chí xong: ảnh chụp cửa sổ profile đang mở + health 200 + test mới cho lỗi đã sửa.

### P1 — Roaming hai máy thật (nửa ngày)
1. Trên macOS: đăng nhập Facebook trong profile `AU · eBay Sydney 01` (roaming bật).
2. Đóng profile → kiểm snapshot `final_committed`.
3. Trên Windows: mở **cùng profile** → xác nhận còn đăng nhập, và cookie `datr` **không đổi**.
4. Nếu đổi → soi `runtime/portable.py` và staged restore.

### P2 — Checkpoint định kỳ cho desktop (nửa ngày)
Hiện chỉ đóng sạch mới snapshot. Thêm checkpoint theo `checkpoint_every_s` cho agent native (giống server runtime),
dùng `storage-state/v1`, và test crash giữa phiên.

### P3 — CDP endpoint (1 ngày)
Mỗi lần mở profile, mở thêm một cổng debug cục bộ (chỉ 127.0.0.1, có token) để Playwright/Selenium bám vào.
Không dùng để đăng bài tự động; dùng cho tác vụ người dùng yêu cầu (tải báo cáo, kiểm trang).

### P4 — Publishing qua API chính thức (2–3 ngày)
Meta Graph API + TikTok Content Posting API. Không điều khiển trình duyệt. Cần app/token của chủ dự án.

## 5. Cách kiểm chứng (bắt buộc trước khi báo xong)

```bash
docker start ph-pg-dev ph-s3-dev
cd profilehub/backend && PYTHONPATH=. .venv/bin/python -m pytest -q      # phải 631 passed, 21 skipped
cd ../web && pnpm build                                                   # phải pass
python3 ../scripts/build_app_macos.py                                     # phải ra .app
```

Nếu sửa hành vi mở/đóng profile: chạy lại E2E
`spikes/desktop_d3/e2e.py` (18 bước) trước khi báo xong.

## 6. Bẫy đã gặp (đừng lặp lại)

- **File migration trùng** kiểu `0001_m1_core 2.sql`: runner sắp theo tên nên chạy cả hai → `DuplicateTable`.
  Đã xoá 16 file; nếu copy file trong `migrations/`, kiểm lại ngay.
- Test đỏ hàng loạt sau khi nghỉ lâu: container Postgres đã Exited → `docker start ph-pg-dev ph-s3-dev`.
- macOS: WKWebView cần `NSAppTransportSecurity → NSAllowsLocalNetworking`; master key không được nằm trong
  `~/Documents` (TCC chặn, app treo).
- Windows: không có POSIX mode (đừng kiểm 0600); console có thể là cp1252 (đừng `print()` tiếng Việt);
  Setup.exe không ghi đè được khi PostgreSQL đang chạy (phải `pg_ctl stop` trước).
- `fingerprint-chromium` bỏ qua `--force-webrtc-ip-handling-policy`; chính sách WebRTC chỉ ghi được vào
  `Default/Preferences` (`set_webrtc_policy`).

## 7. Định nghĩa "xong"

- Có test cho mọi thay đổi hành vi; không có test thì không tính là xong.
- Báo cáo bằng tiếng Việt: việc đã làm, bằng chứng (số test, ảnh, log), việc còn lại, và **những gì chỉ chủ dự án
  làm được** (ví dụ: cung cấp proxy thật, tài khoản test, quyết định mua cloud phone).
