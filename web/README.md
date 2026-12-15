# ProfileHub · Web dashboard (Phase 1, M2 · giao diện v2)

Giao diện web nội bộ để quản lý profile trình duyệt, proxy, nhân sự và quyền.
React 18 + TypeScript (strict) + Vite, React Router, TanStack Query, Radix UI, cmdk, lucide-react.
CSS thuần với design token trong `src/styles/tokens.css` (không Tailwind). Font Inter Variable và cờ quốc gia
(flag-icons) được đóng gói cục bộ: lúc chạy không tải gì từ CDN hay máy chủ bên ngoài.

## Yêu cầu

- Node ≥ 20.19 (máy dev đang dùng 25.9), pnpm 11.
- Control plane chạy ở `http://127.0.0.1:8080` (`../scripts/dev-api.sh`), có `http://localhost:5173`
  trong `PROFILEHUB_ALLOWED_ORIGINS`.

## Lệnh

```sh
pnpm install          # cài đúng phiên bản đã khóa trong pnpm-lock.yaml
pnpm dev              # http://localhost:5173, proxy /api -> http://127.0.0.1:8080
pnpm typecheck        # tsc -b, không emit
pnpm build            # kiểm tra kiểu rồi build ra web/dist
pnpm preview          # chạy thử bản build ở http://localhost:4173 (cũng proxy /api)
```

## Bố cục (v2)

- **Thanh bên** 248 px, thu gọn thành dải icon 64 px (nút ở góc trên, trạng thái được nhớ). Gồm khối workspace
  (logo, `DEV · M2`), điều hướng chính, và khi đang ở Profiles: **Chế độ xem** (Tất cả, Của tôi, Đang chạy,
  Cần xử lý, Chưa đăng nhập, Đang khởi tạo, Chưa có proxy — số đếm từ `GET /profiles/overview`),
  **Chế độ xem của tôi** (đã lưu), **Thư mục** (+ Thư mục mới cho quản trị), **Nền tảng**, **Engine**,
  **Thùng rác** (quản trị). Thẻ ở đáy: **Profile tôi đang mở** (tối đa 5 profile đang mở/đang chờ slot từ
  `GET /runtimes/mine`, lượt dùng/giới hạn, bấm tên để mở bảng nhanh, nút Đóng / Hủy chờ, nhắc “Tự đóng sau 30 phút
  không hoạt động”), rồi máy chạy trực tuyến, slot trống, engine và mức sẵn sàng — chỉ giá trị thật.
- **Thanh trên** mỗi trang: tiêu đề + tổng số, ô mở bảng lệnh (⌘K / Ctrl+K), nút chính (“Tạo profile”),
  menu người dùng (giao diện Sáng / Tối / Theo hệ thống, phím tắt, cài đặt, đăng xuất).
- **Banner dữ liệu mẫu** mảnh, ẩn được trong phiên (sessionStorage).

## Profiles

- Dải số liệu (Tổng · Đang chạy · Cần xử lý · Chưa đăng nhập · Chưa có proxy): bấm để đặt chế độ xem.
- Thanh lọc: tìm kiếm (`/`), bộ lọc dạng chip (Trạng thái có số đếm, Engine, Nền tảng, Hệ điều hành, Phụ trách, Tag).
  API nhận một giá trị mỗi bộ lọc nên mỗi chip chọn một giá trị. Bộ lọc đang dùng (kể cả từ thanh bên) hiện thành
  chip có nút bỏ + “Xóa tất cả”. Mọi bộ lọc nằm trên URL (`q`, `view`, `group_id`, `platform`, `engine`, `state`,
  `target_os`, `assignee_id`, `tag`, `trash`, `sort`, `page`, `page_size`).
