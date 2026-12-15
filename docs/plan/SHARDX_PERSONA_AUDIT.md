# Chấm 220 persona ShardX — 20/11/2026

Sinh bởi `scripts/audit_personas.py` (static + live). Chỉ số: mỗi persona bị trừ điểm theo
danh sách lỗi cụ thể, không có điểm cảm tính.

## Tổng quan

- Tổng: **220** persona — android 50, linux 19, macos 31, windows 120
- Hạng A (0 lỗi): **169** — linux 18, macos 31, windows 120
- Hạng B (1 lỗi): **1** · Hạng C (≥2 lỗi): **50**

## Lỗi gặp nhiều nhất

| Nhóm | Số persona |
| --- | --- |
| screen | 57 |
| platform | 51 |
| timezone | 50 |
| locale | 50 |
| ua | 7 |

## Hạng A — danh sách dùng được

**macos** (31): `mac-m1-air13`, `mac-m1-imac24`, `mac-m1-max-mbp14`, `mac-m1-max-mbp16`, `mac-m1-mbp13`, `mac-m1-pro-mbp14`, `mac-m1-pro-mbp16`, `mac-m2-air13`, `mac-m2-air15`, `mac-m2-max-mbp14`, `mac-m2-max-mbp16`, `mac-m2-mbp13`, `mac-m2-pro-mbp14`, `mac-m2-pro-mbp16`, `mac-m3-air13`, `mac-m3-air15`, `mac-m3-imac24`, `mac-m3-max-mbp14`, `mac-m3-max-mbp16`, `mac-m3-mbp14`, `mac-m3-pro-mbp14`, `mac-m3-pro-mbp16`, `mac-m4-air13`, `mac-m4-air15`, `mac-m4-imac24`, `mac-m4-max-mbp14`, `mac-m4-max-mbp16`, `mac-m4-mbp14`, `mac-m4-pro-mbp14`, `mac-m4-pro-mbp16`, `mac-m5-mbp14`
**windows** (120): `win-amd-00001114`, `win-amd-000015e7`, `win-amd-00001638`, `win-amd-00001681`, `win-arc`, `win-gt1030`, `win-gt710`, `win-gt720`, `win-gt730`, `win-gtx1050`, `win-gtx1050ti`, `win-gtx1060`, `win-gtx1070`, `win-gtx1080`, `win-gtx1650`, `win-gtx1650ti`, `win-gtx1660`, `win-gtx1660super`, `win-gtx1660ti`, `win-gtx750ti`, `win-hd`, `win-hd4400`, `win-hd4600`, `win-hd500`, `win-hd505`, `win-hd520`, `win-hd530`, `win-hd5300`, `win-hd5500`, `win-hd6000`, `win-hd610`, `win-hd615`, `win-hd620`, `win-hd630`, `win-intel-000046d4`, `win-intel-00007d45`, `win-intel-00007d55`, `win-intel-00007d67`, `win-intel-00007dd5`, `win-intel-0000a7ab`, `win-intel-0000a7ac`, `win-iris-plus`, `win-iris-xe`, `win-nvidia-00000fcd`, `win-nvidia-00002571`, `win-quadro-k1100m`, `win-quadro-k620`, `win-quadro-p1000`, `win-quadro-p2000`, `win-quadro-p4000`, `win-radeon-r4`, `win-radeon-r5`, `win-radeon-r7`, `win-radeon-r7200`, `win-radeon-r7240`, `win-radeon`, `win-rtx2000`, `win-rtx2060`, `win-rtx2060super`, `win-rtx2070`, `win-rtx2070super`, `win-rtx2080`, `win-rtx3050`, `win-rtx3060`, `win-rtx3060ti`, `win-rtx3070`, `win-rtx3070ti`, `win-rtx3080`, `win-rtx3080ti`, `win-rtx3090`, `win-rtx4050`, `win-rtx4060`, `win-rtx4060ti`, `win-rtx4070`, `win-rtx4070super`, `win-rtx4070ti`, `win-rtx4080`, `win-rtx4080super`, `win-rtx4090`, `win-rtx5050`, `win-rtx5060ti`, `win-rtx5070`, `win-rtx5070ti`, `win-rtx5080`, `win-rtx5090`, `win-rx460`, `win-rx480`, `win-rx550`, `win-rx560`, `win-rx5600xt`, `win-rx570`, `win-rx5700xt`, `win-rx580`, `win-rx590`, `win-rx6400`, `win-rx6600`, `win-rx6600xt`, `win-rx6700xt`, `win-rx6750xt`, `win-rx6800xt`, `win-rx7600xt`, `win-rx7700xt`, `win-rx7800xt`, `win-rx9060xt`, `win-uhd`, `win-uhd600`, `win-uhd605`, `win-uhd610`, `win-uhd615`, `win-uhd620`, `win-uhd630`, `win-uhd710`, `win-uhd730`, `win-uhd750`, `win-uhd770`, `win-vega10`, `win-vega11`, `win-vega3`, `win-vega6`, `win-vega8`
**linux** (18): `linux-gt1030`, `linux-gtx1050`, `linux-hd`, `linux-hd2500`, `linux-hd4000`, `linux-hd4600`, `linux-hd520`, `linux-hd5600`, `linux-intel-00009a49`, `linux-nvidia-0000174d`, `linux-rtx3060`, `linux-rx480`, `linux-uhd`, `linux-uhd610`, `linux-uhd620`, `linux-uhd630`, `linux-uhd770`, `linux-vega11`
**android** (0): —

