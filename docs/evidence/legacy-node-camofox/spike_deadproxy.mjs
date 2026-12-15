import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { startEcho } from './echo.mjs';
import { PROBE_EXPR } from './probe.js';
const REPO = process.argv[2];
const DATA = path.resolve(process.argv[3]);
for (const d of ['profiles', 'cookies', 'uploads', 'traces', 'tmp']) fs.mkdirSync(path.join(DATA, d), { recursive: true });
const PORT = 19378, ECHO = 18082, KEY = crypto.randomBytes(16).toString('hex');
const base = `http://127.0.0.1:${PORT}`, H = { 'content-type': 'application/json', authorization: `Bearer ${KEY}` };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const api = async (m, p, b) => { const r = await fetch(base + p, { method: m, headers: H, body: b ? JSON.stringify(b) : undefined }); let j = null; try { j = await r.json(); } catch {} return { status: r.status, body: j }; };
const { srv } = await startEcho(ECHO);
const env = { PATH: process.env.PATH, HOME: process.env.HOME, NODE_ENV: 'development', TMPDIR: path.join(DATA, 'tmp') + '/',
  CAMOFOX_PORT: String(PORT), CAMOFOX_BIND_HOST: '127.0.0.1', CAMOFOX_ACCESS_KEY: KEY, CAMOFOX_CRASH_REPORT_ENABLED: 'false',
  CAMOFOX_PROFILE_DIR: path.join(DATA, 'profiles'), CAMOFOX_COOKIES_DIR: path.join(DATA, 'cookies'), CAMOFOX_UPLOADS_DIR: path.join(DATA, 'uploads'), CAMOFOX_TRACES_DIR: path.join(DATA, 'traces'),
  BROWSER_IDLE_TIMEOUT_MS: '0', PROXY_HOST: '127.0.0.1', PROXY_PORT: '9', PROXY_USERNAME: 'u', PROXY_PASSWORD: 'p' };
const logPath = path.join(DATA, 'server.log');
const proc = spawn(process.execPath, [path.join(REPO, 'server.js')], { env, stdio: ['ignore', fs.openSync(logPath, 'w'), fs.openSync(logPath, 'a')], cwd: DATA });
for (let i = 0; i < 120; i++) { try { if ((await fetch(base + '/health')).ok) break; } catch {} await sleep(500); }
const ext = await api('POST', '/tabs', { userId: 'P', sessionKey: 's', url: 'https://example.com/' });
const local = await api('POST', '/tabs', { userId: 'P', sessionKey: 's2', url: `http://127.0.0.1:${ECHO}/probe` });
let probe = null;
if (local.body?.tabId) probe = (await api('POST', `/tabs/${local.body.tabId}/evaluate`, { userId: 'P', expression: PROBE_EXPR })).body;
proc.kill('SIGTERM'); await new Promise(r => { const t = setTimeout(() => { proc.kill('SIGKILL'); r(); }, 30000); proc.on('exit', () => { clearTimeout(t); r(); }); });
srv.close();
const logLines = fs.readFileSync(logPath, 'utf8').split('\n').filter(l => /geoip|proxy|launch|example\.com|navigat/i.test(l)).map(l => l.replace(/"password":"[^"]*"/g, '"password":"<redacted>"')).slice(0, 25);
console.log(JSON.stringify({ externalTab: { status: ext.status, body: ext.body }, localTab: { status: local.status }, localProbeTz: probe?.result?.tz, localProbeUA: probe?.result?.ua, logLines }, null, 2));
