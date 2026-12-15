# Cách nhờ ChatGPT review plan (vai Astra)

## Các bước

1. Mở ChatGPT, tạo **cuộc trò chuyện mới**. Chọn model mạnh nhất có chế độ suy nghĩ (Thinking) và **bật tìm kiếm web**, để nó tự đọc repo GitHub đối chiếu.
2. Đính kèm file **`camofox_profile_tool_review.zip`**, nằm cạnh thư mục `camofox_profile_tool` (trong thư mục Facebook Reel). Zip gồm:
   - brief V4 (`00_BRIEF_V4.md`);
   - toàn bộ 8 tài liệu plan;
   - script và kết quả spike.

   Nếu ChatGPT không mở được zip thì tải lên từng file `.md` và 3 file `*-results.json` trong `spike_evidence/`.
3. Dán **Prompt vòng 1** ở dưới và gửi.
4. ChatGPT trả lời xong: anh **copy toàn bộ câu trả lời** gửi lại cho em. Hoặc lưu thành `REVIEW_ROUND1.md` trong thư mục `camofox_profile_tool` rồi báo em.
5. Em sửa plan theo review và ghi `CHANGES_FROM_REVIEW.md`.
   - Nếu kết quả là **PASS** hoặc **PASS WITH REQUIRED CHANGES** mà phần sửa không đụng Gate 1/1B: em bắt đầu code Phase 1 luôn (spike S1a chạy trên Docker máy anh).
   - Nếu là **FAIL**, hoặc sửa đụng phần lõi: em sửa xong anh gửi **Prompt vòng 2** cho ChatGPT, rồi em mới code.

Trong lúc chờ review, anh chuẩn bị song song (chỉ cần khi tới bước S1b/pilot, không chặn S1a):

- 1 VPS Linux Ubuntu 24.04 **x86_64**, khoảng 16 vCPU / 64 GB RAM, ở **Singapore**. Thêm SSH key của máy này vào VPS; em sẽ đưa public key khi cần.
- 2 proxy test cùng loại anh đang dùng.
- 2–3 tài khoản **test** mỗi nền tảng (không phải tài khoản chính).

Proxy và mật khẩu **không gửi qua chat**. Em sẽ hướng dẫn anh tự dán vào một file bí mật trên máy.

---

## Prompt vòng 1 (dán nguyên khối)

```
Bạn là Astra, reviewer kiến trúc độc lập. File zip đính kèm gồm: brief V4 (00_BRIEF_V4.md, phần A là yêu cầu, phần B là chuẩn review), plan của Claude (README, REPO_AUDIT, TEAM_APP_SPEC, CLOUD_SYNC_DESIGN, IMPLEMENTATION_PLAN, CHALLENGE_HANDLING, PLATFORM_COMPATIBILITY, OPUS_TASK) và spike_evidence (script + kết quả đã chạy thật trên macOS).

Review plan trước khi bắt đầu code. Làm đúng phần B của brief V4, cộng các thông tin người dùng đã chốt sau brief:
- Ngân sách không giới hạn. Tool nội bộ, không public, chưa cần domain (cần thì có).
- Vài nghìn profile, 10–20 nhân sự.
- Việc đầu tiên là đăng nhập tài khoản trên profile. Automation để sau (plan đã chia Phase 1 / Phase 2).

Cách làm:
1. Đọc hết các file. Nếu có web, tự mở https://github.com/jo-inc/camofox-browser tại commit 39c82094013480b373df6600d44c7f036f58356e (và package camoufox-js 0.11.5) để đối chiếu các trích dẫn file:dòng quan trọng trong REPO_AUDIT. Ghi rõ điểm nào bạn đã tự đối chiếu được, điểm nào chỉ suy luận, điểm nào không kiểm được vì bạn không chạy code. Không bịa SHA, API, giá, RAM hay kết quả test.
2. Soát kỹ các quyết định sau, nêu rủi ro hoặc lỗ hổng cụ thể nếu có:
   a) Mỗi profile đang mở = một container Camofox riêng (lý do: fingerprint/proxy ở cấp process). Có hợp lý ở quy mô vài nghìn profile, 50–100 runtime đồng thời không?
   b) Fork nhỏ P1 (ghim identity qua launchOptions config + webgl_config, geoip=false), P2, P3 + plugin profilehub-sync. Ranh giới fork và cách cập nhật upstream có khả thi không?
   c) Identity: trường nào ghim, trường nào không cam kết (canvas). Tiêu chí Gate 1/1B có đo đúng không? Có chỗ nào đánh đồng context isolation với fingerprint riêng không?
   d) Proxy: chế độ simple một-một, preflight fail-closed, kiểm exit IP qua đường browser, chặn fallback GeoIP, WebRTC.
   e) Sync: storageState mã hóa, revision bất biến, commit có version guard, lease + fencing token + self-fencing (TTL 30 giây, tự giết sau 22 giây, cấp lease mới sau expires_at + 15 giây) + deadman trong container. Thời số này có an toàn không? Còn kịch bản nào để 2 browser cùng thao tác một profile?
   f) storageState không phải full profile Firefox. Rủi ro mất đăng nhập trên Facebook/eBay/TikTok/Etsy và phương án dự phòng đã đủ chưa?
   g) Truy cập qua Tailscale thay vì domain public. Offboarding có chặn được cả UI, API và remote view không?
   h) Vault mật khẩu/mã 2FA cho luồng đăng nhập tay: thiết kế quyền, audit, mã hóa đã đủ chưa?
   i) Import cookie từ Hidemium (Chromium) sang Camofox (Firefox): rủi ro và cách pilot.
   j) Quyết định không tích hợp dịch vụ giải CAPTCHA bên thứ ba; challenge xử lý bằng phát hiện + chờ + chuyển operator. Đánh giá theo yêu cầu mục 4A của brief.
   k) Phân phase: Phase 1 (đăng nhập + team + sync) có đủ để vận hành thật không? Có hạng mục nào phải kéo lên Phase 1, hoặc đẩy xuống Phase 2 không?
   l) Data model, state machine, idempotency/reconcile, scheduler/DST (Phase 2), backup/restore, bảo vệ secret, log, telemetry.
3. Không phê duyệt chỉ vì plan có đủ tính năng. Không coi việc nền tảng chưa test (Facebook/eBay/TikTok/Etsy) là lý do làm FAIL phần core. Không đề xuất mở rộng thành SaaS, cloud phone hay workflow builder.

Trả về đúng format sau, bằng tiếng Việt:

## 1. Kết luận
PASS / PASS WITH REQUIRED CHANGES / FAIL, kèm 3–5 dòng lý do.

## 2. Danh sách vấn đề
Bảng các cột: ID (A-01, A-02…) | Mức (Blocker/Major/Minor) | File + mục | Vấn đề | Bằng chứng (trích plan, hoặc link GitHub kèm dòng; ghi "suy luận" nếu không kiểm được) | Sửa đề nghị.

## 3. Nội dung thay thế viết sẵn
Với mỗi Blocker/Major: viết sẵn đoạn văn hoặc bảng thay thế, ghi rõ "Thay mục X của file Y bằng: …", để đưa thẳng vào plan.

## 4. Spike hoặc bằng chứng còn thiếu
Liệt kê những gì phải chạy thật mới kết luận được, gắn với spike S1.x hoặc gate.

## 5. Gate được phép triển khai
Gate nào được bắt đầu ngay; gate nào chưa đủ điều kiện và cần gì để mở.

## 6. Điểm bạn không kiểm được
Liệt kê trung thực.
```

