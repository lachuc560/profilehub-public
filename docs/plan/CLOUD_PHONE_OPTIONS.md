# Cloud phone / Android từ xa cho ProfileHub — khảo sát & khuyến nghị

**Ngày:** 04/11/2026 · **Người làm:** Little Code Sauce (subagent) · **Trạng thái:** nghiên cứu, chưa chốt ADR
**Phạm vi:** tính năng "remote Android system" cho **phiên bản sau** — mỗi tài khoản marketing/shop một thiết bị Android chạy trên cloud/server, truy cập từ xa, mỗi thiết bị một danh tính mạng riêng.
**Cách đọc:** số liệu chỉ ghi khi đã fetch được trang nguồn (xem §6). Chỗ nào chưa có nguồn thì ghi **chưa kiểm chứng**, không đoán.

---

## 0. Kết luận ngắn

| | Chọn gì | Vì sao | Tiền / 10 thiết bị / tháng |
| --- | --- | --- | --- |
| **Mua ngay (khuyến nghị)** | **GeeLark** gói Base + Monthly rental | ARM thật, Android 9–15, có **ADB + API + webhook** ngay từ gói Base, proxy gắn theo từng máy, không cần tự nuôi hạ tầng | ~**$299** (rental $29,9/máy) hoặc ~**$360** nếu trả theo phút + trần $1,20/máy/ngày |
| **Tự dựng MVP** | **redroid trên 1 VPS Linux + scrcpy/ws-scrcpy + ADB qua WebSocket** | Kiểm soát egress IP từng container, không phụ thuộc nhà cung cấp, chi phí hạ tầng ~$24/máy | ~**$240** hạ tầng + **25–35 người-ngày** công dựng |
| **Không làm** | Device farm thương mại kiểu BrowserStack/AWS Device Farm/Firebase | Thiết bị **dùng-một-lần**, reset sau phiên, không giữ đăng nhập, không ghim proxy theo máy | Rẻ hơn nhưng sai mục tiêu "long-lived, logged in" |
| **Chốt kỹ thuật quan trọng** | Mọi emulator tự dựng (redroid/Waydroid/Android-x86/docker-android) **trượt Play Integrity `MEETS_DEVICE_INTEGRITY`** | Không có khóa attestation trong TEE + không phải thiết bị Google-certified | Ảnh hưởng trực tiếp app nào bắt buộc integrity |

---

## 1. GeeLark thực chất là gì

**Định danh:** 42 STUDIO PTE. LTD, 25 Seah Street #02-01, Singapore (footer trang chủ). Sản phẩm: cloud phone, multi-account browser, phone farm, remote phone, "android emulator alternative" ([geelark.com](https://www.geelark.com/), [product/cloud-phone](https://www.geelark.com/product/cloud-phone/)).

### 1.1 Kiến trúc như công bố