- Bấm mục ở thanh bên đặt đúng chiều lọc đó và giữ các chiều khác (ví dụ Thư mục + Cần xử lý); “Tất cả” xóa hết.
- **Lưu chế độ xem**: lưu bộ lọc + sắp xếp hiện tại thành một mục dưới “Chế độ xem của tôi” (chỉ trên trình duyệt này).
- Cột: chọn cột hiển thị (Lưu gần nhất, Cập nhật, Tạo lúc ẩn mặc định). Mật độ: thoải mái 48 px / gọn 36 px.
  Sắp xếp bằng tiêu đề cột: Profile, Trạng thái, Engine, Lưu gần nhất, Cập nhật, Tạo lúc.
- Mỗi dòng: avatar chữ cái (màu theo tên) + ký hiệu engine C/F, nhãn “Mẫu”, thư mục · tag; trạng thái + “Lưu …”;
  tài khoản (chip nền tảng + chấm trạng thái do **nhân sự đánh dấu**, không phải hệ thống kiểm chứng); proxy (cờ,
  mã quốc gia, giao thức, nhãn, “Chưa kiểm”); engine · hệ điều hành; người phụ trách; nút mở/đóng và menu ⋯.
  Chuột phải trên dòng mở cùng menu đó.
- **Mở / Đóng** (M2, `POST /profiles/{id}/open|close`): “Mở” khi profile Sẵn sàng, không ai đang mở hay chờ; bị khóa
  kèm lý do khi chưa có proxy, chưa sẵn sàng (nhãn trạng thái) hoặc không có quyền. Đang chờ slot: “Đang chờ slot · vị
  trí N” + “Hủy chờ”. Đang mở/đang dùng: “Đóng” cho người mở (quản trị đóng phiên người khác phải xác nhận), “Đang mở
  bởi <tên>” cho người khác. Thông báo theo trạng thái thật (`GET /profiles/{id}/runtime` mỗi 2 giây khi đang mở/đóng/
  chờ): “Đang mở…” → “Đã mở” hoặc “Đang chờ slot (vị trí N)”; “Đang lưu và đóng…” → “Đã lưu và đóng”, hoặc “Phiên
  chưa lưu được, cần khôi phục”. Khi có profile đang mở, tab gửi `POST /runtimes/heartbeat` mỗi 60 giây (chỉ khi tab
  đang hiện) và ngay khi tab hiện lại; quá 30 phút không có tín hiệu, máy chủ tự đóng và lưu.
- **Bảng nhanh** (bấm dòng hoặc Enter, URL `/profiles/:id`): không che danh sách, bấm dòng khác để đổi profile.
  Tab Tổng quan sửa tại chỗ từng trường (Tên, Thư mục, Tags, Phụ trách, Ghi chú — Lưu/Hủy riêng, theo quyền),
  Tài khoản (vault như cũ), Proxy & vị trí (cấu hình đã lưu, cảnh báo múi giờ lệch quốc gia proxy, “Số đo kiểm tra:
  chưa có”), Phiên & đồng bộ (thêm người đang dùng, phiên đang chạy, hàng chờ), Nhật ký. Quản trị thấy khối khôi phục
  khi profile “Đã dừng, cần khôi phục”: “Xác nhận máy worker đã tắt…” (mã sự kiện của nhà cung cấp) và “Chấp nhận bản
  đã lưu…” (bắt buộc ghi lý do; thay đổi sau lần lưu cuối sẽ mất). Esc trong ô đang sửa chỉ hủy sửa; Esc lần nữa đóng bảng,
  focus quay về dòng.
- **Thao tác hàng loạt** (thanh nổi khi có dòng được chọn): Chuyển thư mục, Gắn tag, Bỏ tag, Giao cho…, Copy ID,
  Đưa vào thùng rác / Khôi phục (quản trị), “Mở” (mở lần lượt các profile sẵn sàng, dừng khi hết lượt mở cùng lúc,
  báo số đang mở / chờ slot / bị từ chối). Các thao tác sửa gọi `POST /profiles/bulk` theo đợt 100 profile, hiện tiến độ,
  rồi thông báo “Xong 12/14” + “Xem chi tiết” liệt kê từng profile bị từ chối và lý do của máy chủ. Profile lỗi vẫn
  được chọn để xử lý tiếp. Nhân viên không thấy các thao tác chỉ dành cho quản trị.