---

## Prompt vòng 2 (dùng ngay bây giờ, vì vòng 1 có sửa phần lõi Gate 1/1B)

Các bước:

1. Tạo **chat mới** (hoặc tiếp tục chat vòng 1 nếu còn ngữ cảnh), model Thinking + bật web.
2. Đính kèm **`camofox_profile_tool_review_round2.zip`** (thư mục Facebook Reel). Zip gồm brief V4, plan v2, `REVIEW_ROUND1.md`, `CHANGES_FROM_REVIEW.md`, spike_evidence.
3. Dán prompt dưới đây.
4. Copy toàn bộ câu trả lời gửi lại cho em, hoặc lưu thành `REVIEW_ROUND2.md`.

```
Bạn là Astra, reviewer độc lập. Đây là vòng 2. File zip đính kèm gồm: brief V4 (00_BRIEF_V4.md), review vòng 1 của bạn (REVIEW_ROUND1.md), bản plan đã sửa (v2) và CHANGES_FROM_REVIEW.md liệt kê từng issue A-01…A-15 đã sửa ở file/mục nào.

Thông tin người dùng đã chốt: ngân sách không giới hạn; tool nội bộ; vài nghìn profile, 10–20 nhân sự; Phase 1 = đăng nhập tài khoản, automation để Phase 2. MỚI sau vòng 1: người dùng muốn dùng Cloudflare tối đa. Plan v2 đổi truy cập nhân sự từ Tailscale sang Cloudflare Access + Tunnel, lưu trữ sang R2, probe sang Cloudflare Worker, và thêm spike S1.8 thử Cloudflare Containers cho browser (IMPLEMENTATION_PLAN §2.0–2.1, CHANGES_FROM_REVIEW mục "Thay đổi theo yêu cầu người dùng"). Hãy review cả thay đổi này, đặc biệt A-03/A-04 sau khi đổi sang Cloudflare.

Hãy:
1. Với từng issue A-01…A-15: đọc đúng chỗ đã sửa trong plan v2 (không chỉ đọc CHANGES_FROM_REVIEW) và chấm Đã đóng / Đóng một phần / Chưa đóng, kèm lý do ngắn và trích file + mục.
2. Soát kỹ hai Blocker cũ:
   A-01: deadline tính từ lúc gửi, deadman theo token/deadline, không tự failover, bằng chứng dừng (a)/(b)/(c). Còn đường nào để hai runtime cùng hoạt động không?
   A-02: snapshot_id tách rev, operation_id idempotent, thứ tự khóa, điều kiện Ready, quarantine/recovery operation, binding_conflict. Còn mâu thuẫn trạng thái nào không?
3. Chỉ nêu issue MỚI nếu do phần sửa gây ra (vd. "không tự failover" làm profile kẹt quá nhiều; barrier handoff; probe service cần domain) hoặc là Blocker bị bỏ sót. Không mở rộng scope.
4. Nếu có web, có thể đối chiếu lại source camofox-browser@39c82094013480b373df6600d44c7f036f58356e và camoufox-js@0.11.5 cho những chỗ plan v2 trích mới (lib/plugins.js, server.js:1110-1123, package-lock.json:7042). Ghi rõ điểm nào đã tự đối chiếu, điểm nào suy luận.
5. Kết luận PASS / PASS WITH REQUIRED CHANGES / FAIL và **danh sách bước được phép triển khai** theo bảng IMPLEMENTATION_PLAN §7 (đặc biệt: M2/Gate 1 và M3/Gate 1B đã được mở chưa, cần điều kiện gì).

Giữ format 6 mục như vòng 1 (Kết luận; Danh sách vấn đề; Nội dung thay thế viết sẵn; Spike/bằng chứng còn thiếu; Gate được phép; Điểm không kiểm được), bỏ qua mục nào không có nội dung. Không bịa kết quả chạy thử.
```
