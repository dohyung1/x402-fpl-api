import {dashboard} from "./dashboard.mjs";

const WEEK = 7 * 86400000;
const MAX_BYTES = 512;
const JSON_TYPE = /^application\/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?$/i;
const encoder = new TextEncoder();

function isoWeek(time) {
  // The Thursday of an ISO week determines its year.
  const date = new Date(time);
  date.setUTCHours(0, 0, 0, 0);
  date.setUTCDate(date.getUTCDate() + 4 - (date.getUTCDay() || 7));
  const year = date.getUTCFullYear();
  const week = 1 + Math.floor((date - Date.UTC(year, 0, 1)) / WEEK);
  return `${year}-W${String(week).padStart(2, "0")}`;
}

function response(status, body = null, headers = {}) {
  return new Response(body, {
    status,
    headers: {
      "Cache-Control": "private, no-cache, no-store, max-age=0",
      "Content-Security-Policy":
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
      "Cross-Origin-Resource-Policy": "same-origin",
      "Referrer-Policy": "no-referrer",
      "Strict-Transport-Security": "max-age=31536000",
      "X-Content-Type-Options": "nosniff",
      "X-Frame-Options": "DENY",
      "X-Robots-Tag": "noindex, nofollow",
      ...headers,
    },
  });
}

function digest(text) {
  return crypto.subtle.digest("SHA-256", encoder.encode(text));
}

async function authorized(request, password) {
  if (typeof password !== "string" || !password.trim()) return false;
  const auth = request.headers.get("Authorization") ?? "";
  const match = /^Basic +([A-Za-z0-9+/]+={0,2})$/i.exec(auth);
  if (!match) return false;
  const expected = btoa(String.fromCharCode(...encoder.encode(`admin:${password}`)));
  const [a, b] = await Promise.all([digest(match[1]), digest(expected)]);
  return crypto.subtle.timingSafeEqual(a, b);
}

async function readReport(request) {
  const length = request.headers.get("Content-Length");
  if (length !== null) {
    if (!/^\d+$/.test(length)) return response(400);
    if (Number(length) > MAX_BYTES) return response(413);
  }
  if (!request.body) return response(400);

  const reader = request.body.getReader();
  const bytes = new Uint8Array(MAX_BYTES);
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (size + value.byteLength > MAX_BYTES) {
        await reader.cancel();
        return response(413);
      }
      bytes.set(value, size);
      size += value.byteLength;
    }
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(0, size));
    const data = JSON.parse(text);
    // Valid keys and values contain no colons. Reject duplicate JSON keys too.
    if (!data || Object.keys(data).length !== 3 || text.split(":").length !== 4 ||
      data.week !== isoWeek(Date.now()) || typeof data.returning !== "boolean" ||
      typeof data.retry_token !== "string" || !/^[0-9a-f]{32}$/.test(data.retry_token)) {
      return response(400);
    }
    return data;
  } catch {
    return response(400);
  } finally {
    reader.releaseLock();
  }
}

async function report(request, db) {
  const type = request.headers.get("Content-Type") ?? "";
  if (!JSON_TYPE.test(type) || request.headers.has("Content-Encoding")) return response(415);

  const data = await readReport(request);
  if (data instanceof Response) return data;
  const { week, returning, retry_token } = data;
  const hash = await digest(`${week}:${retry_token}`);

  // D1 executes the conditional increment and token insert in one transaction.
  await db.batch([
    db.prepare(`
      INSERT INTO weekly_totals (week, active, returning_count)
      SELECT ?1, 1, ?2
      WHERE NOT EXISTS (SELECT 1 FROM weekly_tokens WHERE week = ?1 AND digest = ?3)
      ON CONFLICT (week) DO UPDATE SET
        active = active + 1,
        returning_count = returning_count + excluded.returning_count
    `).bind(week, Number(returning), hash),
    db.prepare(`
      INSERT INTO weekly_tokens (week, digest) VALUES (?, ?)
      ON CONFLICT (week, digest) DO NOTHING
    `).bind(week, hash),
  ]);
  return response(204);
}

async function handle(request, env) {
  const url = new URL(request.url);
  if (url.protocol !== "https:") return response(403);
  if (url.href.includes("?")) return response(400);
  const origin = request.headers.get("Origin");
  const site = request.headers.get("Sec-Fetch-Site");
  // A link from another app can navigate to the login challenge, never read it via fetch.
  const dashboardLink = url.pathname === "/dashboard" && request.method === "GET" &&
    request.headers.get("Sec-Fetch-Mode") === "navigate" && request.headers.get("Sec-Fetch-Dest") === "document";
  if (!dashboardLink && ((origin !== null && origin !== url.origin) ||
    (site !== null && site !== "same-origin" && site !== "none"))) {
    return response(403);
  }
  if (url.pathname === "/v1/weekly") {
    if (request.method !== "POST") return response(405, null, { Allow: "POST" });
    return report(request, env.DB);
  }
  if (url.pathname !== "/dashboard" && url.pathname !== "/v1/stats") return response(404);
  if (request.method !== "GET") return response(405, null, { Allow: "GET" });
  if (!(await authorized(request, env.DASHBOARD_PASSWORD))) {
    return response(
      401, null, { "WWW-Authenticate": "Basic realm=\"Dashboard\", charset=\"UTF-8\"" });
  }

  const now = Date.now();
  const currentWeek = isoWeek(now);
  const totals = env.DB.prepare(`
    SELECT week, active, returning_count AS "returning"
    FROM weekly_totals WHERE week BETWEEN ? AND ? ORDER BY week
  `);
  const { results: rows } = await totals.bind(isoWeek(now - 12 * WEEK), currentWeek).all();
  if (url.pathname === "/dashboard") {
    return response(
      200, dashboard(rows, currentWeek), { "Content-Type": "text/html; charset=utf-8" });
  }
  return response(
    200, JSON.stringify({ currentWeek, rows }), { "Content-Type": "application/json" });
}

export default {
  async fetch(request, env) {
    try {
      return await handle(request, env);
    } catch {
      return response(503);
    }
  },

  async scheduled(_event, env) {
    const now = Date.now();
    await env.DB.batch([
      env.DB.prepare("DELETE FROM weekly_tokens WHERE week < ?").bind(isoWeek(now)),
      env.DB.prepare("DELETE FROM weekly_totals WHERE week < ?").bind(isoWeek(now - 12 * WEEK)),
    ]);
  },
};
