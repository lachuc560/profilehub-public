# Trạng thái sau REVIEW_V6 (10/10/2026)

> **REVIEW_V7 đã xác nhận:** V6-01 **Closed**; V5-02 **Closed DEV**; V5-01…04 và V4-02/03 **Closed DEV** trong phạm vi đã review. Còn V7-01 (redirect preflight), xem `REVIEW_V7_STATUS.md`.

Nguồn: `REVIEW_V6.md` (PASS WITH REQUIRED CHANGES, M2 tiếp tục) và `astra_v6_notes.md`.

| Mục | Trạng thái |
| --- | --- |
| V5-01, V5-03, V5-04 | **Closed DEV** (reviewer). Giữ nguyên, không làm lại |
| V5-02 | Flow mới đạt DEV. Phần upgrade = V6-01 bên dưới, **chờ reviewer ghi Closed DEV** theo bảng regression §3 |
| V6-01 | Đã sửa + regression Postgres thật. Chờ reviewer xác nhận |
| V4-02 | Closed DEV (reviewer) |
| V4-03 | Phần snapshot/restore đạt DEV. Phần Ready/recovery phụ thuộc V6-01 |
| V4-04 | Preflight sản phẩm nay **bắt buộc** (mục 3). Còn proxy thật + probe HTTPS thật (S1b) |
| V4-05 | Camoufox: bằng chứng DEV. fingerprint-chromium giả lập: **FAIL** trên môi trường đã đo. Native Pending |
| Production / Gate 1 | Chưa nghiệm thu. Tiêu chí ở `S1B_ACCEPTANCE.md` |

## 1. V6-01: migration 0005 làm mất phân biệt "không biết" và "chưa từng grant"

**Sửa** (`migrations/0006_review_v6.sql`, `coordinator/core.py`):
- `runtime.grant_tracked boolean NOT NULL DEFAULT false`. Mọi row có sẵn thành `false` = lịch sử grant chưa biết. Kể cả row tạo trong lúc 0005 đang chạy, vì migration không chứng minh được lúc đó không còn writer cũ.
- Chỉ `acquire_runtime` hiện tại ghi `grant_tracked = true` ngay trong INSERT. Default giữ `false`, nên writer chưa biết cột này (coordinator cũ chưa quiesce) cũng chỉ tạo row bảo thủ.
- `confirm_stop`: `never_granted = grant_tracked AND first_granted_at IS NULL`. Lời khai journal của agent (bằng chứng dương tính độc lập) giữ nguyên.
- Không backfill timestamp: không bịa thời điểm cho lịch sử chưa biết. Phương án provenance flag được §3 cho phép.
- 0005 đã áp ở DB DEV nên sửa bằng migration mới. File 0005 giữ nguyên.
- Không sửa, không xóa verdict đã ghi. `python -m profilehub.cli audit-grant-history` (chỉ đọc) liệt kê runtime chưa theo dõi đã resolve `never_started` với basis `never_granted`.

**Regression nâng DB thật** (`backend/tests/test_migration_upgrade.py`):
- Cách dựng: schema tới 0004 (hoặc 0005), ghi row bằng SQL đúng như coordinator cũ, áp các migration còn lại, rồi coordinator hiện tại nhận stop proof của agent hiện tại.

| Ca §3 | Test | Trước sửa | Sau sửa |
| --- | --- | --- | --- |
| Legacy đã grant, chưa activate; journal thiếu, đã thấy RUNNING | `test_a_legacy_runtime_that_was_granted_but_not_activated_stays_dirty[v4_to_head, v4_to_v5_to_head]` | **`ready`** (tái hiện lỗi) | `recovery_required`, `dirty` |
| Legacy không có lịch sử xác minh được | `test_a_legacy_runtime_without_verifiable_history_stays_conservative[2 đường]`, `test_a_v5_era_runtime_is_also_untracked_after_the_upgrade` | `ready` | `recovery_required` |
| Legacy có lời khai journal dương tính | `test_a_legacy_runtime_with_a_journal_attestation_still_resolves` | basis sai (`never_granted`) | `never_started`, basis `agent_journal` |
| Runtime mới chưa nhận grant | `test_a_new_runtime_never_granted_is_still_never_started` | đạt | đạt (`never_granted`) |
| Runtime mới đã nhận grant | `test_a_new_runtime_that_was_granted_needs_positive_evidence` | đạt | đạt (`recovery_required`) |
| Verdict cũ không bị viết lại; audit liệt kê | `test_the_upgrade_keeps_a_recorded_verdict_and_the_audit_lists_it` | — | đạt |

Raw: `v6_01/pytest_v6_01_before_fix.txt` (6 fail / 2 pass) và `v6_01/pytest_v6_01_after_fix.txt` (9 pass).

