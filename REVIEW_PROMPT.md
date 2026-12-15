# Brief review cho Claude Code — ProfileHub (20/11/2026)

Anh mở Claude Code trong thư mục này rồi dán cả file này vào. Mục tiêu là **review kỹ thuật dự án**:
đúng/sai, bất biến, test, migration, bảo mật bí mật, đóng gói. Không cần bàn về hiệu quả của việc giả
fingerprint hay chuyện dùng để làm gì — đó là quyết định sản phẩm, đã chốt.

## 1. Dự án là gì (bối cảnh tối thiểu)

ProfileHub là công cụ nội bộ quản lý **profile trình duyệt tách biệt** cho nhân viên vận hành nhiều tài khoản
trên các chợ TMĐT (eBay/Etsy/Poshmark) và mạng xã hội. Kiến trúc:

- **Control plane**: FastAPI + PostgreSQL + object store S3 (dev: SeaweedFS, prod: R2). Quản lý profile, proxy,
  identity, quyền, audit.
- **Agent**: chạy trên máy từng người (macOS/Windows), nhận lệnh, snapshot profile dir, mở trình duyệt.
- **Engine**: hai họ engine — `fingerprint-chromium`/Camoufox (đã có từ trước) và **`shardx_chromium`** (mới:
  Chromium 157/158 với persona là bản capture thiết bị thật).
- **Snapshot**: profile dir → tar → AES-256-GCM (DEK riêng mỗi snapshot, bọc bằng master key) → object store,
  ghi một lần, đọc lại kiểm sha256.
- **Đóng gói**: `.app` macOS (pywebview) và bộ cài `.exe` Windows (Inno Setup, PostgreSQL đi kèm, chế độ `--local`
  không cần env/key).

## 2. Review cái gì (ưu tiên từ trên xuống)

1. **Bất biến vòng đời**: lease, fencing token, death proof, receipt khi đóng, staged restore, quyền sở hữu
   runtime. Đọc `docs/adr/ADR-003`, `ADR-005`, `ADR-006`, `coordinator/`, `agent/`.
   Câu hỏi: có đường nào hai người mở cùng một profile? Có đường nào restore đè lên phiên đang chạy? Token cũ có
   ghi được không?
2. **Snapshot & mã hoá**: `coordinator/pipeline.py`, `coordinator/store.py`, `runtime/snapshot.py`, `security/envelope.py`.
   Kiểm: AAD có ràng buộc đúng (workspace/profile/snapshot/identity) không? Ghi một lần có thực sự bất biến?
   Khoá có bị dùng lại giữa các operation? Xoá/khôi phục có để lại rác?
3. **Migration**: `backend/profilehub/migrations/*.sql` (0019 file, mới nhất `0020_host_lock.sql`).
   Kiểm: chỉ thêm, không sửa cái cũ; CHECK constraint có bị mở quá rộng; `test_migration_upgrade.py` có thật sự
   chứng minh nâng cấp an toàn.
4. **Engine mới `shardx_chromium`**: `engines/shardx_chromium.py`, `engines/provision.py`, `engines/contract.py`.
   Kiểm: identity có thực sự bất biến (payload = persona JSON, hash phủ toàn bộ)? `validate_identity` có bắt được
   persona hỏng/khác OS? `provision.py` có đảm bảo chỉ chạy archive đúng sha256 (kể cả khi đĩa đầy, giải nén lỗi,
   archive có đường dẫn `../`)? `_normalise()` có che mất lỗi thật không?
5. **Host lock** (`0020`): profile ShardX chỉ mở trên worker cùng `host_os` với persona. Kiểm: có lỗ hổng nào bỏ qua
   được (roaming, batch, server mode)? Thông báo lỗi có đúng người dùng hiểu?
6. **Bí mật**: master key, proxy password, TOTP, mật khẩu admin. Kiểm: có chỗ nào log/in ra không; file quyền 0600;
   có secret nào lọt vào `fingerprint_summary`, audit details, hay thông báo lỗi.
