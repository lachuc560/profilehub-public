import { execFileSync, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '../..');
const OUT = path.join(HERE, 'out');
const IMAGE = process.env.PH_IMAGE || 'ph-camofox:dev';
const NET = 'phs11';
const PROBE = 'phs11-probe';
const LPROBE = 'phs11-lprobe';
const CF = 'phs11-cf';
const API = 'http://127.0.0.1:19390';
const PROBE_HOST = 'http://127.0.0.1:18089';
const OS_LIST = (process.env.PH_OS || 'linux,windows,macos').split(',');
const RUNS = Number(process.env.PH_RUNS || 3);
const GEO = { latitude: 40.7128, longitude: -74.006, accuracy: 50 };
const GEO_TOLERANCE_DEG = 1e-4;
const ACCESS_KEY = crypto.randomBytes(24).toString('hex');
const API_KEY = crypto.randomBytes(24).toString('hex');
const ORIGINS = {
  network: `http://${PROBE}:18080/probe`,
  loopback: 'http://127.0.0.1:18080/probe',
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

for (const dir of ['identities', 'logs', 'runs', 'evidence']) fs.mkdirSync(path.join(OUT, dir), { recursive: true });

function docker(args) {
  return execFileSync('docker', args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
}
function dockerQuiet(args) {
  return spawnSync('docker', args, { encoding: 'utf8' });
}
function redact(text) {
  return String(text).split(ACCESS_KEY).join('<access-key>').split(API_KEY).join('<api-key>');
}

const RUNTIME_ARGS = [
  '--read-only',
  '--tmpfs', '/run/ph:rw,uid=10001,gid=10001,mode=0700,size=1g',
  '--tmpfs', '/tmp:rw,mode=1777,size=256m',
  '--shm-size', '1g',
];

async function api(method, p, body) {
  const res = await fetch(API + p, {
    method,
    headers: { 'content-type': 'application/json', authorization: `Bearer ${ACCESS_KEY}` },
    body: body ? JSON.stringify(body) : undefined,
  });
  let json = null;
  try { json = await res.json(); } catch {}
  return { status: res.status, body: json };
}

async function waitHealth(timeoutMs = 90000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try { if ((await fetch(API + '/health')).ok) return true; } catch {}
    await sleep(500);
  }
  return false;
}

function generateIdentity(os) {
  const json = docker(['run', '--rm', ...RUNTIME_ARGS, '-e', `PH_IMAGE_REF=${IMAGE}`, IMAGE,
    'node', '/opt/ph/tools/gen-identity.mjs', `--os=${os}`, '--locale=en-US',
    '--timezone=America/New_York', `--lat=${GEO.latitude}`, `--lon=${GEO.longitude}`, `--accuracy=${GEO.accuracy}`]);
  const file = path.join(OUT, 'identities', `${os}.json`);
  fs.writeFileSync(file, json + '\n');
  return file;
}

function startRuntime(identityFile) {
  dockerQuiet(['rm', '-f', LPROBE, CF]);
  return docker(['run', '-d', '--name', CF, '--network', NET, '-p', '127.0.0.1:19390:9377', ...RUNTIME_ARGS,
    ...(identityFile ? ['-v', `${identityFile}:/etc/ph/identity.json:ro`] : []),
    '-e', 'CAMOFOX_MANAGED=1',
    ...(identityFile ? ['-e', 'CAMOFOX_IDENTITY_FILE=/etc/ph/identity.json'] : []),
    '-e', `CAMOFOX_ACCESS_KEY=${ACCESS_KEY}`, '-e', `CAMOFOX_API_KEY=${API_KEY}`, '-e', 'CAMOFOX_BIND_HOST=0.0.0.0',
    IMAGE]);
}

function startLoopbackProbe() {
  dockerQuiet(['rm', '-f', LPROBE]);
  docker(['run', '-d', '--name', LPROBE, '--network', `container:${CF}`,
    '-v', `${path.join(HERE, 'probe-server.mjs')}:/probe/probe-server.mjs:ro`, 'node:22-trixie-slim', 'node', '/probe/probe-server.mjs']);
}

function stopRuntime(label) {
  dockerQuiet(['rm', '-f', LPROBE]);
  dockerQuiet(['stop', '-t', '30', CF]);
  const logs = dockerQuiet(['logs', CF]);
  const text = redact((logs.stdout || '') + (logs.stderr || ''));
  fs.writeFileSync(path.join(OUT, 'logs', `${label}.log`), text);
  dockerQuiet(['rm', '-f', CF]);
  return text;
}

function runtimeTimezone() {
  const r = dockerQuiet(['exec', CF, 'sh', '-c',
    'date "+%Y-%m-%dT%H:%M:%S %Z %z"; echo "TZ=${TZ:-unset}"; readlink /etc/localtime || echo "no /etc/localtime link"; node -e "console.log(Intl.DateTimeFormat().resolvedOptions().timeZone)"']);
  return (r.stdout || r.stderr || '').trim().split('\n');
}

function browserProcesses() {
  const r = dockerQuiet(['exec', CF, 'ps', '-eo', 'pid,comm,args']);
  const lines = (r.stdout || '').trim().split('\n').slice(1);
  return lines.filter((l) => /camoufox|firefox|Xvfb/i.test(l)).map((l) => l.trim().slice(0, 160));
}

async function probeOnce(url) {
  const tab = await api('POST', '/tabs', { userId: 'profile-1', sessionKey: 's11', url });
  if (!tab.body?.tabId) return { error: `tab create failed: ${tab.status} ${JSON.stringify(tab.body)}` };
  const tabId = tab.body.tabId;
  let done = false;
  for (let i = 0; i < 80; i++) {
    const t = await api('POST', `/tabs/${tabId}/evaluate`, { userId: 'profile-1', expression: 'document.title' });
    if (t.body?.result === 'ph-probe-done') { done = true; break; }
    await sleep(500);
  }
  const r = await api('POST', `/tabs/${tabId}/evaluate`, { userId: 'profile-1', expression: "document.getElementById('result').textContent" });
  await api('DELETE', `/tabs/${tabId}?userId=profile-1`);
  try { return { done, probe: JSON.parse(r.body.result) }; } catch { return { error: `probe parse failed: ${JSON.stringify(r.body)}` }; }
}

function navlogNetwork() {
  return fetch(PROBE_HOST + '/navlog').then((r) => r.json()).catch(() => []);
}
function navlogLoopback() {
  const r = dockerQuiet(['exec', LPROBE, 'node', '-e',
    "fetch('http://127.0.0.1:18080/navlog').then(r=>r.text()).then(t=>process.stdout.write(t))"]);
  try { return JSON.parse(r.stdout); } catch { return []; }
}

function flatten(probe) {
  const flat = {};
  for (const [k, v] of Object.entries(probe || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      for (const [k2, v2] of Object.entries(v)) flat[`${k}.${k2}`] = Array.isArray(v2) ? v2.join(',') : v2;
    } else flat[k] = v;
  }
  return flat;
}

function expectations(identity) {
  const c = identity.camou_config;
  const list = [
    ['ua', c['navigator.userAgent']],
    ['httpHeaders.ua', c['headers.User-Agent'] || c['navigator.userAgent']],
    ['platform', c['navigator.platform']],
    ['oscpu', c['navigator.oscpu']],
    ['hardwareConcurrency', c['navigator.hardwareConcurrency']],
    ['timezone', c.timezone],
    ['historyLength', c['window.history.length']],
    ['outer', c['window.outerWidth'] && c['window.outerHeight'] ? `${c['window.outerWidth']}x${c['window.outerHeight']}` : undefined],
    ['screenWH', c['screen.width'] && c['screen.height'] ? `${c['screen.width']}x${c['screen.height']}` : undefined],
    ['webgl1.vendor', identity.webgl_pair[0]],
    ['webgl1.renderer', identity.webgl_pair[1]],
  ];
  return list.filter(([, v]) => v !== undefined);
}

function checkRun(identity, flat) {
  const actual = { ...flat, screenWH: typeof flat.screen === 'string' ? flat.screen.split('x').slice(0, 2).join('x') : undefined };
  return expectations(identity).map(([field, expected]) => ({ field, expected, actual: actual[field], match: String(actual[field]) === String(expected) }));
}

function geoAcceptance(probe) {
  const g = probe?.geolocation;
  const ctx = probe?.context || {};
  const base = { origin: ctx.origin, isSecureContext: ctx.isSecureContext, topLevel: ctx.topLevel, permission: probe?.geolocationPermission, outcome: g?.outcome, code: g?.code, message: g?.message };
  if (g?.outcome !== 'position') return { ...base, pass: false };
  const dLat = Math.abs(g.latitude - GEO.latitude);
  const dLon = Math.abs(g.longitude - GEO.longitude);
  return {
    ...base,
    expected: GEO,
    actual: { latitude: g.latitude, longitude: g.longitude, accuracy: g.accuracy },
    deltaDeg: { latitude: dLat, longitude: dLon },
    pass: dLat <= GEO_TOLERANCE_DEG && dLon <= GEO_TOLERANCE_DEG,
  };
}

const NOT_COMMITTED = new Set(['canvasHash']);

async function identityRuns() {
  const results = {};
  for (const os of OS_LIST) {
    const identityFile = generateIdentity(os);
    const identity = JSON.parse(fs.readFileSync(identityFile, 'utf8'));
    const runs = [];
    for (let run = 1; run <= RUNS; run++) {
      const label = `${os}-run${run}`;
      startRuntime(identityFile);
      const healthy = await waitHealth();
      const record = { os, run, healthy, origins: {} };
      if (healthy) {
        startLoopbackProbe();
        await sleep(1000);
        record.runtimeTimezone = runtimeTimezone();
        for (const [name, url] of Object.entries(ORIGINS)) {
          const res = await probeOnce(url);
          const nav = name === 'network' ? await navlogNetwork() : navlogLoopback();
          const flat = flatten(res.probe);
          record.origins[name] = {
            url,
            error: res.error || null,
            probe: res.probe || null,
            navigationUA: nav.at(-1)?.ua,
            navigationAcceptLanguage: nav.at(-1)?.acceptLanguage,
            expectedVsActual: res.probe ? checkRun(identity, flat) : [],
            geolocation: geoAcceptance(res.probe),
          };
        }
        record.memory = dockerQuiet(['stats', '--no-stream', '--format', '{{.MemUsage}}', CF]).stdout?.trim();
      }
      const logs = stopRuntime(label);
      record.launchLog = logs.split('\n').find((l) => l.includes('"launching camoufox"')) || null;
      record.geoipFallbackLogged = logs.includes('geoip setup failed');
      fs.writeFileSync(path.join(OUT, 'runs', `${label}.json`), JSON.stringify(record, null, 2));
      runs.push(record);
      process.stderr.write(`[s1.1] ${label}: ${healthy ? 'ok' : 'health timeout'}\n`);
    }

    const flats = runs.map((r) => {
      const o = r.origins.network;
      return o?.probe ? { ...flatten(o.probe), navigationUA: o.navigationUA, navigationAcceptLanguage: o.navigationAcceptLanguage } : {};
    });
    const fields = [...new Set(flats.flatMap((f) => Object.keys(f)))].filter((f) => !f.startsWith('context.')).sort();
    const table = fields.map((field) => {
      const values = flats.map((f) => f[field]);
      const stable = values.every((v) => JSON.stringify(v) === JSON.stringify(values[0]));
      return { field, stable, committed: !NOT_COMMITTED.has(field) && !field.startsWith('geolocation'), values };
    });
    results[os] = {
      identityFile: path.relative(OUT, identityFile),
      identitySha256: crypto.createHash('sha256').update(fs.readFileSync(identityFile)).digest('hex'),
      table,
      committedUnstable: table.filter((t) => t.committed && !t.stable).map((t) => t.field),
      notCommittedUnstable: table.filter((t) => !t.committed && !t.stable).map((t) => t.field),
      expectedMismatches: runs.flatMap((r) => Object.entries(r.origins).flatMap(([name, o]) => o.expectedVsActual.filter((c) => !c.match).map((c) => ({ run: r.run, origin: name, ...c })))),
      geolocation: runs.map((r) => ({ run: r.run, network: r.origins.network?.geolocation, loopback: r.origins.loopback?.geolocation })),
      runtimeTimezone: runs.map((r) => r.runtimeTimezone),
      memory: runs.map((r) => r.memory),
      geoipFallbackLogged: runs.some((r) => r.geoipFallbackLogged),
      errors: runs.flatMap((r) => (r.healthy ? Object.values(r.origins).map((o) => o.error).filter(Boolean) : ['health timeout'])),
    };
  }
  return results;
}

async function waitExit(name, timeoutMs = 60000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const s = dockerQuiet(['inspect', '-f', '{{.State.Status}} {{.State.ExitCode}}', name]).stdout?.trim();
    if (s && s.startsWith('exited')) return Number(s.split(' ')[1]);
    await sleep(500);
  }
  return null;
}