**Kiểm DB DEV** (`v6_01/dev_db_audit_before_0006.txt`, `v6_01/dev_db_migrate_and_audit_after_0006.txt`):
- `profilehub` (DB của UI) ở schema 0003, 0 runtime. Nâng lên 0006.
- `profilehub_s13e`, `profilehub_s17`: 0 verdict `never_granted`.
- `profilehub_s16`: 2 verdict `never_granted`, cả hai tạo **sau** khi 0005 áp vào DB spike mới (04:38 so với 04:44). Chỉ code V5 từng chạy trên DB này, không có row trước 0005, nên không phải lỗi thật. Audit vẫn liệt kê chúng: đúng tính bảo thủ, cái giá là báo dư.
- Không DB DEV nào có runtime legacy bị resolve sai. Dữ liệu spike, không cần xử lý.

## 2. ADR, status, docstring, tên evidence (§4–5)

- **ADR-003 bản 4:**
  - bảng mất dữ liệu khi restore có overlay (Cache API Chromium bị xóa và không khôi phục; Cache API Camoufox theo full; service worker/permission theo full);
  - phân biệt Cache API với HTTP/disk cache;
  - "khi restore head có overlay", hai launch tuần tự cùng runtime/lease;
  - RPO theo loại dữ liệu, thay cho "RPO = checkpoint cuối", UI sau này hiện hai mốc;
  - phạm vi `pack` managed (tiện ích `pack(expected=None)` vẫn tồn tại).
- Docstring `reset_web_storage` của cả hai provider ghi đúng hợp đồng mất dữ liệu.
- `REVIEW_V5_STATUS.md`: sửa câu `pack` và câu nguyên nhân sandbox thành "đã quan sát trong môi trường giả lập; nguyên nhân chưa xác minh".
- **S1.3E** (từ lần chạy này; raw của gói v3 không bị sửa):
  - probe IndexedDB blocked chuyển sang origin riêng (`:8001`), đổi tên `blocked_idb_helper_probe_fails_closed`; nhãn ghi rõ là probe âm của helper, không phải managed startup bị chặn READY;
  - bước full r4 đổi tên `full_r4_kept_the_restored_checkpoint_state`, so cả với dump ngay trước close lẫn checkpoint gốc;
  - `sandbox_diagnostics_recorded` ghi rõ ok = đã thu, không phải sandbox đạt.
- **REPORT.md:**
  - mục sandbox tách riêng: không suy từ `all_pass`;
  - không cộng gộp S1.6 với S1.3E;
  - fingerprint-chromium giả lập FAIL.

## 3. Preflight sản phẩm bắt buộc (§5, phần mở của V4-04)

`backend/profilehub/runtime/preflight.py`, gọi từ `runner.py`:
- Launch **managed** phải có `preflight` hợp lệ. Thiếu hay sai cấu hình thì `LAUNCH_FAILED` lúc đọc spec, trước khi có browser. Mã lỗi:
  - `preflight_required`, `preflight_not_https`, `preflight_no_expectation`, `preflight_bad_expectation`;
  - `preflight_dev_fixture_outside_dev`, `preflight_bad_url` (credential trong URL), `preflight_bad_timeout`.
- **Production chỉ HTTPS.** HTTP chỉ nhận với `scope: dev_fixture` trên runtime chạy `PH_DEPLOYMENT=dev`. Biến này không đặt thì là production.
- **Egress kỳ vọng bắt buộc:**
  - `egress_ip_in` (lối ra của proxy tĩnh) và/hoặc `egress_ip_not_in` (lối ra trực tiếp của worker);
  - probe trả `{"ip": ...}`; status không 2xx (kể cả 3xx/407), body không phải JSON có `ip`, egress lạ hay egress trực tiếp đều fail, không READY, không fallback.
- `unmanaged_spike` ngoài DEV bị từ chối (`grant_unmanaged_outside_dev`).
- **Test (pytest):** `test_preflight.py` (24) và `test_runtime_grant.py`:
  - thiếu probe hay probe sai cấu hình qua `main()` thì không có browser;
  - proxy lỗi / 407 / egress sai / body hỏng thì không READY;
  - READY ghi egress thấy được.
- **Browser thật** (S1.6, proxy test có auth, site đo địa chỉ nguồn):
  - `preflight_missing_refused`;
  - `preflight_wrong_egress_never_ready` (probe đi qua proxy thật, egress đúng là proxy nhưng khác kỳ vọng);
  - `preflight_proxy_auth_fails_never_ready` (proxy trả 407, site không nhận request nào).
- Kịch bản bình thường giờ kiểm egress = địa chỉ của proxy.
- Chưa chứng minh chặn toàn bộ egress production (S1b, `S1B_ACCEPTANCE.md`).

Thêm nhỏ (em tự quyết): `coordinator.activate` từ chối runtime đã bị fence (`test_a_fenced_runtime_is_never_activated`).