7. **API & phân quyền**: `api/app.py`, `services/rbac.py`. Kiểm: mọi route ghi đều qua `rbac`? Có route nào trả dữ liệu
   của workspace khác? CSRF/origin check (`desktop.allow_local_origins`) có đúng?
8. **Web UI**: `web/src` (React + TS). Kiểm: trạng thái lỗi/rỗng/đang tải có đủ; không có nút giả thành công;
   `pnpm tsc --noEmit` sạch.
9. **Đóng gói**: `scripts/build_app_macos.py`, `scripts/build_app_windows.py`, `installer/ProfileHub.iss`,
   `desktop.py`, `local_mode.py`. Kiểm: đường dẫn có hard-code sai; chạy dưới user thường có ghi được không;
   gỡ cài có xoá dữ liệu người dùng không (không nên).
10. **Chất lượng test**: `backend/tests` (24 file, 642 pass / 22 skip). Kiểm: test nào khẳng định điều vô nghĩa;
    chỗ nào thiếu test cho đường lỗi; skip có che lỗi thật không.

## 3. Không cần review

- Hiệu quả của việc giả lập fingerprint, có "qua" được site nào hay không.
- Chuyện dùng công cụ này để làm gì, đạo đức, điều khoản dịch vụ.
- So sánh với sản phẩm thương mại khác.
- Phong cách UI/UX thẩm mỹ (chỉ cần đúng chức năng và trạng thái).

## 4. Cách chạy để tự kiểm

```bash
# Backend (cần Docker: Postgres 55432 + S3 58333; xem scripts/dev_setup.py)
docker start ph-pg-dev ph-s3-dev
cd backend && PYTHONPATH=. .venv/bin/python -m pytest -q      # 642 passed, 22 skipped

# Web
cd web && pnpm install && pnpm tsc --noEmit -p . && pnpm build

# Engine ShardX (tuỳ chọn): persona library ở vendor/shardx/fingerprints,
# provider có test live nhưng mặc định skip (cần binary engine).
SHARDX_LIVE=1 SHARDX_EXECUTABLE=/path/to/ShardX PYTHONPATH=backend \
  backend/.venv/bin/python -m pytest backend/tests/test_engine_shardx.py -q
```

Nếu không dựng được Docker, vẫn review được phần lớn: đọc code + chạy `pytest -q --co` để xem cấu trúc test.

## 5. Định dạng câu trả lời mong muốn

Với mỗi phát hiện:

| Trường | Nội dung |
| --- | --- |
| Mức | blocker / major / minor / nit |
| Vị trí | `đường/dẫn.py:123` |
| Vấn đề | một câu, nêu hậu quả thực tế (mất dữ liệu? mở trùng? lộ bí mật?) |
| Bằng chứng | đoạn code hoặc lệnh tái hiện |
| Đề xuất | sửa tối thiểu, kèm test nên thêm |

Cuối cùng: 5 việc nên làm trước, và những chỗ **không nên sửa** (đã đúng, sửa sẽ hỏng bất biến).

## 6. Những gì đã biết và cố ý

Đừng báo lại các điểm này (đã đo và ghi trong `docs/plan/`):

- CreepJS còn 2 cờ với persona macOS/Linux; persona Windows thì sạch (`SHARDX_PERSONA_AUDIT.md`).
- 50 persona Android trong thư viện là placeholder chưa hoàn chỉnh; provider có `_normalise()` và audit loại chúng.
- Engine ShardX không chạy được trong VM Windows ARM (x64 emulation) — lỗi môi trường, không phải lỗi code.
- Chế độ `--local` dùng PostgreSQL đi kèm, không có TLS giữa app và DB vì chỉ nghe 127.0.0.1.
- `allow_direct_egress` cho phép profile không proxy: quyết định sản phẩm, có audit.
