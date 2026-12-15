import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { startEcho } from './echo.mjs';
import { PROBE_EXPR } from './probe.js';

const REPO = process.argv[2];
const DATA = path.resolve(process.argv[3]);
fs.mkdirSync(DATA, { recursive: true });
const { launchOptions } = await import(pathToFileURL(path.join(REPO, 'node_modules/camoufox-js/dist/index.js')).href);
const { firefox } = await import(pathToFileURL(path.join(REPO, 'node_modules/playwright-core/index.mjs')).href);
const ECHO = 18081;

function readCamouConfig(env) {
  const keys = Object.keys(env).filter(k => /^CAMOU_CONFIG_\d+$/.test(k)).sort((a, b) => +a.split('_')[2] - +b.split('_')[2]);
  return JSON.parse(keys.map(k => env[k]).join(''));
}

const idFile = path.join(DATA, 'identity.json');
if (!fs.existsSync(idFile)) {
  const first = await launchOptions({ os: 'macos', headless: true, humanize: true, geoip: false, locale: 'en-US', env: {} });
  const config = readCamouConfig(first.env);
  config.timezone = 'America/New_York';
  const vendor = config['webGl:vendor'], renderer = config['webGl:renderer'];
  fs.writeFileSync(idFile, JSON.stringify({ version: 1, createdAt: new Date().toISOString(), config, webgl: [vendor, renderer] }, null, 2), { mode: 0o600 });
}
const identity = JSON.parse(fs.readFileSync(idFile, 'utf8'));
const { srv } = await startEcho(ECHO);
const runs = [];
for (let run = 1; run <= 3; run++) {
  const opts = await launchOptions({
    config: structuredClone(identity.config), os: 'macos', headless: true, geoip: false,
    webgl_config: identity.webgl, i_know_what_im_doing: true, env: {},
  });
  const browser = await firefox.launch({ ...opts, env: { ...opts.env, PATH: process.env.PATH, HOME: process.env.HOME, TMPDIR: path.join(DATA) + '/' } });
  const ctxA = await browser.newContext({ viewport: null });
  const pA = await ctxA.newPage();
  await pA.goto(`http://127.0.0.1:${ECHO}/probe`);
  const a1 = await pA.evaluate(PROBE_EXPR);
  const a2 = await pA.evaluate(PROBE_EXPR);
  const ctxB = await browser.newContext({ viewport: null });
  const pB = await ctxB.newPage();
  await pB.goto(`http://127.0.0.1:${ECHO}/probe`);
  const b1 = await pB.evaluate(PROBE_EXPR);
  runs.push({ run, A: a1, canvasSameTabRepeat: a2.canvasHash, canvasOtherContextSameProcess: b1.canvasHash });
  await browser.close();
}
srv.close();
const keys = ['ua', 'httpUAfetch', 'acceptLang', 'platform', 'oscpu', 'hc', 'lang', 'langs', 'tz', 'screen', 'dpr', 'inner', 'outer', 'touch', 'histLen', 'webglVendor', 'webglRenderer', 'canvasHash'];
const table = keys.map(k => ({ field: k, values: runs.map(r => r.A[k]), stable: new Set(runs.map(r => JSON.stringify(r.A[k]))).size === 1 }));
const out = { identityKeys: Object.keys(identity.config).length, seeds: { canvas: identity.config['canvas:seed'], audio: identity.config['audio:seed'], fonts: identity.config['fonts:spacing_seed'] }, table, canvasDetail: runs.map(r => ({ run: r.run, first: r.A.canvasHash, repeatSameTab: r.canvasSameTabRepeat, otherContext: r.canvasOtherContextSameProcess })) };
fs.writeFileSync(path.join(DATA, 'pinned-results.json'), JSON.stringify(out, null, 2));
console.log(JSON.stringify(out, null, 2));
