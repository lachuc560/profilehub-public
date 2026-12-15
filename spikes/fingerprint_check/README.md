# Đo fingerprint thật của profile (bằng chứng, không phải lời hứa)

Công cụ: `check.py`. Mở **đúng nhân fingerprint-chromium 148** với identity do sản phẩm sinh (một seed riêng
cho mỗi profile), tải trang probe, rồi đọc những gì một trang web đọc được. So các profile với nhau để biết
chúng có thật sự là "hai máy khác nhau" hay không.

```bash
FPCHROMIUM_EXECUTABLE_PATH="$PWD/.dev/engines/fpc-148-macos/Chromium.app/Contents/MacOS/Chromium" \
PYTHONPATH=backend backend/.venv/bin/python spikes/fingerprint_check/check.py \
  --profiles 4 --locale vi-VN --timezone Asia/Ho_Chi_Minh
```

`--os` mặc định là hệ điều hành của máy. Trên máy Mac **phải** dùng persona `macos`: persona Windows trên Mac
để lộ thanh cuộn 0 px và font của macOS (đúng như HANDOFF §5 đã ghi), và chính probe sẽ báo
`scrollbar_width`.

## Đo được gì

| Nhóm | Giá trị |
| --- | --- |
| Danh tính | UA, platform, languages, hardwareConcurrency, deviceMemory, timezone, `navigator.webdriver` |
| Nhiễu | `canvasHash` (SHA-256 của ảnh canvas), `audioHash` (probe gốc, 500 mẫu) + `audio_rich` (hash FNV-1a toàn bộ 1 s render) |
| WebGL | vendor + renderer + số extension |
| Dấu tự động hoá | `cdpDetected` (bẫy console.debug + getter stack), WebRTC candidates, `uaData` (client hints) |
| Màn hình | screen, DPR, outer/inner, scrollbarWidth |

Kết quả ghi vào `out/report.json`, kèm bảng `collisions` (cặp profile trùng từng giá trị).

## Kết quả đo 04/11/2026 (Mac này, fpc 148, persona macOS, 6 seed)

| seed | cores | canvas | audio (rich) | WebGL renderer | webdriver | cdp |
| --- | --- | --- | --- | --- | --- | --- |
| 424242 | 8 | `f6fb2316…` | `cc07a752` | Apple M4 | false | false |
| 432161 | 10 | `36909829…` | `a9a4b3ba` | Apple M2 | false | false |
| 440080 | 10 | `f4e86d30…` | `cc07a752` | Apple M4 | false | false |
| 447999 | 8 | `b9c0d2de…` | `3ee4192d` | Apple M2 | false | false |

- **Canvas: 4/4 khác nhau** — nhiễu canvas theo seed hoạt động đúng.
- **WebGL renderer đổi theo seed** (Apple M4 / M2) — đúng như D1 đo.
- **6 seed: canvas 6/6 khác; audio chỉ 4 giá trị khác nhau (2 cặp trùng: 0–2 và 1–4); WebGL renderer 2 giá trị**
  (đúng: một máy Mac chỉ có M2/M4 trong catalog, đó không phải lỗi). Tỉ lệ trùng audio ~1/3 cặp trên cùng máy.
- **`audio_rich` trùng ở cặp 1–3.** Kiểm riêng bằng cách in 5 mẫu float của `OfflineAudioContext` cho thấy
  **ba lần chạy (seed A, seed B, seed A) cho ra từng bit giống nhau**. Nghĩa là với bản fpc 148 này, nhiễu âm
  thanh **không** đi theo seed như canvas; hai profile trên cùng một máy có thể trùng dấu âm thanh.
- `navigator.webdriver` = false, `cdpDetected` = false, WebRTC không lộ IP nội bộ trong lần đo này.
- UA giống nhau giữa các profile — **bình thường và đúng**: người thật dùng cùng một bản Chrome cũng gửi cùng UA.
  Chỉ canvas/WebGL/audio/font mới cần khác.

## CreepJS (đo 04/11/2026, `--creepjs`)

Harness mở luôn https://abrahamjuliot.github.io/creepjs/ và đọc phần **khách quan** của điểm tin cậy
(CreepJS tự nói phần "crowd-blending" cần server của họ, nên bỏ ra ngoài):

| seed | lies | trash | headless | stealth | kết luận |
| --- | --- | --- | --- | --- | --- |
| 424242 (macOS persona, headless) | 0 | 2 (`suspicious gpu`, `suspicious capabilities`) | [] | [] | **flagged** |

- Không có "lie" nào và không bị gắn cờ headless/stealth — phần lớn tín hiệu khớp nhau.
- Hai mục trash là **bộ tham số WebGL không khớp thiết bị thật nào CreepJS từng thấy**. Đây đúng là
  điều repo ShardBrowser/HeroV ghi trong `creepjs-findings.md`: CreepJS so **bộ tham số số** (không chỉ
  chuỗi renderer) với allow-list ~300 thiết bị thật; bộ sinh ra thì bị gắn cờ.
- `likeHeadless` có các mục do chạy headless (`noTaskbar`, `hasVvpScreenRes`, `prefersLightColor`) — chạy
  có cửa sổ sẽ khác; cần đo lại headed trước khi kết luận.
- Việc phải làm: đo trên máy Windows thật với persona Windows (GPU thật của máy), rồi thử
  `--disable-spoofing=gpu` (fpc 144+) để chuỗi renderer và tham số cùng đến từ GPU thật.

## Vì sao điều này quan trọng

Canvas + WebGL + font là ba tín hiệu nặng nhất khi một nền tảng (eBay/Etsy/Poshmark/Facebook) so hai phiên.
Audio là tín hiệu nhẹ hơn nhưng vẫn là một dây nối. Hiện tại: canvas và WebGL ổn, **audio chưa ổn** — đã ghi
vào `docs/HANDOFF.md` §5 và `docs/ENGINE_STATUS.md` để không ai tưởng là đã xong.

Hướng xử lý, theo thứ tự đáng thử:

1. Thử bản fpc 150 có cùng cờ: nếu 150 đã sửa audio theo seed và lỗi emoji (28/30 lần crash) được vá thì nâng
   cấp; cổng kiểm là `spikes/engine_checks/emoji_crash.py` + script này.
2. Nếu 150 vẫn vậy: thêm nhiễu audio mức JS (`add_init_script` vá `OfflineAudioContext.startRendering`) —
   chấp nhận rủi ro bị phát hiện vì hàm không còn "native", nên chỉ bật khi cần cho một nền tảng cụ thể.
3. Không làm gì thêm và nói đúng: audio là dấu dùng chung theo máy, giảm rủi ro bằng proxy riêng + hành vi
   đăng nhập thật, không hứa "không trùng gì cả".
