import http from 'node:http';

const PORT = Number(process.env.PROBE_PORT || 18080);
const navLog = [];

const PAGE = String.raw`<!doctype html>
<html><head><meta charset="utf-8"><title>ph-probe</title></head>
<body><pre id="result">pending</pre>
<script>
(async () => {
  const fnv = (str) => { let h = 0x811c9dc5; for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; } return h.toString(16).padStart(8, '0'); };
  const out = {};
  const safe = async (key, fn) => { try { out[key] = await fn(); } catch (e) { out[key] = 'error:' + (e && e.message || e); } };

  await safe('ua', () => navigator.userAgent);
  await safe('appVersion', () => navigator.appVersion);
  await safe('platform', () => navigator.platform);
  await safe('oscpu', () => navigator.oscpu);
  await safe('hardwareConcurrency', () => navigator.hardwareConcurrency);
  await safe('language', () => navigator.language);
  await safe('languages', () => navigator.languages.join(','));
  await safe('webdriver', () => navigator.webdriver);
  await safe('doNotTrack', () => navigator.doNotTrack);
  await safe('maxTouchPoints', () => navigator.maxTouchPoints);
  await safe('pdfViewerEnabled', () => navigator.pdfViewerEnabled);
  await safe('timezone', () => Intl.DateTimeFormat().resolvedOptions().timeZone);
  await safe('intlLocale', () => Intl.DateTimeFormat().resolvedOptions().locale);
  await safe('tzOffsetJan', () => new Date(2026, 0, 15).getTimezoneOffset());
  await safe('tzOffsetJul', () => new Date(2026, 6, 15).getTimezoneOffset());
  await safe('screen', () => [screen.width, screen.height, screen.availWidth, screen.availHeight, screen.colorDepth, screen.pixelDepth].join('x'));
  await safe('devicePixelRatio', () => devicePixelRatio);
  await safe('outer', () => outerWidth + 'x' + outerHeight);
  await safe('inner', () => innerWidth + 'x' + innerHeight);
  await safe('historyLength', () => history.length);
  await safe('rtcPeerConnection', () => typeof window.RTCPeerConnection);

  const webglInfo = (kind) => {
    const gl = document.createElement('canvas').getContext(kind);
    if (!gl) return { available: false };
    const dbg = gl.getExtension('WEBGL_debug_renderer_info');
    const names = ['VERSION', 'SHADING_LANGUAGE_VERSION', 'MAX_TEXTURE_SIZE', 'MAX_VIEWPORT_DIMS', 'MAX_RENDERBUFFER_SIZE',
      'ALIASED_LINE_WIDTH_RANGE', 'ALIASED_POINT_SIZE_RANGE', 'MAX_VERTEX_ATTRIBS', 'MAX_VERTEX_UNIFORM_VECTORS',
      'MAX_FRAGMENT_UNIFORM_VECTORS', 'MAX_VARYING_VECTORS', 'MAX_COMBINED_TEXTURE_IMAGE_UNITS', 'MAX_TEXTURE_IMAGE_UNITS',
      'MAX_VERTEX_TEXTURE_IMAGE_UNITS', 'MAX_CUBE_MAP_TEXTURE_SIZE', 'RED_BITS', 'GREEN_BITS', 'BLUE_BITS', 'ALPHA_BITS', 'DEPTH_BITS', 'STENCIL_BITS'];
    const params = names.map((n) => { const v = gl.getParameter(gl[n]); return n + '=' + (v && typeof v === 'object' ? Array.from(v).join(',') : String(v)); });
    const precision = ['VERTEX_SHADER', 'FRAGMENT_SHADER'].flatMap((s) => ['LOW_FLOAT', 'MEDIUM_FLOAT', 'HIGH_FLOAT', 'LOW_INT', 'MEDIUM_INT', 'HIGH_INT']
      .map((p) => { const f = gl.getShaderPrecisionFormat(gl[s], gl[p]); return [s, p, f.rangeMin, f.rangeMax, f.precision].join(':'); }));
    const ext = (gl.getSupportedExtensions() || []).slice().sort();
    return {
      available: true,
      vendor: dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR),
      renderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
      paramsHash: fnv(params.join('|')),
      precisionHash: fnv(precision.join('|')),
      extensionsHash: fnv(ext.join(',')),
      extensionCount: ext.length,
    };
  };
  await safe('webgl1', () => webglInfo('webgl'));
  await safe('webgl2', () => webglInfo('webgl2'));

  await safe('fonts', () => {
    const candidates = ['Arial', 'Arial Black', 'Calibri', 'Cambria', 'Candara', 'Consolas', 'Constantia', 'Corbel', 'Courier New',
      'Ebrima', 'Franklin Gothic Medium', 'Gabriola', 'Georgia', 'Impact', 'Lucida Console', 'Lucida Sans Unicode', 'Malgun Gothic',
      'Microsoft Sans Serif', 'MS Gothic', 'Palatino Linotype', 'Segoe UI', 'Segoe Print', 'SimSun', 'Sylfaen', 'Tahoma',
      'Times New Roman', 'Trebuchet MS', 'Verdana', 'Helvetica', 'Helvetica Neue', 'Menlo', 'Monaco', 'Avenir', 'Futura',
      'Geneva', 'Gill Sans', 'Lucida Grande', 'Optima', 'Hiragino Sans', 'Apple Color Emoji', 'Apple SD Gothic Neo',
      'DejaVu Sans', 'DejaVu Serif', 'Liberation Sans', 'Liberation Mono', 'Ubuntu', 'Noto Sans', 'Cantarell', 'Noto Color Emoji'];
    const bases = ['monospace', 'serif', 'sans-serif'];
    const ctx = document.createElement('canvas').getContext('2d');
    const text = 'mmmmmmmmmmlli1WWQ@#';
    const width = (font) => { ctx.font = '72px ' + font; return ctx.measureText(text).width; };
    const baseWidths = bases.map((b) => width(b));
    const present = candidates.filter((f) => bases.some((b, i) => width('"' + f + '", ' + b) !== baseWidths[i]));
    return { present, hash: fnv(present.join(',')), count: present.length };
  });

  await safe('canvasHash', () => {
    const c = document.createElement('canvas'); c.width = 240; c.height = 60;
    const x = c.getContext('2d'); x.textBaseline = 'top'; x.font = '16px Arial';
    x.fillStyle = '#f60'; x.fillRect(10, 10, 100, 20); x.fillStyle = '#069'; x.fillText('ph-probe 123 ☺', 2, 15);
    x.fillStyle = 'rgba(102, 204, 0, 0.7)'; x.fillText('ph-probe 123 ☺', 4, 17);
    return fnv(c.toDataURL());
  });

  await safe('audioSum', async () => {
    const ctx = new OfflineAudioContext(1, 5000, 44100);
    const osc = ctx.createOscillator(); osc.type = 'triangle'; osc.frequency.value = 10000;
    const comp = ctx.createDynamicsCompressor();
    osc.connect(comp); comp.connect(ctx.destination); osc.start(0);
    const buf = await ctx.startRendering();
    const data = buf.getChannelData(0);
    let sum = 0; for (let i = 4500; i < 5000; i++) sum += Math.abs(data[i]);
    return sum.toFixed(10);
  });
  await safe('audioSampleRate', () => new AudioContext().sampleRate);

  await safe('context', () => ({
    href: location.href,
    origin: location.origin,
    isSecureContext: window.isSecureContext,
    topLevel: window.top === window,
  }));
  await safe('geolocationPermission', async () => (await navigator.permissions.query({ name: 'geolocation' })).state);
  await safe('geolocation', () => new Promise((resolve) => {
    if (!navigator.geolocation) return resolve({ outcome: 'unavailable' });
    const timer = setTimeout(() => resolve({ outcome: 'timeout' }), 5000);
    navigator.geolocation.getCurrentPosition(
      (p) => {
        clearTimeout(timer);
        resolve({
          outcome: 'position',
          latitude: p.coords.latitude,
          longitude: p.coords.longitude,
          accuracy: p.coords.accuracy,
          altitude: p.coords.altitude,
          altitudeAccuracy: p.coords.altitudeAccuracy,
          heading: p.coords.heading,
          speed: p.coords.speed,
        });
      },
      (e) => { clearTimeout(timer); resolve({ outcome: 'error', code: e.code, message: e.message }); },
      { timeout: 4500, maximumAge: 0, enableHighAccuracy: false });
  }));

  await safe('httpHeaders', async () => {
    const h = await (await fetch('/headers?n=' + Math.random())).json();
    return { ua: h['user-agent'], acceptLanguage: h['accept-language'], acceptEncoding: h['accept-encoding'] };
  });

  document.getElementById('result').textContent = JSON.stringify(out);
  document.title = 'ph-probe-done';
})();
</script></body></html>`;

http.createServer((req, res) => {
  const url = new URL(req.url, 'http://probe');
  if (url.pathname === '/probe') {
    navLog.push({ at: new Date().toISOString(), ua: req.headers['user-agent'], acceptLanguage: req.headers['accept-language'] });
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' });
    return res.end(PAGE);
  }
  if (url.pathname === '/headers') {
    res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
    return res.end(JSON.stringify(req.headers));
  }
  if (url.pathname === '/navlog') {
    res.writeHead(200, { 'content-type': 'application/json' });
    return res.end(JSON.stringify(navLog));
  }
  res.writeHead(404); res.end();
}).listen(PORT, '0.0.0.0', () => console.log(`probe listening on ${PORT}`));
