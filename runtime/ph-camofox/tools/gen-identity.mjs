import { readFileSync } from 'node:fs';
import { parseArgs } from 'node:util';
import { launchOptions } from '/app/node_modules/camoufox-js/dist/index.js';

const TARGET_OS = ['windows', 'macos', 'linux'];
const IDENTITY_PREFS = ['webgl.enable-webgl2', 'webgl.force-enabled'];
const PER_LAUNCH_KEY = /^(addons$|webrtc:)/;

const { values } = parseArgs({
  options: {
    os: { type: 'string' },
    locale: { type: 'string', default: 'en-US' },
    timezone: { type: 'string' },
    lat: { type: 'string' },
    lon: { type: 'string' },
    accuracy: { type: 'string', default: '50' },
  },
});

if (!TARGET_OS.includes(values.os)) {
  console.error(`--os must be one of ${TARGET_OS.join(', ')}`);
  process.exit(2);
}
if (!values.timezone) {
  console.error('--timezone is required (IANA name)');
  process.exit(2);
}
new Intl.DateTimeFormat('en-US', { timeZone: values.timezone });

function readCamouConfig(env) {
  const keys = Object.keys(env)
    .filter((key) => /^CAMOU_CONFIG_\d+$/.test(key))
    .sort((a, b) => Number(a.split('_')[2]) - Number(b.split('_')[2]));
  return JSON.parse(keys.map((key) => env[key]).join(''));
}

const generated = await launchOptions({
  os: values.os,
  headless: true,
  geoip: false,
  locale: values.locale,
  exclude_addons: ['UBO'],
  env: {},
  i_know_what_im_doing: true,
});

const camouConfig = Object.fromEntries(
  Object.entries(readCamouConfig(generated.env)).filter(([key]) => !PER_LAUNCH_KEY.test(key)),
);
camouConfig.timezone = values.timezone;
if (values.lat !== undefined && values.lon !== undefined) {
  camouConfig['geolocation:latitude'] = Number(values.lat);
  camouConfig['geolocation:longitude'] = Number(values.lon);
  camouConfig['geolocation:accuracy'] = Number(values.accuracy);
}

const prefs = generated.firefoxUserPrefs || {};
const launchPrefs = Object.fromEntries(IDENTITY_PREFS.filter((key) => key in prefs).map((key) => [key, prefs[key]]));
const installDir = process.env.CAMOUFOX_INSTALL_DIR || '/opt/camoufox';
const engine = JSON.parse(readFileSync(`${installDir}/version.json`, 'utf8'));
const camoufoxJs = JSON.parse(readFileSync('/app/node_modules/camoufox-js/package.json', 'utf8')).version;

const identity = {
  schema_version: 1,
  target_os: values.os,
  camou_config: camouConfig,
  webgl_pair: [camouConfig['webGl:vendor'], camouConfig['webGl:renderer']],
  launch_prefs: launchPrefs,
  locale: values.locale,
  generated_with: {
    camoufox: `${engine.version}-${engine.release}`,
    camoufox_js: camoufoxJs,
    arch: process.arch,
    image: process.env.PH_IMAGE_REF || null,
  },
};

process.stdout.write(`${JSON.stringify(identity, null, 2)}\n`);
