import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const OUT = path.join(path.dirname(fileURLToPath(import.meta.url)), 'out');
const report = JSON.parse(fs.readFileSync(path.join(OUT, 'report.json'), 'utf8'));
const reportSum = fs.readFileSync(path.join(OUT, 'report.json.sha256'), 'utf8').trim();
const m = report.manifest;
const esc = (v) => (v === undefined || v === null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v)).replace(/\|/g, '\\|');

const perOs = Object.entries(report.identity).map(([os, r]) => {
  const loopPass = r.geolocation.every((g) => g.loopback?.pass === true && g.loopback?.isSecureContext === true);
  return { os, r, loopPass };
});
const allStable = perOs.every(({ r }) => r.committedUnstable.length === 0);
const noMismatch = perOs.every(({ r }) => r.expectedMismatches.length === 0);
const noErrors = perOs.every(({ r }) => r.errors.length === 0);
const geoPass = perOs.every(({ loopPass }) => loopPass);
const failClosedOk = report.failClosed.every((c) => (c.stage === 'startup' ? c.exitedNonZero : c.tabRefused && c.browserProcessesAfterRefusal.length === 0) && c.expectedMessageInLog);
const devPass = allStable && noMismatch && noErrors && geoPass && failClosedOk;

const L = [];
L.push('# Spike S1.1 — identity qua server Camofox đã vá (S1a, chạy lại theo REVIEW_S1_1)');
L.push('');
L.push(`Nhãn evidence: **${m.label}**. Đây là spike, không phải Gate 1.`);
L.push('');
L.push('## Kết luận');
L.push('');
if (devPass) {
  L.push('> **S1.1 DEV (arm64): ĐẠT theo tiêu chí OPUS_TASK S1.1 và REVIEW_S1_1 §4.** Các giá trị đo lặp lại ổn định qua ba container mới cho mỗi target OS, ngoại trừ canvas vốn không cam kết. Giá trị đo khớp cấu hình identity (bảng kỳ vọng/thực tế). Geolocation trên origin secure context trả tọa độ khớp identity trong mọi lần chạy. **Production: NOT QUALIFIED** — phải chạy lại trên x86_64 (S1b).');
} else {
  L.push('> **S1.1 DEV (arm64): PARTIAL.** Xem các mục chưa đạt bên dưới. **Production: NOT QUALIFIED.**');
}
L.push('');
L.push('| Tiêu chí | Kết quả |');
L.push('| --- | --- |');
L.push(`| Trường cam kết ổn định qua 3 container mới / OS | ${allStable ? 'Đạt' : 'CHƯA: ' + perOs.map(({ os, r }) => `${os}: ${r.committedUnstable.join(', ')}`).join('; ')} |`);
L.push(`| Giá trị đo khớp cấu hình identity (kỳ vọng/thực tế) | ${noMismatch ? 'Đạt (0 lệch)' : 'CHƯA: ' + perOs.reduce((a, { r }) => a + r.expectedMismatches.length, 0) + ' lệch'} |`);
L.push(`| Geolocation trên origin secure context: tọa độ khớp identity (sai số ≤ ${m.geolocationExpectation.toleranceDeg}°) | ${geoPass ? 'Đạt mọi lần chạy' : 'CHƯA (PENDING)'} |`);
L.push(`| Managed mode từ chối cấu hình sai | ${failClosedOk ? 'Đạt (3 ở startup, 1 ở lần tạo tab, không còn process browser)' : 'CHƯA'} |`);
L.push(`| Lỗi chạy | ${noErrors ? 'Không' : 'Có'} |`);
L.push('');
L.push('Câu chữ theo REVIEW_S1_1 §3:');
L.push('');
L.push('- **Audio:** kết quả phép đo audio được báo là ổn định trong từng identity; chưa tách tác động của seed khỏi các khác biệt cấu hình khác.');
L.push('- **GeoIP:** không quan sát log fallback trong các lần chạy này; chưa phải regression lỗi proxy/egress (thuộc Gate 0/S1.2).');
L.push('- **Font:** kết quả trên tập 49 font được probe; danh sách đầy đủ có mặt theo từng OS ở dưới và trong `report.json`; thuật toán phát hiện (so độ rộng chữ với 3 font nền) nằm trong `probe-server.mjs`.');
L.push('- **Managed mode:** ba kiểm tra từ chối ở startup; một kiểm tra từ chối ở lần tạo tab. Kết quả theo log đính kèm.');
L.push('- Ba target OS trên **cùng host arm64** không phải ba host class, và không thay bài test hai profile / hai worker của Gate 1/1B.');
L.push('');
L.push('## Manifest');
L.push('');
L.push('| Mục | Giá trị |');
L.push('| --- | --- |');
L.push(`| Thời điểm | ${m.generatedAt} |`);
L.push(`| Image | \`${m.image}\` \`${m.imageId}\` (${m.imageArch}) |`);
L.push(`| Docker server | ${m.dockerServer} |`);
L.push(`| Upstream base | \`${m.upstreamBase}\` |`);
L.push(`| Patch | \`${m.patchFile}\` sha256 \`${m.patchSha256}\` |`);
L.push(`| Camoufox lock | ${m.camoufoxLock.map((l) => `\`${l}\``).join('<br>')} |`);
L.push(`| Trong container | ${m.container.map((l) => `\`${l}\``).join('<br>')} |`);
L.push(`| Timezone máy host (macOS) | \`${m.hostTimezone.date}\`, Intl \`${m.hostTimezone.intl}\` |`);
L.push(`| Origins đo | network \`${m.origins.network}\`; loopback \`${m.origins.loopback}\` (probe chạy chung network namespace với container browser) |`);
L.push(`| Tọa độ kỳ vọng | ${esc(m.geolocationExpectation)} |`);
L.push(`| Biến môi trường không bí mật | ${esc(m.nonSecretEnv)} |`);
L.push(`| Lệnh | \`${m.command}\` |`);
L.push(`| Checksum \`report.json\` | \`${reportSum}\` |`);
L.push('');

