# CLOUDFLARE_DIFF_FOR_REVIEW — duyệt riêng phần Cloudflare

Ngày: 09/10/2026. Bối cảnh: sau khi gửi zip vòng 2 (SHA-256 `13d32f99…`), người dùng nhắn "dùng Cloudflare cũng được, giá rẻ, miễn phí, deploy hết lên đó". Plan đổi phần hạ tầng như dưới đây. REVIEW_ROUND2 dặn: phương án khác làm đổi invariant thì nộp diff ngắn để duyệt riêng. File này **chỉ** chứa phần đổi, trích nguyên văn từ plan v3.

## Prompt dán cho ChatGPT (kèm file này)

```
Bạn là Astra. Đây là diff riêng phần Cloudflare, thêm sau bản bạn đã review ở vòng 2 (PASS WITH REQUIRED CHANGES). Chỉ review phần này, không review lại toàn bộ plan.
Trọng tâm:
1) A-03 sau khi đổi Tailscale → Cloudflare Access + Tunnel: HTTPS/WSS, auth của app + kiểm JWT Access, offboarding, WebSocket noVNC qua Tunnel, rủi ro TLS kết thúc ở edge (vault đi qua Cloudflare).
2) A-04: probe exit IP bằng Cloudflare Worker đọc CF-Connecting-IP: có đúng là IP socket mà proxy đi ra không, có gì sai khi proxy/IP bị Cloudflare chặn hoặc challenge?
3) R2 cho snapshot + bucket backup bằng token/tài khoản riêng: có đáp ứng A-08 (credential xóa tách biệt, retention) không?
4) Giữ browser trên VPS và chỉ thử Cloudflare Containers ở spike S1.8: các điều kiện chấp nhận S1.8 đủ chưa (egress fail-closed, WS, phiên dài, giá, vị trí, Durable Object mỗi profile)?
5) Có invariant nào của vòng 2 (A-01 stop proof, A-02 commit, A-03 barrier) bị phá bởi thay đổi này không?
Trả về: PASS / PASS WITH REQUIRED CHANGES / FAIL; bảng vấn đề (ID C-01…, mức, mục, vấn đề, bằng chứng/suy luận, sửa đề nghị); đoạn thay thế viết sẵn nếu có; những gì phải kiểm bằng spike. Không bịa giá hay kết quả chạy.
```

## Nguồn Cloudflare đã đọc (09/10/2026)

- R2 pricing: https://developers.cloudflare.com/r2/pricing/
- Containers limits: https://developers.cloudflare.com/containers/platform-details/limits/
- Containers architecture: https://developers.cloudflare.com/containers/platform-details/architecture/
- Zero Trust free ≤ 50 users: https://blog.cloudflare.com/teams-plans (2020) + nguồn bên thứ ba 2026; chưa thấy trang giá chính thức hiện hành


## 1. IMPLEMENTATION_PLAN §2.0 (mới)

### 2.0 Phần nào chạy trên Cloudflare (người dùng yêu cầu 09/10/2026)

Người dùng muốn dùng Cloudflare tối đa. Đối chiếu tài liệu chính thức ngày 09/10/2026:

| Thành phần | Nơi chạy | Lý do |
| --- | --- | --- |
| Object storage (snapshot phiên, artifact) | **Cloudflare R2** | S3-compatible; free tier 10 GB-tháng, 1 triệu Class A, 10 triệu Class B ops/tháng; vượt thì $0.015/GB-tháng, $4.50/triệu Class A, $0.36/triệu Class B; **không phí egress** (developers.cloudflare.com/r2/pricing, đọc 09/10/2026) |
| Bucket backup | **R2, tài khoản hoặc API token riêng**, không có quyền xóa từ phía app; kiểm tính năng retention/lock của R2 ở S1.3 | A-08 |
| Đăng nhập nhân sự + HTTPS + đưa dashboard ra ngoài mà không mở cổng | **Cloudflare Access + Cloudflare Tunnel** trên domain của người dùng | Thay Tailscale: nhân sự không cài app; đăng nhập email OTP/Google. Free plan Zero Trust được Cloudflare công bố cho tối đa 50 người dùng (bài blog năm 2020; nguồn bên thứ ba 2026 cùng con số; **kiểm lại trong dashboard**) |
| Probe exit IP | **Cloudflare Worker** trên subdomain riêng | Trả IP do edge Cloudflare thấy (`CF-Connecting-IP`, do Cloudflare đặt) + header; không chứa secret |
| Dashboard tĩnh (React) | Cloudflare Pages hoặc phục vụ từ control plane qua Tunnel | Tùy chọn |
| **Browser runtime (Camoufox + Xvfb + VNC)** | **Linux VPS worker (phương án chính)** | Workers không chạy được Firefox. Cloudflare Browser Rendering chỉ là Chromium, không phải Camoufox |
| Browser runtime trên **Cloudflare Containers** | **Spike S1.8, chưa chọn** | Có instance tới 4 vCPU/12 GiB; disk ephemeral (restore từ R2 hợp với thiết kế); request vào **phải đi qua Worker → Durable Object**; **không** chọn vùng trực tiếp; egress control, WebSocket cho noVNC, chạy phiên dài nhiều giờ, giá theo giờ chạy: **chưa kiểm**. Một Durable Object mỗi profile có thể hợp với lease, nhưng phải chứng minh. Đạt S1.8 thì có thể chuyển một phần hoặc toàn bộ worker sang |
| Control plane (API, lease/commit, gateway WS) + Postgres | **VPS** cùng khu vực worker, ra ngoài qua Cloudflare Tunnel | Thiết kế lease/commit đã review dùng transaction Postgres. Chuyển sang Workers + D1/Durable Objects là thay kiến trúc, cần review riêng (để sau) |

Lưu ý bảo mật: với Access/Tunnel, TLS kết thúc ở edge Cloudflare. Dữ liệu dashboard, kể cả thao tác vault, đi qua hạ tầng Cloudflare ở dạng giải mã trong lúc chuyển tiếp. Chấp nhận được với tool nội bộ, nhưng ghi rõ (R-24).

## 2. IMPLEMENTATION_PLAN §2.1 (thay bản Tailscale)

### 2.1 Truy cập: HTTPS/WSS bắt buộc, không public (A-03)

- Control plane và worker **không mở cổng nào ra Internet**.
- Dashboard ra ngoài qua **Cloudflare Tunnel** (kết nối chiều đi từ máy control plane) + **Cloudflare Access** (chỉ email/nhóm được cấp mới qua).
- Worker ↔ control plane đi mạng riêng (WireGuard/Tailscale chỉ giữa các máy chủ, nhân sự không cần cài).
- **HTTPS và WSS bắt buộc từ Phase 1:** chứng chỉ edge của Cloudflare + TLS từ edge về origin qua Tunnel. Không tắt TLS verification.
- Cloudflare Access **không thay** xác thực của ứng dụng: app vẫn có login riêng + MFA và kiểm JWT của Access (`Cf-Access-Jwt-Assertion`) để chặn mọi request không qua Access.
- **Bảo vệ phiên ứng dụng:**
  - cookie `Secure`, `HttpOnly`, `SameSite=Strict`;
  - CSRF token cho mọi mutation; kiểm `Origin` khi bắt tay WebSocket;
  - hạn idle 30 phút, absolute 12 giờ (cấu hình được);
  - rate limit đăng nhập và reveal secret;
  - **MFA (TOTP) bắt buộc** cho admin và mọi người có quyền vault.
- Mọi route điều khiển, checkpoint/close, paste/inject credential, ảnh xem trước, download/export đều kiểm quyền phía backend (CLOUD_SYNC_DESIGN §5.5 cho ticket, barrier, epoch).
- **Offboarding:**
  - một transaction vô hiệu hóa session/token, tăng `auth_epoch` và thu hồi control;
  - gateway cắt socket đang mở và vô hiệu hóa đường input, mục tiêu ≤ 2 giây;
  - tab hoặc ticket cũ reconnect đều thất bại;
  - gỡ người đó khỏi policy Cloudflare Access và revoke session Access chạy kèm; lỗi phía Cloudflare **không trì hoãn** thu hồi trong ứng dụng.
- **Phương án thay thế** (không muốn đi qua Cloudflare): Tailscale cho cả nhân sự (cài app) + chứng chỉ `*.ts.net`.
- **Probe exit IP:** Cloudflare Worker trên subdomain riêng (CLOUD_SYNC_DESIGN §3).
- Dashboard là web app. Muốn giống "ứng dụng" thì bọc desktop (Tauri/Electron) ở Phase 2, không đổi backend.