async function failClosed() {
  const cases = [];
  const dir = path.join(OUT, 'identities');
  const base = JSON.parse(fs.readFileSync(path.join(dir, `${OS_LIST[0]}.json`), 'utf8'));
  const startup = [
    { name: 'managed_without_identity_file', content: null, expect: 'requires CAMOFOX_IDENTITY_FILE' },
    { name: 'malformed_identity_json', content: '{ not json', expect: 'cannot read identity file' },
    { name: 'per_launch_key_in_identity', content: JSON.stringify({ ...base, camou_config: { ...base.camou_config, 'webrtc:ipv4': '1.2.3.4' } }), expect: 'per-launch keys' },
  ];
  for (const s of startup) {
    const file = s.content === null ? null : path.join(dir, `failclosed-${s.name}.json`);
    if (file) fs.writeFileSync(file, s.content);
    startRuntime(file);
    const code = await waitExit(CF);
    const logs = stopRuntime(`failclosed-${s.name}`);
    cases.push({ name: s.name, stage: 'startup', exitCode: code, exitedNonZero: code !== null && code !== 0, expectedMessageInLog: logs.includes(s.expect), log: `logs/failclosed-${s.name}.log` });
  }

  const prefKey = Object.keys(base.launch_prefs)[0];
  const mismatch = { ...base, launch_prefs: { ...base.launch_prefs, [prefKey]: !base.launch_prefs[prefKey] } };
  const file = path.join(dir, 'failclosed-launch_prefs_mismatch.json');
  fs.writeFileSync(file, JSON.stringify(mismatch));
  startRuntime(file);
  const healthy = await waitHealth();
  const tab = healthy ? await api('POST', '/tabs', { userId: 'profile-1', sessionKey: 's', url: ORIGINS.network }) : { status: null, body: null };
  await sleep(2000);
  const processesAfterRefusal = healthy ? browserProcesses() : [];
  const logs = stopRuntime('failclosed-launch_prefs_mismatch');
  cases.push({
    name: 'launch_prefs_mismatch',
    stage: 'launch (first tab)',
    serverStarted: healthy,
    tabStatus: tab.status,
    tabError: tab.body?.error || null,
    tabRefused: tab.status !== 200,
    expectedMessageInLog: logs.includes('launch prefs differ from pinned identity'),
    browserProcessesAfterRefusal: processesAfterRefusal,
    log: 'logs/failclosed-launch_prefs_mismatch.log',
  });
  return cases;
}

