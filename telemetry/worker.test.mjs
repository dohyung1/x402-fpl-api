import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {timingSafeEqual} from "node:crypto";
import {readFileSync} from "node:fs";
import {beforeEach, test} from "node:test";

import worker from "./worker.mjs";

// Workers exposes this operation on SubtleCrypto. Node provides it in node:crypto.
crypto.subtle.timingSafeEqual ??= timingSafeEqual;
const schema = readFileSync(new URL("./schema.sql", import.meta.url), "utf8");
const origin = "https://telemetry.test";
const valid = {
  week: "2026-W53",
  returning: true,
  retry_token: "a".repeat(32)
};
const password = "local:test";
const basic = value => "Basic " + Buffer.from(value).toString("base64");
const auth = basic(`admin:${password}`);
let now;
beforeEach(t => {
  now = Date.parse("2027-01-03T23:59:59Z");
  t.mock.method(Date, "now", () => now);
});

// Replay the Worker's bound statements in a fresh in-memory SQLite database.
function database() {
  let script = schema;
  function query(sql) {
    const output = execFileSync("sqlite3", ["-bail", "-json", ":memory:"], {
      input: script + "\n" + sql,
      encoding: "utf8",
    });
    return output ? JSON.parse(output) : [];
  }
  return {
    query,
    prepare(sql) {
      return {
        bind(...args) {
          const params = args.map((value, index) => {
            if (value instanceof ArrayBuffer)
              value = "X'" + Buffer.from(value).toString("hex") + "'";
            else
              assert.match(String(value), /^(?:[01]|\d{4}-W\d\d)$/);
            return `.parameter set ?${index + 1} ${value}`;
          });
          const statement = [".parameter clear", ...params, sql + ";"].join("\n");
          return { statement, all: () => ({ results: query(statement) }) };
        },
      };
    },
    batch(statements) {
      assert.equal(statements.length, 2);
      script += "\nBEGIN;\n" + statements.map(s => s.statement).join("\n") + "\nCOMMIT;\n";
      query("");
    },
  };
}

function post(db, body = JSON.stringify(valid), headers = {}, path = "/v1/weekly") {
  const request = new Request(origin + path, {
    method: "POST",
    body,
    duplex: "half",
    headers: { "Content-Type": "application/json", ...headers },
  });
  return worker.fetch(request, { DB: db });
}

function get(db, path, authorization = auth, secret = password) {
  const headers = authorization ? { Authorization: authorization } : {};
  return worker.fetch(
    new Request(origin + path, { headers }), { DB: db, DASHBOARD_PASSWORD: secret });
}

test("atomic retry deduplication keeps the first flag and stores only a digest", async () => {
  const db = database();
  const reports = [
    valid,
    {...valid, returning: false },
    {...valid, returning: false, retry_token: "b".repeat(32) },
    {...valid, retry_token: "b".repeat(32) },
  ];
  for (const report of reports) {
    const res = await post(db, JSON.stringify(report),
      { Origin: origin, "Content-Type": "application/json; charset=UTF-8" });
    assert.equal(res.status, 204);
    assert.equal(res.body, null);
    assert.equal(res.headers.has("Access-Control-Allow-Origin"), false);
  }
  const rows = [{ week: valid.week, active: 2, returning: 1 }];
  assert.deepEqual(await (await get(db, "/v1/stats")).json(), { currentWeek: valid.week, rows });
  assert.deepEqual(
    db.query("PRAGMA table_info(weekly_tokens);").map(col => col.name), ["week", "digest"]);
  const tokens = db.query("SELECT hex(digest) AS hash FROM weekly_tokens;");
  assert.equal(tokens.length, 2);
  for (const { hash } of tokens) assert.match(hash, /^[0-9A-F]{64}$/);
});

test("UTC rollover purges tokens and bounds totals to 13 weeks", async () => {
  const db = database();
  const monday = now + 1000;
  const week = 7 * 86400000;
  const boundaries = [
    [13, "2026-W41"],
    [12, "2026-W42"],
    [1, "2026-W53"],
    [0, "2027-W01"],
  ];
  for (const [offset, label] of boundaries) {
    now = monday - offset * week;
    assert.equal((await post(db, JSON.stringify({...valid, week: label }))).status, 204);
  }
  assert.equal((await post(db)).status, 400);
  const weeks = ["2026-W42", "2026-W53", "2027-W01"];
  const stats = await (await get(db, "/v1/stats")).json();
  assert.deepEqual(stats.rows.map(row => row.week), weeks);
  assert.equal(stats.currentWeek, "2027-W01");
  assert.equal(db.query("SELECT DISTINCT hex(digest) FROM weekly_tokens;").length, 4);
  await worker.scheduled({}, { DB: db });
  assert.deepEqual(db.query("SELECT week FROM weekly_tokens;"), [{ week: "2027-W01" }]);
  assert.deepEqual(
    db.query("SELECT week FROM weekly_totals ORDER BY week;").map(row => row.week), weeks);
});