## 3. CLOUD_SYNC_DESIGN — các dòng đổi

   - Máy nhân sự chỉ hiển thị dashboard và màn hình từ xa, qua HTTPS/WSS qua Cloudflare Access + Tunnel (IMPLEMENTATION_PLAN §2.0–2.1).
  - Chọn: **Cloudflare Worker** trên subdomain riêng của domain người dùng. Trả IP do edge thấy qua `CF-Connecting-IP` (header do chính Cloudflare đặt, không phải từ client) + UA/Accept-Language. Dự phòng: một probe ở nhà cung cấp thứ hai.
- Object đặt theo snapshot ID trên **Cloudflare R2** (S3 API): `ws/<ws>/profiles/<pid>/snapshots/<snapshot_id>.enc`. Ghi một lần.

## 4. OPUS_TASK — S1.4 và S1.8

1. Control plane TypeScript (Fastify + Postgres) trên VPS + dashboard React, ra ngoài qua **Cloudflare Tunnel + Access** (HTTPS/WSS). Snapshot/backup trên **R2**, probe là **Cloudflare Worker**. Pool worker Linux x86_64, **mỗi profile đang mở một container Camofox**.
| S1.4 Remote | HTTPS secure context qua **Cloudflare Tunnel + Access** (kiểm WebSocket noVNC qua Tunnel, kiểm JWT Access ở app); dự phòng Tailscale. noVNC qua bridge của agent. Inject credential (XTEST), Unicode. Hai client đang mở rồi handoff/revoke: epoch cũ, WS cũ, REST, paste, reconnect đều bị chặn; thử vượt bridge vào thẳng container (phải thất bại). Đo băng thông 1 và 10 luồng | Barrier đúng như CLOUD_SYNC_DESIGN §5.5; cắt transport ≤ 2 giây; có số liệu băng thông | S1a (dev) + S1b |
| S1.8 Cloudflare Containers | Chạy image `ph-camofox` (linux/amd64) trên Cloudflare Containers qua Worker + Durable Object mỗi profile. Đo: RAM/CPU so với giới hạn instance, thời gian khởi động, WebSocket noVNC qua Worker/DO, phiên dài nhiều giờ (sleepAfter/inactivity), **có chặn được egress chỉ còn proxy không**, vị trí chạy thực tế, restore từ R2, giá theo giờ chạy | Đạt hết các điều kiện bảo mật (đặc biệt egress fail-closed) thì đề xuất ADR chuyển worker; không đạt thì giữ VPS. **Không tự chuyển** | Tài khoản Cloudflare người dùng (Workers Paid). Thiếu thì `PENDING` |

## 5. Rủi ro mới/đổi (IMPLEMENTATION_PLAN §9)

| ID | Rủi ro | Kiểm chứng | Owner | Fallback | Ảnh hưởng |
| --- | --- | --- | --- | --- | --- |
| R-23 | Probe (Cloudflare Worker) lỗi thì không mở được profile | Giám sát probe | Admin | Probe dự phòng ở nhà cung cấp thứ hai; lỗi probe thì fail-closed (không mở), không bỏ qua kiểm tra | Core |
| R-24 | TLS của dashboard kết thúc ở edge Cloudflare (Access/Tunnel), dữ liệu kể cả vault đi qua hạ tầng Cloudflare | Rà chính sách nội bộ | Người dùng | Phương án Tailscale end-to-end (§2.1) nếu không chấp nhận | Bảo mật |
| R-25 | Cloudflare Containers không đáp ứng (egress control, WS noVNC, phiên dài, giá) | S1.8 | Opus | Giữ worker VPS (phương án chính) | Chi phí / vận hành |
| R-20 | Phụ thuộc Cloudflare Access/Tunnel cho truy cập nhân sự | Thử offboarding: gỡ khỏi policy Access thì mất truy cập ngay; thử Tunnel mất kết nối | Admin | Tailscale cho nhân sự (§2.1) làm đường dự phòng | Vận hành |

## 6. Các chỗ khác đổi theo

- gỡ khỏi policy Cloudflare Access + revoke phiên Access (chạy kèm; lỗi phía Cloudflare không làm chậm việc thu hồi trong ứng dụng);
- Chọn (người dùng muốn dùng Cloudflare): domain của người dùng trên Cloudflare, dashboard qua **Cloudflare Tunnel + Access**, Universal SSL ở edge, TLS edge → origin qua Tunnel. WebSocket remote view qua Tunnel kiểm ở S1.4.
- Dự phòng: Tailscale end-to-end (IMPLEMENTATION_PLAN §2.1).