| Thành phần | Nội dung công bố | Ghi chú |
| --- | --- | --- |
| Substrate | "cloud phones run Android on **ARM-based mobile hardware**" ([blog so sánh](https://www.geelark.com/blog/cloud-phone-vs-android-emulator-review-comparison/)) | Không công bố chip/hãng; **chưa kiểm chứng** là SoC thật hay ARM server ảo hoá |
| Android | 9, 10, 11, 12, 13, 14, 15 (FAQ pricing); blog ghi 9–**16** | Mâu thuẫn giữa 2 trang → coi 9–15 là chắc chắn |
| Cách ly | "one account per cloud phone", mỗi máy có device info riêng (model, IMEI, MAC theo blog) | Không công bố chi tiết fingerprint engine |
| Truy cập | Web workspace + app desktop; điều khiển từ xa | Stream qua web, không phải ADB trực tiếp ra Internet |
| Điều khiển lập trình | **API + ADB + webhook**: create/start/stop/query/update/clone, app & file, "send Android commands" ([features/api](https://www.geelark.com/features/api/)) | ADB nằm trong gói **Base** trở lên, không có ở Free |
| Proxy | HTTP/HTTPS/SOCKS5, import 100 cái/lần, nhận residential/DC/mobile/dynamic/static, gán theo từng cloud phone ([proxy-management](https://www.geelark.com/features/proxy-management/)) | Proxy **không** nằm trong giá máy — tính riêng |
| Số điện thoại | Không thấy bán số/SMS trên site | "Cloud phone number" là thị trường khác, GeeLark bán **thiết bị**, không bán số |

### 1.2 Giá (niêm yết 04/11/2026, có banner Black Friday −35%)

| Hạng mục | Giá | Ghi chú |
| --- | --- | --- |
| Free | $0 | 2 profile, 1 seat, 10 lần mở/ngày, 10 lần tạo/ngày |
| Base | **$5/tháng** (5 profile + 60 phút bonus) → $139/tháng (1.000 profile) | Trả năm: 5 profile = $3,25/tháng. Có API + ADB |
| Pro | **$19/tháng** (20 profile + 60 phút) → $249/tháng (900 profile) | Thêm tạo hàng loạt, clone, Synchronizer, analytics; trần 50.000 profile |
| Custom | Báo giá | >10.000 profile |
| Dùng theo phút | **$0,007/phút** mặc định | Trần **$1,20/máy/ngày** với tài khoản trả phí ⇒ tối đa ~$36/máy/tháng |
| **Monthly rental** | **$29,9/máy/tháng**, không giới hạn phút | Giảm giá nếu thuê dài (**chưa kiểm chứng** mức giảm) |
| Parallel | $39,9/parallel/tháng | "Slot không tính phút" cho phiên dài, chạy song song |
| Time add-on | 2.000 phút $13,30 (−5%) … 10 triệu phút $43.255 (−38,25%) | Không hết hạn; đơn giá ~$0,00665 → $0,00433/phút |

**Suy ra cho ProfileHub:** một máy chạy 24/7 mà trả theo phút sẽ chạm trần $36/tháng → **rental $29,9 rẻ hơn**. Máy chỉ bật khi có việc (2–4 h/ngày) thì trả phút rẻ hơn nhiều (2h/ngày ≈ $25/tháng, 1h/ngày ≈ $12,6).
**Mua tối thiểu:** gói trả phí nhỏ nhất = Base 5 profile $5/tháng; một thiết bị luôn-bật thực tế = $29,9/tháng.

### 1.3 Điểm phải biết trước khi cam kết

- **"Max daily opens"** bị giới hạn theo gói (Base = số profile × 200/ngày, Pro = × 500/ngày) → thiết kế phải chịu được việc **không** restart máy vô hạn; đừng lấy restart làm cơ chế chữa lỗi.
- Tài liệu API là SPA ([open.geelark.com/api](https://open.geelark.com/api)) — **không** đọc được endpoint cụ thể mà không mở app; danh sách path chính xác **chưa kiểm chứng**.
- Không có cam kết nào về **vị trí địa lý của thiết bị** theo từng máy (chọn region hay không: **chưa kiểm chứng**) → IP ra Internet do proxy của mình quyết định, không do "máy ở đâu".

---

## 2. So sánh các lựa chọn thương mại

Cột "Ghim proxy/máy" = có gán được **một proxy riêng cho từng thiết bị** và giữ nó ổn định. "Long-lived" = giữ được trạng thái đăng nhập qua nhiều ngày.

| Sản phẩm | Thực chất là gì | Ghim proxy/máy | Tự động hoá | Giá / máy / tháng | Long-lived? |
| --- | --- | --- | --- | --- | --- |
| **GeeLark** | Cloud phone ARM + browser antidetect | ✅ trong dashboard, gán theo máy | ✅ API + ADB + webhook (Base+) | $29,9 rental; $36 trần theo phút | ✅ |
| **MoreLogin Cloud Phone** | "ARM-based servers", cùng hệ sinh thái antidetect browser | ✅ (network isolation theo máy) | API có ở gói trả phí (**chưa kiểm chứng** mức ADB) | **từ $25**; $0,006/phút khi bật, **$0 khi tắt** | ✅ |
| **DuoPlus** | Cloud phone (PTE. LTD, Singapore) | ✅ | API có (**chưa kiểm chứng** ADB) | **$16,91** monthly startup; $0,0042/phút; volume tới $0,085/máy (claim −95,75%, **chưa kiểm chứng**) | ✅ |
| **Redfinger** | Cloud Android cho game, server US/Taiwan/Singapore, "100% native Android" | Chưa rõ | Client app, không thấy API công khai | Gói VIP/KVIP/SVIP/XVIP, **giá không công bố** (trong app) | ✅ |
| **VMOS Cloud** | Cloud phone + AI agent, **tự nhận "Play Integrity Passed / SafetyNet Passed / Widevine L1"** | Chưa rõ | AI workflow, API **chưa kiểm chứng** | Không công bố | ✅ |
| **LDCloud** | Cloud Android Hồng Kông, multi-instance, 24/7 | Chưa rõ | App đa nền tảng, API **chưa kiểm chứng** | Không công bố | ✅ |
| **MuMu / NetEase cloud** | MuMu Player = **emulator cục bộ** (không phải cloud); 网易云手机 thiên game, thị trường TQ | ❌ | ❌ | — | ❌ cho mục tiêu của mình |
| **Genymotion SaaS** | **Emulator ảo** trên cloud, không phải máy thật | Qua cấu hình mạng của instance (**chưa kiểm chứng** proxy theo máy) | ✅ ADB + REST | **$0,06/phút/thiết bị đang chạy** ≈ $2.592 nếu 24/7 | ⚠️ giữ được nhưng đắt |
| **Genymotion Desktop** | Emulator trên máy mình | ✅ (theo máy vật lý) | ✅ ADB | $479,99/năm/user (Business) | ❌ (máy local, không phải "cloud") |
| **BrowserStack App Live** | **Máy thật** 30.000+ thiết bị, 365+ model — nhưng là **sản phẩm test** | ❌ | Hạn chế (App Live là thao tác tay) | Từ $12,50/tháng (năm) cho web; App Live theo user (**chưa kiểm chứng** tier) | ❌ phiên ngắn, máy trả về trạng thái sạch |
| **LambdaTest real device** | Máy thật, cloud test | ❌ | ✅ Appium/ADB hạn chế | $15 / $29 / $39 theo parallel (**chưa kiểm chứng** tier nào gồm real device) | ❌ |
| **Firebase Test Lab** | Máy ảo + máy thật, chạy **test tự động** | ❌ | ✅ (test runner) | Ảo **$1/giờ/thiết bị**, thật **$5/giờ/thiết bị**; có quota free | ❌ |
| **AWS Device Farm** | Máy thật, chạy test/remote access | ❌ | ✅ | **$0,17/phút/thiết bị**; 1.000 phút free; unmetered **$250/slot/tháng** | ❌ slot = concurrency, không ghim máy |
| **Samsung Remote Test Lab** | Máy Galaxy thật, miễn phí cho developer | ❌ | ❌ | $0 | ❌ phiên ngắn, giới hạn/ngày (**chưa kiểm chứng** con số) |
| **Huawei KooPhone** | Cloud phone ARM trên Huawei Cloud: 1080p, <100 ms, 10+ cảm biến giả lập, API/SDK, chống chụp màn hình | ✅ qua VPC/network | ✅ API/SDK | Theo máy/tháng trên bảng giá Huawei (**chưa kiểm chứng** số) | ✅ |
| **Alibaba Cloud ECS + Android** | IaaS thuần: phải tự dựng Android (nested virt cho Android-x86, hoặc container cần `binder`) | ✅ (EIP/NAT theo instance) | ✅ (tự viết) | Giá ECS theo region (**chưa kiểm chứng**) | ✅ nhưng là "tự dựng" |
| **KVM Android VPS giá rẻ** | VPS KVM bán sẵn image Android 9/11/13 | ✅ (1 IPv4/instance) | ✅ ADB nếu mở | $5–15/máy (**chưa kiểm chứng** nhà bán cụ thể) | ⚠️ image cũ, không cập nhật, IP datacenter bẩn |

**Đọc bảng này thế nào:** chỉ 6 dòng đầu (cloud phone chuyên dụng) và KooPhone là "một máy, một tài khoản, sống lâu, ghim proxy". Toàn bộ nhóm test cloud (BrowserStack → Samsung RTL) bị loại vì thiết kế của họ là **dùng xong trả lại** — không giữ cookie/đăng nhập, không ghim danh tính mạng, và ToS cấm dùng làm nơi nuôi tài khoản production.

---

## 3. Tự dựng: open-source & self-hosted

### 3.1 Bảng tổng hợp

Số sao/ngày push lấy từ GitHub API ngày 04/11/2026. "Người-ngày" là **ước lượng của em**, chưa đo.

| Stack | Bản chất | Yêu cầu kernel/host | macOS | ARM Mac | Play Integrity | Người-ngày | $/máy/tháng |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **redroid** ([repo](https://github.com/remote-android/redroid-doc), 7,1k★, push 05/2026) | Android trong Docker (8.1→16), multi-arch | **`binder_linux` + `ashmem_linux`** trên kernel host, container `--privileged`, adb 5555 | ❌ (Docker Desktop không có module) | ❌ | ❌ | 5–8 (1 host + API) | ~$24 (2 vCPU/4 GB) |
| **Waydroid** ([repo](https://github.com/waydroid/waydroid), 12,5k★, push 10/2026) | Container dùng namespace, image LineageOS Android 13 | binder trong kernel + **phiên Wayland**; GPU host | ❌ | ❌ | ❌ | 6–10 (thêm compositor headless) | ~$24 |
| **docker-android** ([repo](https://github.com/budtmo/docker-android), 16,1k★, push 02/11/2026) | **Android Emulator (x86) trong Docker** + noVNC + Appium + MCP | **/dev/kvm** (nested virt nếu trong VM) | ❌ | ❌ (image x86) | ❌ | 3–5 | ~$24 |
| **Android-x86** ([site](https://www.android-x86.org/)) | Port AOSP lên x86, ISO cài như PC | KVM/QEMU, GPU passthrough hoặc virgl | ⚠️ chỉ trong VM Linux | ❌ | ❌ | 4–6 | ~$24 |
| **Bliss OS** ([site](https://blissos.org/)) | Fork Android-x86 | như trên | ⚠️ | ❌ | ❌ | 4–6 | ~$24 |
| **LineageOS trong QEMU/Proxmox** | Máy ảo Android đầy đủ | KVM + image tự build | ❌ | ❌ | ❌ | 8–12 (build image) | ~$24–48 |
| **STF / DeviceFarmer** ([repo](https://github.com/DeviceFarmer/stf), 4,6k★, push 02/11/2026) | **Device farm máy thật qua USB**, web UI, `adb connect`, reservation | Linux + USB hub + adb; KHÔNG cần KVM | ❌ (cần USB) | ❌ | ✅ (máy thật) | 4–6 | tiền máy thật |
| **scrcpy** ([repo](https://github.com/Genymobile/scrcpy), 154k★) | Client stream/điều khiển qua ADB | không | ✅ | ✅ | — | 0 (dùng sẵn) | $0 |
| **ws-scrcpy** ([repo](https://github.com/NetrisTV/ws-scrcpy), 2,6k★, push 31/10/2026) | Web client scrcpy: WebSocket + MSE/WebCodecs/wasm | Node + adb | ✅ (dev) | ✅ | — | 5–8 (multi-tenant) | $0 |
| **ya-webadb / Tango** ([repo](https://github.com/yume-chan/ya-webadb), 3,3k★) | ADB client chạy trong browser/Node, MIT | không | ✅ | ✅ | — | 2–4 | $0 |
| **noVNC** ([repo](https://github.com/novnc/noVNC)) | VNC trong browser | VNC server trong guest | ✅ | ✅ | — | 2–3 | $0 |
| **Appium** ([repo](https://github.com/appium/appium), 22,2k★, push 04/11/2026) | Automation | không | ✅ | ✅ | — | 3–5 | $0 |
| **KVM + virgl** | GPU ảo cho VM Android | kernel host + mesa virgl | ❌ | ❌ | ❌ | 5–10 | +$ (GPU host) |

### 3.2 Chi tiết đáng chú ý

**redroid** — lựa chọn số 1 nếu tự dựng:
- README nêu rõ: cần `modprobe binder_linux devices="binder,hwbinder,vndbinder"` và `ashmem_linux`; chạy `--privileged`; **cảnh báo không được mở cổng 5555 ra Internet** (mất cả host).
- **Vướng luật nội bộ:** `--privileged` trái luật cứng trong `AGENTS.md` ("không dùng container privileged"). ⇒ redroid phải nằm trên **máy chủ riêng, ngoài runtime plane hiện tại**, và cần ADR trước khi đưa vào repo. Đây là lý do đủ để coi nó là "đường lui", không phải đường chính.
- **Proxy theo từng máy ngay ở tầng Android**: `androidboot.redroid_net_proxy_type/host/port/exclude_list/pac` → đúng nhu cầu "per-device network identity", không phải nhồi extension proxy vào app.
- GPU: `androidboot.redroid_gpu_mode=host|guest`; mặc định 30 FPS khi có GPU, **15 FPS khi không** → VPS không GPU là bài toán "dùng được nhưng không mượt".
- ARM app trên x86: có sẵn `libndk_translation` trong image publish (chạy app arm trên x86).
- WebRTC streaming: README ghi **"plan to port"** — **chưa có**, nên tầng stream vẫn phải tự làm.

**Waydroid** — cùng họ container nhưng thiết kế cho desktop: cần **phiên Wayland** và binder trong kernel; chạy headless trên server phải tự dựng compositor (weston headless/wayvnc). Không phải kiến trúc multi-tenant.

**docker-android** — thực chất là Android **Emulator** trong container, cần KVM; có noVNC + `adb connect` + Appium. Chỉ dùng để test, không dùng làm "máy cho tài khoản".

**STF/DeviceFarmer** — vẫn sống, không archived, hỗ trợ Android 2.3.3→15, có `adb connect`, reservation theo user, group thiết bị, iOS experimental. Đây là cách duy nhất để **máy thật** mà vẫn tự chủ — nhưng phải có máy thật + USB, tức là mô hình "phone farm" vật lý.

**Tầng stream** — 3 lựa chọn thực tế:
1. `scrcpy-server` + WebSocket (ws-scrcpy) → nhẹ, 1–3 Mbps/thiết bị, cần code multi-tenant + auth.
2. Android-x86/Waydroid trong VM + VNC + noVNC → nặng hơn, nhưng "cả màn hình" và dễ làm nhất.
3. WebRTC tự viết quanh scrcpy → chất lượng tốt nhất, **không có sẵn**, 10–15 người-ngày.

**Play Integrity — nói thẳng:** mọi emulator/container tự dựng đều **trượt** `MEETS_DEVICE_INTEGRITY`. Play Integrity API đánh giá bằng "hardware-backed security signals" và nêu rõ nó phát hiện "emulated environments" ([tài liệu Google](https://developer.android.com/google/play/integrity/overview)); SafetyNet đã khai tử hoàn toàn **01/2025** ([timeline](https://developer.android.com/privacy-and-security/safetynet/deprecation-timeline)). Không có keybox trong TEE thì không qua. → Nếu app mục tiêu bắt buộc integrity, tự dựng là **bế tắc kỹ thuật**, không phải vấn đề công sức.

### 3.3 Chi phí ở quy mô

Neo giá thật: DigitalOcean Droplet **2 vCPU / 4 GiB / 80 GiB = $24/tháng**; 8 vCPU/16 GiB = $96/tháng ([pricing](https://www.digitalocean.com/pricing/droplets)) → nhồi 4 instance redroid lên máy 16 GiB vẫn ~$24/instance.

| Quy mô | Hạ tầng | Ghi chú |
| --- | --- | --- |
| 10 máy | 3 × 8 vCPU/16 GiB = **$288/tháng** | Chừa 1 slot dự phòng/box |
| 50 máy | 13–17 box → **$1.250–1.630/tháng** | Cộng proxy ($1,5–5/máy — **chưa kiểm chứng** giá thị trường) |
| Ẩn phí | **25–35 người-ngày** lần đầu + 0,2–0,5 người/tháng vận hành | Build image, vá, theo dõi, restart |

So với GeeLark rental $29,9 × 50 = **$1.495/tháng**: tự dựng **không rẻ hơn** ở 50 máy, chỉ thắng khi (a) cần kiểm soát egress IP tuyệt đối, (b) cần volume >200 máy, (c) không muốn dữ liệu đăng nhập nằm ở cloud bên thứ ba.

---

## 4. Khuyến nghị

### (a) Mua ngay — GeeLark, 10 máy trước

**Chọn GeeLark, không phải DuoPlus/MoreLogin**, vì 3 thứ đã kiểm chứng được: **ADB + API + webhook có ngay từ gói Base $5**, **ARM thật**, và **proxy gán theo từng máy trong dashboard**.

| Hạng mục | 10 máy | 50 máy |
| --- | --- | --- |
| Subscription | Base 10 profile = **$9/tháng** | Base 50 profile = **$19/tháng** |
| Máy (rental 24/7) | 10 × $29,9 = **$299** | 50 × $29,9 = **$1.495** |
| Máy (theo phút, 4h/ngày) | ~10 × $50 = $500 → **dùng rental** | như trên |
| Máy (theo phút, 1h/ngày) | ~10 × $12,6 = **$126** | ~$630 |
| Proxy | 10 × ($1,5–5) = **$15–50** | $75–250 |
| **Tổng/tháng** | **~$320–360** | **~$1.590–1.760** |

Quy tắc chọn gói: **luôn-bật → rental $29,9**; **bật <2h/ngày → trả phút**. Đừng mua Parallel ($39,9) trừ khi cần nhiều phiên song song dài trên cùng profile.

Việc cần làm trước khi trả tiền (1 ngày):
1. Mua gói Base nhỏ nhất, tạo **1 máy**, xác nhận 3 câu: API tạo/start/stop được không; ADB ra được tới máy không (qua endpoint nào); có gán proxy riêng và **kiểm tra IP ra** đúng proxy không.
2. Đo thời gian boot→ready và hành vi khi hết "max daily opens".
3. Kiểm tra app mục tiêu có gọi Play Integrity không (logcat/`dumpsys`), để biết GeeLark có đủ hay không.

### (b) Tự dựng MVP — chỉ để học và để dành đường lui

**Stack:** 1 VPS Linux (KVM, root, kernel cho phép `modprobe binder_linux`) → Ubuntu 24.04 → Docker → N container `redroid/redroid:13.0.0_64only-latest`, mỗi container: `-v /data/<id>:/data`, `androidboot.redroid_net_proxy_*` trỏ proxy riêng, `--memory=3g --cpus=2`; adb **không** publish ra ngoài, chỉ nghe trên loopback + agent làm tunnel; stream bằng ws-scrcpy; automation bằng Appium.

**Ranh giới với repo:** box này là **hạ tầng ngoài** — worker ProfileHub chỉ gọi API của nó, không nhúng container `--privileged` vào runtime plane. Nếu sau này muốn nhúng, phải có ADR vì nó đụng luật "không privileged" trong `AGENTS.md`.

**Nó KHÔNG làm được:**
- Không qua Play Integrity/SafetyNet → app nào bắt buộc thì chết.
- Không "giống máy thật" ở tầng cảm biến: không camera thật, không modem, không SIM, không GPS thật (chỉ giả lập), không Widevine L1 → app video/ngân hàng/nhiều app TQ sẽ từ chối.
- Không mượt nếu VPS không GPU (15 FPS mặc định); không có WebRTC sẵn.
- Không chịu được 1 máy/1 IP công cộng rẻ: mỗi instance cần IP riêng hoặc ít nhất proxy riêng, nếu không thì "per-device identity" chỉ là danh nghĩa.

**Điều kiện dừng:** nếu sau 10 người-ngày mà tỷ lệ app mục tiêu chạy được <80%, dừng và quay lại phương án (a).

### (c) Tích hợp gì vào ProfileHub trước

Nguyên tắc: **không tạo hệ thống song song**. Thiết bị Android là **một loại worker**, để thừa hưởng nguyên placement / lease / fencing / audit đã review.

**Lý do dùng `worker` thay vì bảng rời:** `runtime.worker_id` NOT NULL, `profile_lease.worker_id` FK, `engine_qualification(engine_build_id, worker_class)` — tất cả đã có. Thêm một dòng `worker` với `worker_class='android_cloud'` là có ngay chỗ đặt, chỗ khoá, chỗ ghi audit.

```sql
-- 0017_android_device.sql (ĐỀ XUẤT — chưa viết, cần ADR ngắn vì đụng bất biến lease)
-- Worker Android: 1 thiết bị = 1 worker, capacity_slots = 1.
-- host_os = 'android', arch = 'arm64' | 'x86_64' (cột đã có từ 0014/0001).

CREATE TABLE android_device (
    worker_id          text PRIMARY KEY REFERENCES worker(id),
    workspace_id       uuid NOT NULL REFERENCES workspace(id),
    provider           text NOT NULL,          -- 'geelark' | 'duoplus' | 'morelogin' | 'self_redroid' | 'self_devicefarm'
    provider_device_id text NOT NULL,
    android_version    text NOT NULL,
    build_fingerprint  text NOT NULL,          -- ro.build.fingerprint, để phát hiện máy bị đổi
    adb_host           text NOT NULL,          -- chỉ trong mạng nội bộ / tunnel
    adb_port           integer NOT NULL CHECK (adb_port BETWEEN 1 AND 65535),
    adb_secret_id      uuid REFERENCES secret(id),   -- token/ADB key nằm trong vault
    proxy_id           uuid REFERENCES proxy(id),    -- 1 proxy / 1 máy
    device_state       text NOT NULL DEFAULT 'stopped'
                       CHECK (device_state IN ('stopped','booting','ready','in_use','error')),
    last_boot_at       timestamptz,
    UNIQUE (provider, provider_device_id)
);

CREATE TABLE profile_android_binding (
    profile_id uuid PRIMARY KEY REFERENCES browser_profile(id),
    worker_id  text NOT NULL UNIQUE REFERENCES android_device(worker_id),
    bound_at   timestamptz NOT NULL DEFAULT now()
);
```

**Lease:** mở rộng `profile_lease` thêm `lease_kind='android'` + cột `android_worker_id`, thay vì bảng lease thứ hai — vì PK `profile_id` chính là thứ bảo đảm "một profile chỉ có một người giữ". Đổi CHECK constraint là đụng bất biến đã review → theo `AGENTS.md` phải có ADR ngắn trước khi code.

**Luồng ghép máy (giống hệt desktop D4 đã hoạch định):**
1. Admin bấm "Thêm thiết bị Android" → API trả **mã ghép 8 ký tự**, hết hạn 15 phút, ghi `audit_event('android.device.pair_issued')`.
2. Agent (script chạy trên box tự dựng, hoặc worker gọi API GeeLark) đổi mã → nhận `worker_credential` (chỉ lưu `token_sha256`, như 0007).
3. Agent long-poll `worker_command` với kind mới `android_start`/`android_stop`/`android_checkpoint`.
4. Mọi thao tác mở/đóng ghi `audit_event`, kèm `fencing_token` — không có ngoại lệ.

**API tối thiểu (đặt cạnh `/machines` đã có):**

| Endpoint | Việc |
| --- | --- |
| `POST /android/devices` | tạo mã ghép |
| `GET /android/devices` | danh sách + trạng thái + proxy + app đã cài |
| `POST /android/devices/{id}/open` | cấp lease + start + preflight egress qua proxy |
| `POST /android/devices/{id}/close` | checkpoint (tar `/data` hoặc snapshot của vendor), nhả lease |
| `GET /android/devices/{id}/screen` (WS) | stream (ws-scrcpy sau proxy có auth) |
| `PUT /android/devices/{id}/proxy` | đổi proxy = đổi danh tính mạng, phải ghi audit + yêu cầu preflight lại |

**Ba thứ KHÔNG nên làm:** (1) mở ADB 5555 ra Internet; (2) để UI giả "đã kết nối" khi chưa có backend; (3) đồng bộ hành vi kiểu tự like/comment/nuôi tài khoản — trái luật cứng trong `AGENTS.md` (mục "Nền tảng"), và đó cũng là thứ dễ bị platform gắn cờ nhất.

---

## 5. Rủi ro

| Rủi ro | Thực tế | Cách giảm |
| --- | --- | --- |
| **Attestation / Play Integrity** | Thiết bị không Google-certified hoặc emulator → `deviceIntegrity` fail; SafetyNet đã chết từ 01/2025 | Dùng cloud phone ARM thật (GeeLark/KooPhone/VMOS claim); test app mục tiêu trước khi mua 50 máy; chấp nhận rằng một số app sẽ không bao giờ chạy |
| **Chất lượng IP** | IP datacenter bị chấm điểm xấu; "máy sạch" mà IP bẩn vẫn bị khoá. IP quan trọng hơn fingerprint | Proxy residential/mobile **tĩnh** theo từng tài khoản; một tài khoản = một IP, không đổi IP giữa chừng; đo IP ra thật (`curl ifconfig.me` từ trong máy) trước khi login |
| **ToS của nền tảng** | Meta/TikTok cấm nhiều tài khoản một người, cấm automation không chính thức; nhà cung cấp cloud phone không chịu trách nhiệm khi tài khoản bị ban | Chỉ dùng API chính thức để đăng (đúng luật dự án); không tự động hoá hành vi; giữ phương án "mất tài khoản" trong kế hoạch kinh doanh |
| **Dữ liệu phiên đăng nhập** | Cookie/session nằm trên thiết bị của người khác; mã hoá at-rest và log truy cập của vendor **chưa kiểm chứng** | Hợp đồng/DPA có điều khoản xoá dữ liệu; không lưu mật khẩu trên máy; ưu tiên nhà cung cấp cho export snapshot; rà soát nghĩa vụ bảo vệ dữ liệu cá nhân (Nghị định 13/2023/NĐ-CP) |
| **Chi phí máy nhàn rỗi** | 50 máy rental = $1.495/tháng dù không ai dùng | Bật/tắt theo phiên (Android giữ state trên `/data`, tắt máy **không** mất đăng nhập); đặt ngân sách theo giờ/ngày; cảnh báo khi máy bật >N giờ không có thao tác |
| **Phụ thuộc nhà cung cấp** | Đổi vendor = đổi device fingerprint, dễ mất tài khoản | Luôn giữ **snapshot `/data`** xuất được; ghi `build_fingerprint` để biết máy đã đổi; thiết kế bảng `android_device` không phụ thuộc schema vendor |
| **Vận hành** | 50 máy = 50 thứ có thể treo, hết dung lượng, hết hạn proxy | Health check mỗi 5 phút; `device_state='error'` phải hiện trên UI; không tự restart vô hạn (bị "max daily opens") |

---

## 6. Nguồn đã fetch (04/11/2026)

**GeeLark:** [pricing](https://www.geelark.com/pricing/) · [cloud-phone](https://www.geelark.com/product/cloud-phone/) · [android-emulator alternative](https://www.geelark.com/product/android-emulator/) · [API](https://www.geelark.com/features/api/) · [proxy](https://www.geelark.com/features/proxy-management/) · [blog so sánh ARM vs emulator](https://www.geelark.com/blog/cloud-phone-vs-android-emulator-review-comparison/) · [open API portal](https://open.geelark.com/api)

**Thương mại:** [MoreLogin Cloud Phone](https://www.morelogin.com/cloud-phone) · [DuoPlus pricing](https://www.duoplus.net/pricing) · [Redfinger](https://www.redfinger.com/pricing) · [VMOS Cloud](https://www.vmoscloud.com/) · [LDCloud](https://www.ldcloud.net/) · [Genymotion pricing](https://www.genymotion.com/pricing/) · [BrowserStack App Live](https://www.browserstack.com/app-live) · [LambdaTest pricing](https://www.lambdatest.com/pricing) · [Firebase pricing](https://firebase.google.com/pricing) · [AWS Device Farm pricing](https://aws.amazon.com/device-farm/pricing/) · [Samsung Remote Test Lab](https://developer.samsung.com/remote-test-lab) · [Huawei KooPhone](https://www.huaweicloud.com/product/koophone.html) · [Alibaba Cloud ECS](https://www.alibabacloud.com/product/ecs)

**Tự dựng:** [redroid-doc](https://github.com/remote-android/redroid-doc) · [Waydroid](https://github.com/waydroid/waydroid) + [docs](https://docs.waydro.id/) · [docker-android](https://github.com/budtmo/docker-android) · [scrcpy](https://github.com/Genymobile/scrcpy) · [ws-scrcpy](https://github.com/NetrisTV/ws-scrcpy) · [DeviceFarmer/stf](https://github.com/DeviceFarmer/stf) · [ya-webadb](https://github.com/yume-chan/ya-webadb) · [noVNC](https://github.com/novnc/noVNC) · [Appium](https://github.com/appium/appium) · [Android-x86](https://www.android-x86.org/) · [Bliss OS](https://blissos.org/)

**Nền tảng / hạ tầng:** [Play Integrity overview](https://developer.android.com/google/play/integrity/overview) · [SafetyNet deprecation](https://developer.android.com/privacy-and-security/safetynet/deprecation-timeline) · [DigitalOcean droplets](https://www.digitalocean.com/pricing/droplets)

**Nội bộ đã đọc:** `AGENTS.md`, `docs/plan/DESKTOP_PLAN.md`, `backend/profilehub/migrations/0001,0003,0007,0008,0014`, `engines/devices.py` (lưu ý: chữ "device" trong repo hiện đã dùng cho **device preset của profile trình duyệt** — bảng mới nên đặt tên `android_device` để không lẫn).