## Tạo profile

Một biểu mẫu trong bảng lớn bên phải, mục lục bên trái (Tổng quan · Proxy · Vị trí & ngôn ngữ · Fingerprint · Xem lại),
nút cố định: Hủy · Tạo và tạo tiếp · Tạo profile.

- Engine: hai thẻ (Camoufox / fingerprint-chromium) với mức sẵn sàng, kiến trúc, ghi chú font; không đổi được sau khi tạo.
- Tên gợi ý theo thư mục: “<thư mục> NNN” (số profile trong thư mục + 1), sửa tự do.
- Proxy: chọn proxy chưa gán · dán proxy mới (ô bị che; thêm proxy trước rồi mới tạo profile, nếu tạo profile lỗi thì lần
  sau dùng lại proxy vừa thêm) · không dùng proxy (cảnh báo dùng IP thật của worker). “Kiểm tra proxy” bị khóa (S1.2).
- Vị trí & ngôn ngữ: nếu proxy có quốc gia mong đợi, gợi ý “SG: Asia/Singapore · en-SG · Singapore” được áp dụng tự động
  cho tới khi bạn tự sửa các trường này; có ô chọn nhanh theo quốc gia (bảng ~50 nước trong `src/lib/geo.ts`).
- Fingerprint: hệ điều hành (thẻ), brand Chrome/Edge cho fingerprint-chromium, cảnh báo lộ font khi dùng
  fingerprint-chromium với Windows/macOS.
- Lỗi từ API (name_taken, proxy_in_use, proxy_duplicate, bad_timezone…) hiện ngay tại trường, mục lục đánh dấu “!” và
  biểu mẫu cuộn tới đó.
- **Mẫu tạo nhanh**: lưu engine, hệ điều hành, ngôn ngữ/múi giờ/vị trí, thư mục, tag (không lưu tên, không lưu proxy)
  vào localStorage của trình duyệt này.

## Proxy

Bảng có cờ + quốc gia, giao thức, nhãn, `host:port`, username, “Có mật khẩu”, chính sách IP, profile đang gán,
“Chưa kiểm”. Thêm proxy: **Một proxy** (dán một dòng hoặc nhập từng trường) hoặc **Dán nhiều** (tối đa 200 dòng):
xem trước từng dòng (giao thức / host / port / username, mật khẩu chỉ hiện ••••), đánh dấu dòng sai định dạng và dòng
trùng trong danh sách; tiền tố nhãn (SG- → SG-001…), quốc gia, chính sách IP chung; thêm tuần tự từng dòng với tiến độ
và kết quả (409 “đã có trong hệ thống” hiện theo dòng). Sau khi chạy, nội dung đã dán bị xóa khỏi trang.

## Bảng lệnh và phím tắt

⌘K / Ctrl+K: Đi tới (mọi trang), Thao tác (Tạo profile, Thêm proxy, đổi sáng/tối, Phím tắt), Profiles (tìm trực tiếp từ
2 ký tự, Enter mở bảng nhanh), Proxy (quản trị). Tìm không phân biệt dấu cho mục tĩnh.

| Phím | Tác dụng |
| --- | --- |
| `⌘K` / `Ctrl+K` | Bảng lệnh |
| `/` | Tới ô tìm kiếm của trang |
| `n` | Tạo profile (quản trị) |
| `j` / `k` | Dòng tiếp / dòng trước |
| `x` | Chọn / bỏ chọn dòng đang đứng (Shift+bấm ô chọn: chọn một dải) |
| `Enter` | Mở bảng nhanh |
| `Shift+F10` | Menu thao tác của dòng |
| `Esc` | Đóng bảng/hộp thoại, hoặc bỏ chọn |
| `?` | Bảng phím tắt |

Phím tắt không chạy khi đang gõ trong ô nhập hoặc khi có hộp thoại mở.

## Ghi chú an toàn

