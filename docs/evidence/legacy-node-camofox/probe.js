export const PROBE_EXPR = `(async () => {
  const c = document.createElement('canvas'); c.width = 220; c.height = 50;
  const x = c.getContext('2d'); x.textBaseline = 'top'; x.font = '16px Arial';
  x.fillStyle = '#f60'; x.fillRect(10, 10, 100, 20); x.fillStyle = '#069'; x.fillText('camofox-probe 123', 2, 15);
  const fnv = (str) => { let h = 0x811c9dc5; for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; } return h.toString(16); };
  const canvasHash = fnv(c.toDataURL());
  let webgl = {};
  try {
    const g = document.createElement('canvas').getContext('webgl');
    const ext = g.getExtension('WEBGL_debug_renderer_info');
    webgl = { vendor: g.getParameter(ext ? ext.UNMASKED_VENDOR_WEBGL : g.VENDOR), renderer: g.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : g.RENDERER) };
  } catch (e) { webgl = { err: String(e) }; }
  const audioSum = 'not_measured_xray';
  const h = await fetch('/headers').then(r => r.json());
  return {
    ua: navigator.userAgent, httpUAfetch: h['user-agent'], acceptLang: h['accept-language'],
    platform: navigator.platform, oscpu: navigator.oscpu, hc: navigator.hardwareConcurrency,
    lang: navigator.language, langs: navigator.languages.join(','),
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone, tzOffset: new Date().getTimezoneOffset(),
    screen: [screen.width, screen.height, screen.availWidth, screen.availHeight, screen.colorDepth].join('x'),
    dpr: devicePixelRatio, inner: innerWidth + 'x' + innerHeight, outer: outerWidth + 'x' + outerHeight,
    touch: navigator.maxTouchPoints, histLen: history.length, webglVendor: webgl.vendor || webgl.err, webglRenderer: webgl.renderer,
    canvasHash, audioSum, cookie: document.cookie, ls: localStorage.getItem('probe')
  };
})()`;
