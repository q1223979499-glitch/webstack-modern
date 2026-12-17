// Cloudflare Pages _worker.js: whole-site password gate (Basic Auth, same domain).
// Password comes from the Pages secret SITE_PASSWORD, never hardcoded here.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname === 'wlu.loc.cc' && url.pathname === '/') {
      return new Response('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>wlu.loc.cc</title></head><body style="font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0"><main style="text-align:center"><h1>wlu.loc.cc</h1><p>个人导航站备用入口</p><p><a href="https://wl.kz.ci/">进入导航站</a></p></main></body></html>', {
        status: 200,
        headers: { 'Content-Type': 'text/html; charset=utf-8' },
      });
    }
    const password = env.SITE_PASSWORD;
    if (!password) {
      return new Response('Service not configured', { status: 503 });
    }
    const auth = request.headers.get('Authorization') || '';
    let ok = false;
    if (auth.startsWith('Basic ')) {
      try {
        const decoded = atob(auth.slice(6));
        const i = decoded.indexOf(':');
        const supplied = i >= 0 ? decoded.slice(i + 1) : decoded;
        ok = supplied === password;
      } catch (e) {
        ok = false;
      }
    }
    if (!ok) {
      return new Response('需要密码才能访问本站', {
        status: 401,
        headers: { 'WWW-Authenticate': 'Basic realm="wl.kz.ci", charset="UTF-8"' },
      });
    }
    return env.ASSETS.fetch(request);
  },
};
