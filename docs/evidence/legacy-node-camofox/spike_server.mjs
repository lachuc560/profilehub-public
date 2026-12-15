import { spawn, execSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { startEcho } from './echo.mjs';
import { PROBE_EXPR } from './probe.js';

const REPO = process.argv[2];
const DATA = path.resolve(process.argv[3]);
const PORT = 19377, ECHO = 18080;
const KEY = crypto.randomBytes(16).toString('hex');
for (const d of ['profiles', 'cookies', 'uploads', 'traces', 'tmp']) fs.mkdirSync(path.join(DATA, d), { recursive: true });
const base = `http://127.0.0.1:${PORT}`;
const H = { 'content-type': 'application/json', authorization: `Bearer ${KEY}` };
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function api(method, p, body, headers = H) {
  const r = await fetch(base + p, { method, headers, body: body ? JSON.stringify(body) : undefined });
  let j; try { j = await r.json(); } catch { j = null; }
  return { status: r.status, body: j };
}

function startServer(run) {
  const env = {
    PATH: process.env.PATH, HOME: process.env.HOME, NODE_ENV: 'development',
    TMPDIR: path.join(DATA, 'tmp') + '/',
    CAMOFOX_PORT: String(PORT), CAMOFOX_BIND_HOST: '127.0.0.1',
    CAMOFOX_ACCESS_KEY: KEY, CAMOFOX_CRASH_REPORT_ENABLED: 'false',
    CAMOFOX_PROFILE_DIR: path.join(DATA, 'profiles'), CAMOFOX_COOKIES_DIR: path.join(DATA, 'cookies'),
    CAMOFOX_UPLOADS_DIR: path.join(DATA, 'uploads'), CAMOFOX_TRACES_DIR: path.join(DATA, 'traces'),
    BROWSER_IDLE_TIMEOUT_MS: '0',
  };
  const log = fs.openSync(path.join(DATA, `server-run${run}.log`), 'w');
  return spawn(process.execPath, [path.join(REPO, 'server.js')], { env, stdio: ['ignore', log, log], cwd: DATA });
}

async function waitHealth() {
  for (let i = 0; i < 120; i++) {
    try { const r = await fetch(base + '/health'); if (r.ok) return await r.json(); } catch {}
    await sleep(500);
  }
  throw new Error('server not healthy');
}

function treeRssMb(rootPid) {
  const out = execSync('ps -axo pid=,ppid=,rss=,comm=').toString().trim().split('\n').map(l => l.trim().split(/\s+/));
  const rows = out.map(([pid, ppid, rss, ...c]) => ({ pid: +pid, ppid: +ppid, rss: +rss, comm: c.join(' ') }));
  const set = new Set([rootPid]); let changed = true;
  while (changed) { changed = false; for (const r of rows) if (!set.has(r.pid) && set.has(r.ppid)) { set.add(r.pid); changed = true; } }
  const mine = rows.filter(r => set.has(r.pid));
  const node = mine.filter(r => r.pid === rootPid).reduce((a, r) => a + r.rss, 0) / 1024;
  const browser = mine.filter(r => r.pid !== rootPid).reduce((a, r) => a + r.rss, 0) / 1024;
  return { nodeMb: Math.round(node), browserTreeMb: Math.round(browser), procs: mine.length };
}

async function openProbe(userId) {
  const t = await api('POST', '/tabs', { userId, sessionKey: 'spike', url: `http://127.0.0.1:${ECHO}/probe` });
  if (!t.body?.tabId) throw new Error('tab failed ' + JSON.stringify(t));
  const e = await api('POST', `/tabs/${t.body.tabId}/evaluate`, { userId, expression: PROBE_EXPR });
  return { tabId: t.body.tabId, probe: e.body?.result, raw: e.body?.result ? undefined : e };
}

const { srv, state } = await startEcho(ECHO);
const results = [];
for (let run = 1; run <= 3; run++) {
  const proc = startServer(run);
  const health = await waitHealth();
  const noAuth = await fetch(base + '/tabs?userId=A').then(r => r.status);
  const a = await openProbe('A');
  const navUA = state.navUA.at(-1), navAL = state.navAcceptLang.at(-1);
  let b = null;
  if (run === 1) {
    await api('POST', `/tabs/${a.tabId}/evaluate`, { userId: 'A', expression: `(() => { document.cookie = 'probe=A; max-age=86400; path=/'; localStorage.setItem('probe', 'A'); return document.cookie; })()` });
    b = await openProbe('B');
  }
  await sleep(1500);
  const rss = treeRssMb(proc.pid);
  results.push({ run, health: { ok: health.ok, browserConnected: health.browserConnected, browserRunning: health.browserRunning }, noAuthStatus: noAuth, navUA, navAcceptLang: navAL, A: a.probe || a.raw, B: b?.probe, rss });
  proc.kill('SIGTERM');
  await new Promise(r => { const t = setTimeout(() => { proc.kill('SIGKILL'); r(); }, 30000); proc.on('exit', () => { clearTimeout(t); r(); }); });
  await sleep(1000);
}
srv.close();
const profiles = fs.readdirSync(path.join(DATA, 'profiles'));
const perms = profiles.map(d => { const f = path.join(DATA, 'profiles', d, 'storage-state.json'); return fs.existsSync(f) ? { dir: d, mode: (fs.statSync(f).mode & 0o777).toString(8) } : { dir: d, mode: null }; });
fs.writeFileSync(path.join(DATA, 'results.json'), JSON.stringify({ results, persistedProfiles: perms }, null, 2));
console.log(JSON.stringify({ results, persistedProfiles: perms }, null, 2));