## Hạng B/C — vì sao bị loại

| Persona | Lỗi |
| --- | --- |
| `android-anyreal-note56-x` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.447; timezone: unknown 'auto'; locale: no languages |
| `android-lenovo-tab-k10-gen-2` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 800x1280 outside android bounds; screen: phone aspect 0.625; timezone: unknown 'auto'; locale: no languages |
| `android-motorola-edge-40-neo` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-motorola-moto-g-power-2025` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.452; timezone: unknown 'auto'; locale: no languages |
| `android-motorola-moto-g85-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-motorola-moto-g86-power-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-nothing-phone-4a` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-oneplus-nord-5` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.454; timezone: unknown 'auto'; locale: no languages |
| `android-oneplus-nord-ce-2-lite-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.448; timezone: unknown 'auto'; locale: no languages |
| `android-oneplus-nord-ce-3-lite-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-oneplus-nord2-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-oppo-a6-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.459; timezone: unknown 'auto'; locale: no languages |
| `android-oppo-a78-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.447; timezone: unknown 'auto'; locale: no languages |
| `android-oppo-f31-pro-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.457; timezone: unknown 'auto'; locale: no languages |
| `android-oppo-reno-11` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.448; timezone: unknown 'auto'; locale: no languages |
| `android-oppo-reno13-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.455; timezone: unknown 'auto'; locale: no languages |
| `android-poco-m3-pro-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-poco-m4-pro` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-realme-12-pro-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.448; timezone: unknown 'auto'; locale: no languages |
| `android-realme-14x-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.449; timezone: unknown 'auto'; locale: no languages |
| `android-realme-15x-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.459; timezone: unknown 'auto'; locale: no languages |
| `android-realme-c55` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-realme-c63` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-realme-narzo-30` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-realme-p4x-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-redmi-note-13-pro-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-redmi-note-9-pro-max` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-redmi-pad-2` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 711x1138 outside android bounds; screen: phone aspect 0.625; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a13` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.448; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a16` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.462; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a24` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.462; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a35-5g-2` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.462; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a35-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.462; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a53-5g-uw` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.454; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-a54-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.462; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-f55-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-s24-ultra` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.462; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-tab-s10-fe-5g` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 823x1317 outside android bounds; screen: phone aspect 0.625; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-tab-s10-lite` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 880x1408 outside android bounds; screen: phone aspect 0.625; timezone: unknown 'auto'; locale: no languages |
| `android-samsung-galaxy-z-fold4` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 690x829 outside android bounds; screen: phone aspect 0.832; timezone: unknown 'auto'; locale: no languages |
| `android-uauu-u10-ru-2` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 686x1097 outside android bounds; screen: phone aspect 0.625; timezone: unknown 'auto'; locale: no languages |
| `android-uauu-u10-ru` | ua: android persona without Android/Mobile; platform: Linux armv81 != Linux armv8l; screen: 686x1097 outside android bounds; screen: phone aspect 0.625; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-i1927` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-iqoo-z6-lite-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.449; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-t2x-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.449; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-v2132` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.455; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-y19s-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.451; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-y200-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.45; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-y22` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.448; timezone: unknown 'auto'; locale: no languages |
| `android-vivo-y28-5g` | platform: Linux armv81 != Linux armv8l; screen: phone aspect 0.448; timezone: unknown 'auto'; locale: no languages |
| `linux-unknown-amdcedardr` | platform: Linux armv81 != Linux x86_64 |

## Kiểm live (engine thật)

Mẫu 8 persona, engine `ShardX`.

| Persona | UA | TZ | WebGL | CreepJS lies | CreepJS trash |
| --- | --- | --- | --- | --- | --- |
| `mac-m1-air13` | /157.0.0.0 Safari/537.36 | Europe/Warsaw | ANGLE (Apple, ANGLE Metal Re | 0 | WebGLRenderingContext.getParameter, WebGLRenderingContext.getParameter |
| `mac-m1-imac24` | /157.0.0.0 Safari/537.36 | Europe/Warsaw | ANGLE (Apple, ANGLE Metal Re | 0 | WebGLRenderingContext.getParameter, WebGLRenderingContext.getParameter |
| `win-amd-00001114` | /157.0.0.0 Safari/537.36 | Europe/Warsaw | ANGLE (AMD, AMD Radeon(TM) 8 | 0 | — |
| `win-amd-000015e7` | /157.0.0.0 Safari/537.36 | Europe/Warsaw | ANGLE (AMD, AMD Radeon (TM)  | 0 | — |
| `linux-gt1030` | /157.0.0.0 Safari/537.36 | Europe/Warsaw | ANGLE (NVIDIA, Vulkan 1.3.22 | 0 | WebGLRenderingContext.getParameter, WebGLRenderingContext.getParameter |
| `linux-gtx1050` | /157.0.0.0 Safari/537.36 | Europe/Warsaw | ANGLE (NVIDIA, Vulkan 1.3.24 | 0 | WebGLRenderingContext.getParameter, WebGLRenderingContext.getParameter |
| `android-anyreal-note56-x` |  |  |  | - | — |
| `android-lenovo-tab-k10-gen-2` |  |  |  | - | — |
