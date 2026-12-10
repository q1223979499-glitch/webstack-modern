// Cloudflare Pages _worker.js: whole-site password gate (Basic Auth, same domain).
// Password comes from the Pages secret SITE_PASSWORD, never hardcoded here.
export default {
  async fetch(request, env) {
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