test("both private routes fail closed and use Basic admin credentials", async () => {
  const db = database();
  for (const path of ["/dashboard", "/v1/stats"]) {
    const unconfigured = await worker.fetch(
      new Request(origin + path, { headers: { Authorization: auth } }), { DB: db });
    assert.equal(unconfigured.status, 401);
    const invalid = [
      [null, password],
      [auth, ""],
      [auth, null],
      [auth, "  "],
      ["Basic !!!", password],
      [basic("admin:wrong"), password],
      [basic("other:" + password), password],
      ["Bearer token", password],
    ];
    for (const [header, secret] of invalid) {
      const res = await get(db, path, header, secret);
      assert.equal(res.status, 401);
      assert.match(res.headers.get("WWW-Authenticate"), /^Basic /);
      assert.equal(await res.text(), "");
    }
    const res = await get(db, path);
    assert.equal(res.status, 200);
    assert.match(res.headers.get("Cache-Control"), /no-store/);
    assert.match(res.headers.get("Content-Security-Policy"), /frame-ancestors 'none'/);
    assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
    assert.equal(res.headers.has("Access-Control-Allow-Origin"), false);
    if (path === "/dashboard") {
      assert.match(res.headers.get("Content-Type"), /^text\/html/);
      assert.match(await res.text(), /2026-W53/);
    }
    assert.equal((await get(db, path + "?")).status, 400);
    assert.equal((await post(db, "", {}, path)).status, 405);
  }
});

test("rejects invalid bodies, origins and routes before storage", async () => {
  const body = JSON.stringify(valid);
  const changes = [
    { week: "2026-W52" },
    { week: "2027-W01" },
    { week: "2026-W54" },
    { returning: 1 },
    { returning: "false" },
    { returning: undefined },
    { id: "extra" },
    { retry_token: "A".repeat(32) },
    { retry_token: "a".repeat(31) },
    { retry_token: "g".repeat(32) },
    { retry_token: [valid.retry_token] },
  ];
  const invalid = [
    "",
    "{",
    "null",
    "[]",
    "true",
    "{}",
    "{\"week\":\"2026-W53\"," + body.slice(1),
    ...changes.map(change => JSON.stringify({...valid, ...change })),
  ];
  for (const value of invalid) assert.equal((await post(null, value)).status, 400, value);
  const origins = [
    { Origin: "null" },
    { Origin: "https://elsewhere.test" },
    { "Sec-Fetch-Site": "same-site" },
    { "Sec-Fetch-Site": "cross-site" },
  ];
  for (const headers of origins) {
    assert.equal((await post(null, body, headers)).status, 403);
  }
  for (const type of ["text/plain", "application/jsonx", "application/json; charset=utf-16"]) {
    assert.equal((await post(null, body, { "Content-Type": type })).status, 415);
  }
  assert.equal((await post(null, body, {}, "/v1/weekly?x=1")).status, 400);
  assert.equal((await get(null, "/v1/weekly")).status, 405);
  assert.equal((await get(null, "/unknown")).status, 404);
  const preflight =
    await worker.fetch(new Request(origin + "/v1/weekly", { method: "OPTIONS" }), {});
  assert.equal(preflight.status, 405);
  assert.equal(preflight.headers.has("Access-Control-Allow-Origin"), false);
});

test("caps declared and streamed sizes and cancels oversized streams", async () => {
  assert.equal((await post(null, "{}", { "Content-Length": "513" })).status, 413);
  let cancelled = false;
  const stream = new ReadableStream({
    pull(controller) {
      controller.enqueue(new Uint8Array(200));
    },
    cancel() {
      cancelled = true;
    },
  });
  assert.equal((await post(null, stream)).status, 413);
  assert.equal(cancelled, true);
});

test("storage failures produce an empty retryable response", async () => {
  const res = await post({
    prepare() {
      throw new Error("private");
    }
  });
  assert.equal(res.status, 503);
  assert.equal(await res.text(), "");
});

test("external links reach HTTPS login but cross-site reads and plaintext never do", async () => {
  const headers = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document", "Sec-Fetch-Site": "cross-site"};
  const req = (url) => worker.fetch(new Request(url, {headers}), {});
  const challenge = await req(origin + "/dashboard");
  assert.equal(challenge.status, 401);
  assert.match(challenge.headers.get("Strict-Transport-Security"), /max-age=/);
  assert.equal((await req(origin + "/v1/stats")).status, 403);
  assert.equal((await req("http://telemetry.test/dashboard")).status, 403);
  headers["Sec-Fetch-Mode"] = "cors";
  assert.equal((await req(origin + "/dashboard")).status, 403);
});
