# Trạng thái hai engine (cập nhật 10/10/2026)

Mức sẵn sàng tính theo engine, build và worker class. Hiện **cả hai đều "Thử nghiệm" (`experimental`)**. Launch managed bắt buộc preflight proxy có kiểm egress (`runtime/preflight.py`). Probe gọi bằng `fetch` không đi theo redirect (V7-01). Tiêu chí lên mức cao hơn: `docs/plan/S1B_ACCEPTANCE.md`. Coordinator, object store (SeaweedFS) và agent đã chạy thật ở DEV; sản phẩm và worker production chưa qualified: chưa chạy trên worker x86_64 (S1b), chưa có proxy thật, chưa có R2. Số đo S1-ENG (store MOCK) và số đo S1.3/S1.3E/S1.6 là các lần chạy khác nhau, không gộp.

| | Camoufox | fingerprint-chromium |
| --- | --- | --- |
| Build ghim | `camoufox==0.5.8` + browser `156.0.1-beta.36` (sha256 amd64/arm64) | `148.0.7778.215` (sha256 amd64). Bản 150.0.7871.186 đo lại 11/10 trên Linux (chế độ có màn hình, vẽ emoji phức tạp lên canvas): sập 28/30 lần, bản 148: 0/30 → giữ 148; kiểm bằng `spikes/engine_checks/emoji_crash.py` trước mọi lần nâng |
| Image | `ph-runtime-camoufox` (amd64, arm64 dev) | `ph-runtime-fpchromium` (chỉ amd64) |
| Sinh identity trong image, không cần mạng | Đạt (DEV) | Đạt (DEV) |
| Identity hỏng thì từ chối | Đạt (DEV + unit test) | Đạt (DEV + unit test) |
| Drift khi mở thì từ chối | Đạt (DEV + unit test) | Không áp dụng (persona truyền thẳng vào fork) |
| Proxy HTTP có mật khẩu | Đạt (TEST-SITE) | Đạt (TEST-SITE, qua bridge) |
| Proxy SOCKS5 có mật khẩu | Đạt **qua bridge** (Playwright Firefox không hỗ trợ trực tiếp) | Đạt (TEST-SITE, qua bridge) |
| Sai mật khẩu / proxy chết: 0 request tới site | Đạt (TEST-SITE) | Đạt (TEST-SITE) |
| Identity đo khớp cấu hình; 0 trường cam kết đổi qua 4 container mới | Đạt (DEV arm64) | Đạt (DEV amd64 giả lập) |
| Canvas giữa các lần mở | Đổi (đã biết, không cam kết) | Giữ nguyên |
| Đóng sạch → đóng gói → mã hóa → khôi phục → mở lại (cookie, localStorage, IndexedDB, tab) | Đạt (DEV, store MOCK) | Đạt (DEV, store MOCK) |
| Kill cứng thì không có snapshot `full` (S1-ENG chủ động kill browser; không phủ mọi kiểu OOM/crash) | Đạt | Đạt |
| Sandbox | Khởi động được với `browser-userns.json` + `--cap-drop=ALL` trên DEV. `/ph/sandbox` (S1.3E, theo role): 6/8 tiến trình con (`contentproc:tab/socket/rdd/utility`) có user namespace riêng và thêm bộ lọc seccomp; `main` và `forkserver` ở namespace của runner; 8/8 no_new_privs, CapEff 0. Bằng chứng DEV; production Pending (S1b: native, AppArmor) | Khởi động được với `browser-userns.json` + `--cap-drop=ALL` trên DEV (seccomp mặc định: từ chối chạy). Khi chạy **qua giả lập amd64**: namespace có, **Seccomp-BPF: No**, "NOT adequately sandboxed". Một zygote có CAP_SYS_ADMIN, nhưng chỉ trong user namespace riêng (namespace của runner: 0 capability). **FAIL trên môi trường đã đo**; đã quan sát trong môi trường giả lập, nguyên nhân chưa xác minh; native x86_64 Pending |
| Font theo target OS | Có (Camoufox nạp bộ font theo OS) | Font máy chủ; persona Windows/macOS trên Linux có cảnh báo |
| Vấn đề còn mở | Firefox bỏ lớp sandbox namespace nếu chỉ có seccomp mặc định | `outerWidth/outerHeight = 0` lúc trang tải trong tab do automation mở; sau 1 s là 1050x748 (raw S1-ENG `observed1.outerAfter1s`). Giả thuyết "chỉ ở tab automation" chờ kiểm với tab người dùng khi có remote view (R-28) |
| S1.3 phiên/commit + hồi quy REVIEW_V4…V7 (coordinator + S3 thật, không phụ thuộc engine) | Đạt DEV: 250/250 test backend (coordinator 55, runtime/grant 41, preflight 35, agent 25, snapshot 14, store 10, nâng DB 9, còn lại API/engine/vault) | Cùng code |
| S1.3E vòng đời phiên đầu-cuối (overlay → full + receipt → handoff → crash → khôi phục full + overlay; xóa cả database/origin; probe IndexedDB blocked; service worker; cổng mạng + preflight) | Đạt DEV 26/26 bước | Đạt DEV 26/26 bước (amd64 giả lập) |
| S1.6 fencing, container + tiến trình agent thật (22 kịch bản, gồm SIGSTOP/SIGKILL thật, stop giữa lúc khởi động, Docker không trả lời, preflight: thiếu probe / egress sai / proxy sai mật khẩu / 3 ca redirect) | Đạt DEV 22/22 (arm64) | Đạt DEV 22/22 (amd64 giả lập) |
| Container runtime chạy `--cap-drop=ALL` | Chạy được | Chạy được (sandbox Chromium không cần capability) |
| Proxy thật, probe HTTPS (S1.2) | Pending (thiếu proxy/domain) | Pending (thiếu proxy/domain) |
| Worker x86_64 production (S1b) | Pending (thiếu VPS) | Pending (thiếu VPS) |
| Remote view (S1.4/M3) | Pending | Pending |
| Mốc tiếp theo | Review V6; S1b trên x86_64 (CLOCK_BOOTTIME ở agent, reboot/suspend thật, AppArmor) | Review V6; S1b (đo seccomp-BPF native); kiểm R-28 khi có remote view |

Bằng chứng: S1-ENG ở `spikes/s1_eng_slice/out/` (`S1_ENG_evidence.zip`). S1.3/S1.3E/S1.6 sau REVIEW_V5 ở `S1_3_S1_6_evidence_v3.zip` (raw output, toàn bộ source để tính lại `ph.source_sha256`, SHA256SUMS). Trạng thái: `docs/plan/REVIEW_V5_STATUS.md`.
