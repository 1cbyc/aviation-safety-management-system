// Takes daily database backups from the server and keeps them in R2.
// It can only add a backup: there is no way to read, replace or delete one through it.
// Bindings: BACKUPS (R2 bucket), TOKEN_SHA256 (hash of the server's upload token).

const KEEP_DAYS = 14;
const NAME = /^\/(asms-\d{8}-\d{6}\.db\.gz)$/;

const hex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, '0')).join('');

export default {
  async fetch(request, env) {
    const token = (request.headers.get('Authorization') || '').replace(/^Bearer /, '');
    const hash = hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(token)));
    if (hash !== env.TOKEN_SHA256) return new Response('Not allowed\n', { status: 403 });

    const name = NAME.exec(new URL(request.url).pathname)?.[1];
    const sha256 = request.headers.get('X-SHA256') || '';
    if (request.method !== 'PUT' || !name || !/^[0-9a-f]{64}$/.test(sha256)) {
      return new Response('Bad request\n', { status: 400 });
    }

    // R2 refuses the upload if it doesn't match the hash. An existing backup is never replaced
    const saved = await env.BACKUPS.put(name, request.body, { sha256, onlyIf: new Headers({ 'If-None-Match': '*' }) });
    if (!saved) return new Response('Already saved\n', { status: 409 });

    // old backups go only after a new one arrives, so if the server dies the last ones stay
    const cutoff = Date.now() - KEEP_DAYS * 86400 * 1000;
    const { objects } = await env.BACKUPS.list({ prefix: 'asms-' });
    const old = objects.filter((o) => o.uploaded.getTime() < cutoff).map((o) => o.key);
    if (old.length) await env.BACKUPS.delete(old);

    return Response.json({ name, size: saved.size, removed: old.length }, { status: 201 });
  },
};
