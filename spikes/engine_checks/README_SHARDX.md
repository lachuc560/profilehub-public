# Đo engine ShardX (ShardBrowser) — 20/11/2026

Ba script trong thư mục này đo engine Chromium 157 của ShardBrowser để so với fpc 148 đang dùng.
Engine tải từ manifest công khai của họ (`runtime.json` → R2), không cần đăng nhập:

```bash
curl -s https://raw.githubusercontent.com/ProxyShard/ShardBrowser/main/runtime.json   # xem phiên bản + etag
curl -L -o engine.zip https://pub-e57a7c60f6934eb09a6600bf2fc59cdc.r2.dev/ShardX-Mac-arm64.zip   # 168 MB
unzip -q engine.zip -d engine      # engine/ShardX-Mac-arm64/ShardX.app
curl -L -o fp.zip https://pub-e57a7c60f6934eb09a6600bf2fc59cdc.r2.dev/ShardX-Fingerprints.zip      # 3.3 MB, 220 profile
```

Chạy (từ thư mục `profilehub/`):

```bash
backend/.venv/bin/python spikes/engine_checks/shardx_fingerprint_probe.py   # UA, WebGL, timezone từ profile
backend/.venv/bin/python spikes/engine_checks/shardx_sites_probe.py         # CreepJS / Sannysoft / WebRTC
backend/.venv/bin/python spikes/engine_checks/tls_fingerprint_probe.py <exe> '["--args"]' <label>   # JA3/JA4
```

Kết quả ghi trong `docs/plan/SHARDBROWSER_EVAL.md`.
