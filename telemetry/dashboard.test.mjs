import assert from "node:assert/strict";
import test from "node:test";

import {dashboard} from "./dashboard.mjs";

const row = (week, active, returning) => ({week, active, returning});
const cards = (html) => [...html.matchAll(/<strong>(.*?)<\/strong>/g)].map((match) => match[1]);

test("uses the previous ISO week's active installs even across a 53-week year", () => {
  const rows = [row("2026-W53", 20, 3), row("2027-W01", 10, 5)];
  const html = dashboard(rows, "2027-W01");
  assert.deepEqual(cards(html), ["25.0%", "10", "5"]);
  assert.match(html, /지난주 활성 20건 중 5건 재참여/);
  assert.match(html, /01\.04 – 01\.10 UTC · 이번 주는 잠정치/);
  assert.match(html, /2027-W01 <em>진행 중/);
  assert.match(html, /설치 단위/);
  assert.match(html, /사용자 수나 다운로드 수와는 다릅니다/);
  assert.match(html, /25\.0%<\/td>/);
});

test("ignores nonexistent week 53 in a 52-week year and future records", () => {
  const html = dashboard(
    [
      row("2025-W52", 30, 0),
      row("2025-W53", 999, 0),
      row("2026-W01", 15, 10),
      row("2026-W02", 999, 5),
    ],
    "2026-W01");
  assert.deepEqual(cards(html), ["33.3%", "15", "10"]);
  assert.doesNotMatch(html, /2025-W53|2026-W02|999<\/td>/);
});

test("never bridges a missing week in the rate or trend line", () => {
  const rows = [row("2026-W48", 12, 2), row("2026-W49", 20, 6), row("2026-W51", 10, 5)];
  const html = dashboard(rows, "2026-W51");
  assert.deepEqual(cards(html), ["—", "10", "5"]);
  assert.match(html, /50\.0%<\/td>/);
  assert.doesNotMatch(html, /25\.0%/);
  const next = dashboard([...rows, row("2026-W52", 8, 2)], "2026-W52");
  assert.deepEqual(cards(next), ["20.0%", "8", "2"]);
  assert.doesNotMatch(next, /non-scaling-stroke/);
});

test("missing current row does not promote the latest historical record", () => {
  const html = dashboard([row("2026-W51", 20, 3), row("2026-W52", 10, 5)], "2026-W53");
  assert.deepEqual(cards(html), ["—", "—", "—"]);
  assert.match(html, /25\.0%<\/td>/);
  assert.doesNotMatch(html, /<tr class="current">/);
});

test("zero denominator is unavailable, zero returns with a positive denominator are measured", () => {
  const rows = [row("2026-W49", 0, 0), row("2026-W50", 23, 0)];
  assert.deepEqual(cards(dashboard(rows, "2026-W50")), ["—", "23", "0"]);
  rows.push(row("2026-W51", 0, 0));
  assert.deepEqual(cards(dashboard(rows, "2026-W51")), ["0.0%", "0", "0"]);
});

test("empty history has no invented counts, percentages or plotted data", () => {
  const html = dashboard([], "2026-W53");
  assert.deepEqual(cards(html), ["—", "—", "—"]);
  assert.match(html, /아직 기록된 주간 데이터가 없습니다/);
  assert.doesNotMatch(html, /\d+\.\d+%<|NaN|Infinity|undefined|class="plot"/);
});

test("invalid numbers and input markup cannot leak into HTML or SVG", () => {
  const payload = '"><script>alert(1)</script>';
  for (const bad of [payload, -1, 1.5, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1, "10", true, null]) {
    const html = dashboard([row(payload, 1, 1), row("2026-W02", bad, bad)], "2026-W02");
    assert.deepEqual(cards(html), ["—", "—", "—"]);
    assert.doesNotMatch(html, /alert|NaN|Infinity|undefined/);
  }
  assert.doesNotMatch(dashboard([], payload), /alert/);
  const inconsistent = dashboard([row("2026-W01", 3, 0), row("2026-W02", 4, 5)], "2026-W02");
  assert.deepEqual(cards(inconsistent), ["—", "4", "—"]);
});

test("standalone Korean page renders inline SVG and a table without scripts or remote assets", () => {
  const rows = [row("2026-W50", 1000, 3), row("2026-W51", 820, 500), row("2026-W52", 900, 410)];
  const html = dashboard(rows, "2026-W52");
  assert.match(html, /^<!doctype html>\s*<html lang="ko">/i);
  assert.match(html, /<svg[\s\S]*non-scaling-stroke/);
  assert.match(html, /<table[\s\S]*1,000/);
  assert.doesNotMatch(html, /<script|<link|<iframe|\son\w+=|\b(?:src|href)=|@import|https?:|url\((?!#)/i);
  assert.match(html, /<\/html>$/);
});