## 4. Sandbox

- `/ph/sandbox` nay ghi thêm: role, command line (che giá trị nhạy cảm), UID/GID, CapPrm/CapBnd, `uid_map` (khi ở user namespace riêng), nhãn AppArmor.
- Capability **trong user namespace riêng** được đếm tách khỏi capability trong namespace của runner.
- S1.3E lưu chi tiết từng tiến trình.
- Kết quả DEV (S1.3E runtime C; S1.6 là thời điểm và tập tiến trình khác, không cộng gộp):
  - **Camoufox** (arm64 native), 8 tiến trình:
    - `main` và `contentproc:forkserver` ở namespace của runner, chỉ có bộ lọc seccomp của container;
    - 6 tiến trình con (`tab`×3, `socket`, `rdd`, `utility`) có user namespace riêng và thêm một bộ lọc seccomp (2 so với 1 của runner);
    - 8/8 no_new_privs, CapEff = 0.
  - **fingerprint-chromium** (amd64 giả lập), 12 tiến trình (`main`, `utility`, `zygote`×10; tiến trình con do zygote fork giữ command line của zygote):
    - 8 có user namespace riêng; 0 có bộ lọc seccomp thêm; 12/12 no_new_privs.
    - Đúng **một** zygote có CapEff `0x200000` (bit 21 = CAP_SYS_ADMIN). Nó nằm **trong user namespace riêng**: `uid_map` chỉ ánh xạ đúng uid 10001 → 10001.
    - Đây là cách sandbox namespace của Chromium dựng PID/network namespace: quyền có hiệu lực trong namespace con, không phải trên namespace của runner hay host.
    - Capability trong namespace của runner: 0/12.
    - Đây **không** phải sandbox đạt: `chrome://sandbox` vẫn `Seccomp-BPF sandbox: No`, "You are NOT adequately sandboxed".
  - AppArmor: không có trên kernel VM của Docker Desktop (`none`); đo ở S1b trên Ubuntu 24.04.
  - Kết luận giữ như §5: Camoufox có bằng chứng DEV, production Pending; fingerprint-chromium giả lập **FAIL**. Đã quan sát trong môi trường giả lập, nguyên nhân chưa xác minh; native x86_64 Pending.
- Sửa thêm khi chạy: fork server của Firefox ghi argv của tiến trình con thành một chuỗi, nên bản đầu gán role "main" cho tiến trình content. Runner nay tách chuỗi trước khi đọc role (`_process_role`, có test).

## 5. Chạy lại (runner đổi nên chạy lại phần bị tác động)

Source `f6147bb437175604d16368329e5f148d765b22edb6b69b81fd00c5e25852594c`. Image `ph-runtime-camoufox:dev-arm64` `sha256:7b40636e3ad66a34548305d394980cbdcaf5f413c00abb84820ee0f3c937c9e9`, `ph-runtime-fpchromium:dev-amd64` `sha256:8acc0e6f145d6962a38a49682342306b4d3c6f7c0f44ebbad04e5dc43d5d5c03`.

| Bộ | Camoufox (arm64 native) | fingerprint-chromium (amd64 giả lập) |
| --- | --- | --- |
| pytest backend (Postgres + SeaweedFS thật) | **235/235** (coordinator 55, runtime/grant 37, agent 25, preflight 24, snapshot 14, store 10, migration upgrade 9; còn lại API/engine/vault) | cùng code |
| S1.6 (16 kịch bản cũ + 3 preflight) | **19/19**, 346.9 s | **19/19**, 414.9 s |
| S1.3E | **26/26**, 82.9 s | **26/26**, 151.2 s |

Lần chạy đầu của S1.3E Camoufox sau khi thêm preflight ra 25/26 (giữ nguyên ở `s1_3e-camoufox-first-run/` kèm `NOTE.md`). Đây là lỗi đo của spike:
- cửa sổ "trước cổng" kết thúc sau `POST /ph/network`, mà chính lệnh đó kích hoạt preflight;
- probe cũ `/_now` không được ghi log nên lỗi bị che.

Cửa sổ nay kết thúc ở lúc `docker network connect`, và có kiểm thêm request đầu tiên sau cổng phải là probe. Hai engine đều cho 0 request trước cổng, request đầu sau cổng là `/_egress` từ địa chỉ proxy.

Ở S1.3E, probe IndexedDB blocked chạy trên origin `:8001`. Full r4 khớp **cả** checkpoint gốc: localStorage không còn rỗng như ở v3 (đúng như §4.3 giải thích).

## 6. S1b

`S1B_ACCEPTANCE.md` theo bảng §6. Mục cần VPS x86_64, proxy thật, domain Cloudflare (probe HTTPS) và R2 ghi Pending.