- Phiên đăng nhập là cookie HttpOnly `ph_session` (Secure, SameSite=Strict). Mọi POST/PATCH/PUT/DELETE gửi
  header `X-CSRF-Token` lấy từ cookie `ph_csrf`. Chrome và Firefox nhận cookie Secure trên `http://localhost`;
  Safari có thể không nhận — khi đó dùng Chrome cho môi trường dev.
- Không lưu bí mật ở trình duyệt. `localStorage` chỉ giữ tùy chọn giao diện (khóa `profilehub.ui.*`: giao diện,
  mật độ, cách hiện thời gian, thanh bên thu gọn, cột, số dòng mỗi trang, chế độ xem đã lưu, mẫu tạo nhanh);
  `sessionStorage` chỉ giữ cờ ẩn banner dữ liệu mẫu. Đặt lại ở trang Cài đặt.
- Mật khẩu proxy, mật khẩu/khóa 2FA/mã khôi phục của tài khoản đều là trường chỉ ghi. Ô dán proxy được che
  (`-webkit-text-security`); bản xem trước không bao giờ hiện mật khẩu. “Copy mật khẩu” lấy mật khẩu từ vault rồi
  ghi thẳng vào clipboard, không hiển thị, không lưu.
- “Kiểm tra proxy” và “Dán vào remote” vẫn bị khóa kèm lý do; xem từ xa có ở M3 nên trang Điều khiển từ xa là trạng
  thái trống có giải thích (kèm số máy chạy, slot trống thật). Dữ liệu `fixture` có banner và nhãn “Mẫu” trên từng dòng.

## Triển khai

`pnpm build` tạo `dist/` (HTML + JS/CSS có hash, font Inter và cờ là file tĩnh riêng). Phục vụ `dist/` cùng origin với
`/api/v1` (reverse proxy), mọi đường dẫn không phải file tĩnh trả về `index.html` (SPA). Không cần biến môi trường lúc build.

## Cấu trúc

| Thư mục | Nội dung |
| --- | --- |
| `src/api/` | `types.ts` (kiểu API), `client.ts` (fetch + CSRF + lỗi), `hooks.ts` (React Query, overview, bulk, tìm cho bảng lệnh, mở/đóng/trạng thái runtime) |
| `src/components/` | Nút, badge, avatar, cờ, field, select, combobox, token input, segmented, menu (dropdown + chuột phải), dialog, sheet, toast, trạng thái |
| `src/features/shell/` | Khung app, thanh bên, thanh trên, menu người dùng, bảng phím tắt |
| `src/features/profiles/` | `filters.ts` (bộ lọc trên URL, chế độ xem đã lưu), bảng, ô, thanh lọc, dải số liệu, bảng nhanh, thao tác hàng loạt (`actions.tsx`), tạo profile, tab Tài khoản |
| `src/features/runtime/` | Mở/đóng (M2): `RuntimeProvider.tsx` (gọi API, thông báo, theo dõi trạng thái, heartbeat), `runState.ts` (nút nào, vì sao khóa), `RunControl.tsx`, `MyRuntimes.tsx` (Profile tôi đang mở), `RecoveryBlock.tsx` (khôi phục cho quản trị) |
| `src/features/palette/` | Bảng lệnh (cmdk) |
| `src/features/` khác | `auth`, `proxies`, `operators`, `audit`, `remote`, `settings` |
| `src/lib/` | Nhãn tiếng Việt, định dạng thời gian, `geo.ts` (bảng quốc gia), `proxyText.ts` (xem trước dòng proxy), `hotkeys.ts`, `ui.tsx` (giao diện, mật độ), `prefs.ts` |
| `src/styles/` | `tokens.css` (màu sáng/tối, chữ, bo góc, bóng), `base.css`, `components.css`, `shell.css`, `profiles.css`, `pages.css` |

Màu chữ phụ (`--text-tertiary`) và mọi cặp màu trạng thái/avatar đạt AA (≥ 4,5:1) ở cả hai giao diện;
`--text-muted` chỉ dùng cho icon, dấu phân cách.
