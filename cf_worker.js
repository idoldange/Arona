/**
 * Cloudflare Worker — reverse proxy for users' custom (OpenAI-compatible) endpoints.
 * Gemini traffic does not go through this worker.
 *
 * Request from the bot:
 *   x-proxy-secret: <PROXY_SECRET>
 *   x-upstream-url: https://provider.example/v1/chat/completions
 *   authorization, content-type, accept and the body are forwarded as they are.
 *
 * Deploy from the repo root:
 *   npx wrangler login
 *   npx wrangler deploy -c cf_worker.wrangler.jsonc
 *   npx wrangler secret put PROXY_SECRET -c cf_worker.wrangler.jsonc
 * .env on the bot:
 *   PROXY_URL=https://<worker>.<subdomain>.workers.dev
 *   PROXY_SECRET=<same value>
 */

// Allowlist, so nothing that identifies the bot host is passed upstream.
const FORWARDED_HEADERS = ["authorization", "content-type", "accept", "accept-encoding"];

function fail(status, message) {
  return new Response(JSON.stringify({ error: { code: status, message: `proxy: ${message}` } }), {
    status,
    headers: { "content-type": "application/json", "x-proxy-error": "1" },
  });
}

export default {
  async fetch(request, env) {
    // Fail closed: without a secret this would be an open proxy.
    if (!env.PROXY_SECRET) return fail(500, "PROXY_SECRET is not set on the worker");
    if (request.headers.get("x-proxy-secret") !== env.PROXY_SECRET) return fail(403, "forbidden");
    if (!["GET", "POST"].includes(request.method)) return fail(405, "method not allowed");

    let url;
    try {
      url = new URL(request.headers.get("x-upstream-url") || "");
    } catch {
      return fail(400, "missing or invalid x-upstream-url");
    }
    const host = url.hostname.replace(/\.$/, "");
    // Reject every textual-IP encoding glibc/getaddrinfo-style resolvers accept, not just
    // plain dotted-decimal: a host made entirely of dot-separated decimal or 0x-hex labels
    // ("127.0.0.1", "0x7f.0.0.1", "0x7f000001.", "2130706433") is a literal address in
    // disguise, however many labels it has. A single label with no dot at all is already
    // caught by the !host.includes(".") check below.
    const isIpLiteral = host.startsWith("[") ||
      host.split(".").every((label) => /^(0x[0-9a-f]+|[0-9]+)$/i.test(label));
    if (url.protocol !== "https:" || url.username || url.password || isIpLiteral ||
        host === "localhost" || !host.includes(".")) {
      return fail(400, "upstream must be a public https hostname");
    }

    const headers = new Headers();
    for (const name of FORWARDED_HEADERS) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }

    let upstream;
    try {
      upstream = await fetch(url.toString(), {
        method: request.method,
        headers,
        body: request.method === "POST" ? request.body : undefined,
        redirect: "manual",
      });
    } catch (err) {
      return fail(502, `upstream fetch failed: ${err.message}`);
    }
    if (upstream.status >= 300 && upstream.status < 400) return fail(502, "upstream redirected");

    const respHeaders = new Headers(upstream.headers);
    respHeaders.delete("content-encoding"); // fetch() already decoded the body
    respHeaders.delete("content-length");
    respHeaders.delete("set-cookie");
    return new Response(upstream.body, { status: upstream.status, headers: respHeaders });
  },
};
