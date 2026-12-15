# ShardBrowser / HeroV Browser — đọc để lấy gì, bỏ gì (04/11/2026)

Nguồn: https://github.com/phuducnguyen/ShardBrowser. Đọc bằng clone nông + đọc code/docs, không chạy thử app.

## 1. Nó là gì

| | |
| --- | --- |
| Tên | HeroV Browser (repo `ShardBrowser`), "anti-detect browser for teams that run many accounts" |
| Stack | Tauri 2 (Rust + TypeScript), engine Chrome tải riêng (~150 MB) + engine Camoufox (Firefox) tuỳ chọn |
| Nền tảng | **Windows x64** (bản cài chưa ký); macOS/Linux "planned" |
| Giấy phép | Launcher MIT; Camoufox MPL-2.0 (tải nguyên bản); dữ liệu điện thoại lấy từ ManyFaces (**không có giấy phép**) và Apify (Apache-2.0) |
| Trạng thái | Bản đầu, 0 sao, 1.031 file, commit cuối 22/10/2026. Tự khai: Windows sạch CreepJS 3/3; Android "experimental" |
| Mô hình | Chạy local trên một máy Windows, profile lưu trong `%APPDATA%`, có local API + MCP + CDP |
| Khác biệt với mình | Họ: launcher + engine riêng, một máy. Mình: control plane + agent trên máy nhân viên, snapshot mã hoá lên S3, lease/fencing, audit, RBAC |

## 2. Cái đáng lấy (đã kiểm giấy phép)

1. **Cách đo CreepJS và ngưỡng chấp nhận.** `docs/references/creepjs-findings.md`: CLEAN = `lies = 0`,
   `trash` rỗng, không cờ headless/stealth; đọc thẳng `window.Fingerprint`. Mình đã cài vào
   `spikes/fingerprint_check/check.py --creepjs` (MIT, chỉ là phương pháp).
2. **Kết luận về WebGL — quan trọng nhất.** CreepJS so **bộ tham số số** của WebGL với allow-list ~300 thiết bị
   thật, không so chuỗi renderer. Bộ nào không trùng → `suspicious gpu` + `suspicious capabilities`.
   Đo trên máy mình: đúng 2 mục trash này, lies = 0. Nghĩa là "giả GPU bằng chuỗi" vô ích; muốn qua thì
   tham số phải của thiết bị thật (hoặc của chính máy đang chạy).
3. **Thiết kế "device-first"**: chọn máy trước (OS, đời máy, GPU), form hiện ngay "what sites will see", rồi mới
   tạo. Mình đang có bước "Xem lại" — có thể nâng thành chọn máy trước cho profile Windows.
4. **API + MCP + CDP**: họ mở local API, MCP server cho AI và trả **CDP endpoint** cho từng profile
   (`openapi.yaml` 2.000 dòng). Đây là chỗ mình thiếu: automation (Playwright/Selenium) cần CDP; runner của
   mình đã có control API nội bộ, thêm `--remote-debugging-port` là làm được.
5. **Văn hoá bằng chứng**: mỗi kết luận kèm file đo, có cả mục "limits of this evidence". Trùng cách mình đang làm.

## 3. Hệ thống Android của họ — có, nhưng đọc kỹ con số

- Dữ liệu: `src-tauri/src/camoufox/data/phones.json` — **12 máy có tên** (Pixel 6, Samsung, Xiaomi…) + **102 máy
  sinh tự động**; mỗi entry: tên, `width/height`, `dpr`, phiên bản Android, `gpuVendor/gpuRenderer`, `cores`;
  thêm 9 font Android. Áp qua Camoufox: cửa sổ cỡ điện thoại, touch, thanh cuộn ẩn.
- **Chính họ đo ra là bị gắn cờ**:
  - scanbrowser.net: Hardware/Browser/Network OK nhưng **Software = anomaly** trên mọi điện thoại; đã loại trừ
    múi giờ, font, touch, thanh cuộn → kết luận "cần dữ liệu máy thật".
  - CreepJS: **`suspicious gpu` + `suspicious capabilities`** (50/50 máy Android), 1 lie (pixel ratio).
  - Audio: đã ổn ("not lied"). `pointer: coarse` không bị checker nào đọc.
- Kết luận của họ: **không thể sinh tham số WebGL của GPU điện thoại**; chỉ máy thật (hoặc thuê máy thật) mới có.
  Họ cũng dẫn Damru (Redroid + vá driver): tác giả tự nhận "không có giải pháp mô phỏng GPU mobile thật trên x86_64",
  và chỉ đạt 44% likeHeadless.
- Giấy phép dữ liệu: phần "named phones" lấy từ **ManyFaces — không có giấy phép** ⇒ **không copy**. Phần generated
  từ Apify (Apache-2.0) thì dùng được nếu cần, nhưng giá trị thấp vì đều bị gắn cờ.

**Nghĩa là:** "hệ thống Android" của họ là *profile giả lập điện thoại trên Firefox* — đủ để nhìn như mobile với
người xem thường, **không** đủ qua kiểm tra của app ngân hàng/Play Integrity hay các site soi WebGL. Đúng với kết luận
trong `docs/plan/CLOUD_PHONE_OPTIONS.md` của mình.

## 4. Quyết định cho ProfileHub

| Nhu cầu | Làm gì |
| --- | --- |
| Đăng nhập web eBay/Etsy/Poshmark/Facebook trên máy nhân viên | **Profile desktop như hiện tại** — không cần Android; mobile chỉ là cosplay |
| Cần "trông như điện thoại" cho vài luồng web | Có thể thêm chế độ phone cho Camoufox sau này, chấp nhận bị gắn cờ Software/WebGL; **không** dùng cho tài khoản chính |
| App bắt buộc Play Integrity (TikTok Shop app, ngân hàng…) | **Máy thật** (điện thoại cũ + scrcpy) hoặc **cloud phone thật** (GeeLark…) |
| Tự dựng Android trên VPS | Không làm: redroid cần privileged (trái `AGENTS.md`), GPU mobile không có, integrity trượt |

## 5. Việc nên làm tiếp, theo thứ tự

1. **CDP endpoint cho mỗi lần mở profile** (lấy ý tưởng từ họ, code mình tự viết): runner thêm
   `--remote-debugging-port`, agent trả endpoint qua API; dùng cho Playwright/Selenium khi cần thao tác hàng loạt
   (đăng listing, tải báo cáo) — không phải bot hành vi.
2. **Đo CreepJS trên máy Windows thật** với persona Windows; thử `--disable-spoofing=gpu` (fpc 144+) để chuỗi và
   tham số cùng đến từ GPU thật, xem có hết `suspicious gpu` không.
3. **Device-first trong form tạo profile**: hiện "what sites will see" ngay khi chọn OS/máy — mình đã có phần lớn
   dữ liệu, chỉ cần đổi thứ tự hiển thị.

## 6. Không lấy

- Engine của họ (không rõ nguồn gốc bản Chrome đóng gói) và dữ liệu ManyFaces (không giấy phép).
- Câu marketing "invisible to anti-bot": tài liệu của chính họ ghi ngược lại (Android bị gắn cờ).
- Mô hình lưu profile local một máy: mình cần snapshot mã hoá + lease + audit cho nhiều máy.