function manifest() {
  const vendor = path.join(ROOT, 'vendor/camofox-browser');
  const git = (args) => execFileSync('git', ['-C', vendor, ...args], { encoding: 'utf8' });
  const patchFile = path.join(OUT, 'evidence', 'patch-vs-upstream.diff');
  fs.writeFileSync(patchFile, git(['diff', 'HEAD']));
  const inContainer = docker(['run', '--rm', ...RUNTIME_ARGS, IMAGE, 'sh', '-c',
    'uname -a; node --version; cat /opt/camoufox/version.json; node -p "require(\'/app/node_modules/camoufox-js/package.json\').version"; node -p "require(\'/app/node_modules/playwright-core/package.json\').version"; dpkg -l | awk \'/libgl1-mesa-dri|xvfb /{print $2, $3}\'']);
  const hostTz = execFileSync('sh', ['-c', 'date "+%Y-%m-%dT%H:%M:%S %Z %z"'], { encoding: 'utf8' }).trim();
  return {
    generatedAt: new Date().toISOString(),
    label: 'TEST-SITE / DEV arm64 (S1a) — not production x86_64 qualification',
    image: IMAGE,
    imageId: docker(['image', 'inspect', IMAGE, '--format', '{{.Id}}']),
    imageArch: docker(['image', 'inspect', IMAGE, '--format', '{{.Architecture}}']),
    dockerServer: docker(['version', '--format', '{{.Server.Version}}']),
    upstreamBase: git(['rev-parse', 'HEAD']).trim(),
    patchFile: 'evidence/patch-vs-upstream.diff',
    patchSha256: crypto.createHash('sha256').update(fs.readFileSync(patchFile)).digest('hex'),
    camoufoxLock: fs.readFileSync(path.join(ROOT, 'runtime/ph-camofox/camoufox.lock'), 'utf8').split('\n').filter((l) => l && !l.startsWith('#')),
    container: inContainer.split('\n'),
    hostTimezone: { date: hostTz, intl: Intl.DateTimeFormat().resolvedOptions().timeZone },
    geolocationExpectation: { ...GEO, toleranceDeg: GEO_TOLERANCE_DEG },
    origins: ORIGINS,
    command: `node spikes/s1_1_identity/run.mjs (PH_OS=${OS_LIST.join(',')}, PH_RUNS=${RUNS}, PH_IMAGE=${IMAGE})`,
    nonSecretEnv: { CAMOFOX_MANAGED: '1', CAMOFOX_IDENTITY_FILE: '/etc/ph/identity.json', CAMOFOX_BIND_HOST: '0.0.0.0', keys: 'CAMOFOX_ACCESS_KEY/CAMOFOX_API_KEY random per run, redacted from logs' },
  };
}