for (const { os, r } of perOs) {
  L.push(`## ${os}`);
  L.push('');
  L.push(`- Identity fixture: \`${r.identityFile}\` (sha256 \`${r.identitySha256}\`)`);
  L.push(`- Timezone runtime của container lúc đo: ${r.runtimeTimezone.map((t) => '`' + (t || []).join(' · ') + '`').join(' / ')}`);
  L.push(`- Bộ nhớ container (một mẫu \`docker stats\` mỗi lần, không phải capacity): ${r.memory.join(' · ')}`);
  L.push(`- Log fallback GeoIP: ${r.geoipFallbackLogged ? '**CÓ**' : 'không quan sát thấy'}`);
  L.push(`- Trường cam kết đổi giữa các lần: ${r.committedUnstable.join(', ') || 'không có'}; trường không cam kết đổi: ${r.notCommittedUnstable.join(', ') || 'không có'}`);
  L.push(`- Lệch kỳ vọng/thực tế: ${r.expectedMismatches.length ? esc(r.expectedMismatches) : '0'}`);
  L.push('');
  L.push('**Geolocation theo origin**');
  L.push('');
  L.push('| Run | Origin | isSecureContext | Top-level | Quyền (query) | Kết quả API | Tọa độ thực tế | Δ (độ) | Đạt |');
  L.push('| --- | --- | --- | --- | --- | --- | --- | --- | --- |');
  for (const g of r.geolocation) {
    for (const name of ['network', 'loopback']) {
      const x = g[name] || {};
      const result = x.outcome === 'error' ? `error ${x.code}: ${x.message}` : x.outcome;
      const coords = x.actual ? `${x.actual.latitude}, ${x.actual.longitude} (±${x.actual.accuracy} m)` : '—';
      const delta = x.deltaDeg ? `${x.deltaDeg.latitude}, ${x.deltaDeg.longitude}` : '—';
      const passCell = name === 'network' ? 'n/a (non-secure, kỳ vọng bị chặn)' : (x.pass ? '✓' : '✗');
      L.push(`| ${g.run} | ${esc(x.origin)} | ${esc(x.isSecureContext)} | ${esc(x.topLevel)} | ${esc(x.permission)} | ${esc(result)} | ${coords} | ${delta} | ${passCell} |`);
    }
  }
  L.push('');
  L.push('**Bảng giá trị (origin network, 3 lần chạy)**');
  L.push('');
  L.push('| Trường | Ổn định | Cam kết | Giá trị |');
  L.push('| --- | --- | --- | --- |');
  for (const row of r.table) {
    const vals = row.stable ? esc(row.values[0]) : row.values.map(esc).join(' ⟂ ');
    L.push(`| ${row.field} | ${row.stable ? '✓' : '✗'} | ${row.committed ? 'có' : 'không'} | ${vals} |`);
  }
  L.push('');
}

L.push('## Managed mode (fail-closed)');
L.push('');
L.push('| Kịch bản | Giai đoạn | Kết quả | Thông điệp lỗi đúng trong log | Process browser sau khi từ chối | Log |');
L.push('| --- | --- | --- | --- | --- | --- |');
for (const c of report.failClosed) {
  const res = c.stage === 'startup' ? `exit ${c.exitCode}` : `server chạy, tạo tab → HTTP ${c.tabStatus}: ${c.tabError}`;
  const procs = c.stage === 'startup' ? 'container đã thoát' : (c.browserProcessesAfterRefusal.length ? esc(c.browserProcessesAfterRefusal) : 'không có');
  L.push(`| ${c.name} | ${c.stage} | ${esc(res)} | ${c.expectedMessageInLog ? 'có' : 'không'} | ${procs} | \`${c.log}\` |`);
}
L.push('');
L.push('## Giới hạn');
L.push('');
L.push('- DEV **arm64** (Docker Desktop trên macOS); production phải chạy lại trên x86_64 (S1b).');
L.push('- Không proxy (S1.2 riêng). Origin `loopback` là secure context theo chuẩn Secure Contexts (`http://127.0.0.1`); HTTPS có chứng chỉ thật sẽ đo ở S1.2 qua probe Worker.');
L.push('- Mỗi lần chạy là container mới; phiên không restore giữa các lần (S1.3 riêng).');
L.push('- Bộ nhớ là một mẫu `docker stats`, không dùng tính slot production (S1.5).');
L.push('- Cách dò font bằng độ rộng chữ có thể **bỏ sót** font trùng với font nền mặc định (vd. Windows không thấy "Arial" dù thấy "Arial Black", có thể vì Arial chính là sans-serif mặc định). Danh sách là kết quả của phép đo này, không phải danh sách font đầy đủ của identity.');
L.push('- Origin network (`isSecureContext=false`) bị Firefox chặn geolocation với lỗi 1 — đúng quy định W3C cho non-secure context; không tính là lỗi identity.');
fs.writeFileSync(path.join(OUT, 'REPORT.md'), L.join('\n') + '\n');
console.log('wrote REPORT.md devPass=' + devPass);
