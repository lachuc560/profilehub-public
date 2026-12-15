# ADR-002 — Runtime: một container cho mỗi profile đang mở, một image cho mỗi engine

Trạng thái: **Chấp nhận** (09/10/2026). Giữ nguyên nguyên tắc ở CLOUD_SYNC_DESIGN §1.3 và IMPLEMENTATION_PLAN §2, nay thêm engine thứ hai.

## Quyết định

| | `ph-runtime-camoufox` | `ph-runtime-fpchromium` |
| --- | --- | --- |
| Browser | Camoufox `156.0.1-beta.36` (bản thư viện ghim trong `browser-pin.json` của `camoufox==0.5.8`) | fingerprint-chromium `148.0.7778.215` (bản FoxProfile ghim; bản mới nhất 150.0.7871.186 bị FoxProfile loại do renderer crash khi vẽ emoji, phải tự kiểm lại trước khi nâng) |
| Thư viện | `camoufox==0.5.8`, `playwright==1.62.0` | `playwright==1.62.0` + `chrome_engine` (vendored) |
| Kiến trúc | linux/amd64 (production), linux/arm64 (chỉ để dev) | **linux/amd64 duy nhất**: upstream không có bản Linux arm64. Trên Mac dev chạy qua giả lập Rosetta; chỉ là môi trường dev |
| Kiểm binary | sha256 trong `runtime/engines.lock`, kiểm ở bước build. Container **không tải gì lúc chạy** | Như bên trái |

Phần chung của hai image:

- Base `python:3.12-slim-trixie`; Xvfb và x11vnc cho remote view; `tini`.
- Chạy bằng user không phải root (uid 10001), `umask 077`.
- `/run/ph` là tmpfs mode 0700. Root filesystem read-only.
- Không publish cổng nào.
- Không có GeoIP lúc chạy: timezone, locale và geolocation đã ghim trong identity.

**Worker class** gồm: arch, kernel major, digest image của từng engine, phiên bản Mesa/llvmpipe và bộ font. Profile chỉ mở trên worker class đã được qualify cho đúng engine và build của nó (CLOUD_SYNC_DESIGN §2.3).

## Lý do

- Identity, proxy và WebRTC policy đều ở cấp process. Mỗi container một profile tránh giẫm tmp và cổng (F-PROC, F-TMP).
- Mỗi engine cần dependency riêng (Firefox với Chromium, font, sandbox). Gộp chung một image làm cả hai cùng nặng và cùng phải nâng một lúc.
- Một control plane và một agent điều phối cả hai image. Không tạo hai sản phẩm.

## Hệ quả và rủi ro

- Zip Camoufox 156 cho Linux nặng khoảng 1,29 GB mỗi arch. Image vì vậy lớn. Chấp nhận, cache trên worker.
- **Sandbox (đã đo ở S1-ENG, DEV):**
  - Với profile seccomp mặc định của Docker, fingerprint-chromium **từ chối chạy** ("Chromium sandboxing failed").
  - Camoufox vẫn chạy nhưng mất lớp sandbox namespace (log `CanCreateUserNamespace() clone() failure: EPERM`).
  - Quyết định đề xuất: dùng `runtime/seccomp/browser-userns.json`. File này sinh tự động bằng `make_profile.py` từ profile mặc định của moby/profiles (commit ghim, có sha256), chỉ cho thêm `clone`, `unshare`, `setns`, `chroot`. Luôn đi kèm `no-new-privileges`, user không phải root, không capability.
  - **Không** dùng `--no-sandbox`.
  - Ubuntu 24.04 còn hạn chế user namespace bằng AppArmor, phải kiểm ở S1b.
  - **Cần reviewer duyệt** vì đây là nới profile seccomp mặc định (R-27). REVIEW_V4 chấp thuận cho DEV có điều kiện (V4-05).
  - Từ 10/10/2026 mọi container runtime (S1.6, S1.3E) chạy thêm `--cap-drop=ALL`. Cả hai engine vẫn chạy được, sandbox Chromium không cần capability nào vì dùng user namespace không đặc quyền.
  - Chẩn đoán sandbox có hiệu lực: runner có `/ph/sandbox` (seccomp, no_new_privs, capability, namespace từng tiến trình browser; `chrome://sandbox` cho Chromium). DEV: Camoufox native có namespace và bộ lọc seccomp riêng; fingerprint-chromium **qua giả lập amd64** không có Seccomp-BPF ("NOT adequately sandboxed").
  - Còn mở ở V4-05: đo lại trên x86_64 native (Chromium không có seccomp-BPF thì chưa sẵn sàng trên worker class đó, không giảm sandbox để pass), AppArmor trên Ubuntu 24.04, qualify trên worker production.
- **Nguồn gốc image (V4-06):** `runtime/build.sh` gắn nhãn `ph.source_sha256` = SHA-256 trên đúng các file mà Dockerfile COPY (`runtime/source_digest.py`). Báo cáo spike ghi image id và nhãn này.
- Kết quả trên Mac (arm64 native hoặc amd64 qua giả lập) **không qualify production**. Gate theo engine, build và worker class.