dockerQuiet(['rm', '-f', LPROBE, CF, PROBE]);
dockerQuiet(['network', 'create', NET]);
docker(['run', '-d', '--name', PROBE, '--network', NET, '-p', '127.0.0.1:18089:18080',
  '-v', `${path.join(HERE, 'probe-server.mjs')}:/probe/probe-server.mjs:ro`, 'node:22-trixie-slim', 'node', '/probe/probe-server.mjs']);
await sleep(1500);

const report = { manifest: manifest() };
report.identity = await identityRuns();
report.failClosed = await failClosed();
dockerQuiet(['rm', '-f', PROBE]);
dockerQuiet(['network', 'rm', NET]);

const reportFile = path.join(OUT, 'report.json');
fs.writeFileSync(reportFile, JSON.stringify(report, null, 2));
fs.writeFileSync(path.join(OUT, 'report.json.sha256'), `${crypto.createHash('sha256').update(fs.readFileSync(reportFile)).digest('hex')}  report.json\n`);
for (const [os, r] of Object.entries(report.identity)) {
  const geo = r.geolocation.map((g) => `${g.run}:net=${g.network?.outcome}/${g.network?.isSecureContext} loop=${g.loopback?.outcome}/${g.loopback?.isSecureContext}/${g.loopback?.pass}`).join(' ');
  console.log(`${os}: committed-unstable=[${r.committedUnstable.join(', ')}] expected-mismatch=${r.expectedMismatches.length} errors=${r.errors.length} geo ${geo}`);
}
console.log(JSON.stringify(report.failClosed.map((c) => ({ name: c.name, ok: c.exitedNonZero ?? c.tabRefused, msg: c.expectedMessageInLog, procs: c.browserProcessesAfterRefusal?.length }))));
