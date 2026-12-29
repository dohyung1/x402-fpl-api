const DAY = 86_400_000;
const WEEK = 7 * DAY;
const WINDOW = 8;
const digits = new Intl.NumberFormat("ko-KR");
const ticks = new Intl.NumberFormat("ko-KR", {notation: "compact", maximumSignificantDigits: 3});
const count = (n) => (Number.isSafeInteger(n) && n >= 0 ? n : null);
const number = (n) => (n == null ? "—" : digits.format(n));
const percent = (n) => (n == null ? "—" : `${n.toFixed(1)}%`);

function escape(value) {
  const entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
  return String(value).replace(/[&<>"']/g, (ch) => entities[ch]);
}

// January 4 is always in ISO week 1. A week's Thursday determines its ISO year.
function monday(week) {
  if (typeof week !== "string" || !/^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$/.test(week)) return null;
  const year = Number(week.slice(0, 4));
  const jan4 = Date.parse(`${week.slice(0, 4)}-01-04T00:00:00Z`);
  const offset = (new Date(jan4).getUTCDay() + 6) % 7;
  const start = jan4 - offset * DAY + (Number(week.slice(-2)) - 1) * WEEK;
  return new Date(start + 3 * DAY).getUTCFullYear() === year ? start : null;
}

function date(start) {
  return new Date(start).toISOString().slice(5, 10).replace("-", ".");
}

function series(rows, end) {
  const records = new Map();
  for (const row of Array.isArray(rows) ? rows : []) {
    const start = monday(row?.week);
    if (start === null || start > end) continue;
    records.set(start, {
      week: row.week,
      active: count(row.active),
      returning: count(row.returning),
    });
  }

  function at(start) {
    const {week, active = null, returning = null} = records.get(start) ?? {};
    const prior = records.get(start - WEEK)?.active ?? null;
    const inconsistent =
      returning !== null && ((active !== null && returning > active) || (prior !== null && returning > prior));
    const valid = inconsistent ? null : returning;
    const rate = prior > 0 && valid !== null ? (valid / prior) * 100 : null;
    return {start, week, active, returning: valid, prior, rate, current: start === end};
  }

  const recent = Array.from({length: WINDOW}, (_, i) => at(end - (WINDOW - 1 - i) * WEEK));
  const history = [...records.keys()].sort((a, b) => b - a).map(at);
  return {recent, history};
}

const icons = {
  lock: '<rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 15v2"/>',
  active: '<rect x="3" y="4" width="18" height="14" rx="3"/><path d="M8 21h8M6 11h3l2-4 2 8 2-4h3"/>',
  returning: '<path d="M9 4 4 9l5 5M4 9h10a6 6 0 0 1 0 12h-3"/>',
  rate: '<path d="M5 19 19 5"/><circle cx="7" cy="7" r="2.5"/><circle cx="17" cy="17" r="2.5"/>',
};

function icon(name) {
  return `<svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true" fill="none"
    stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[name]}</svg>`;
}

function cards({active, returning, prior, rate}) {
  const detail = rate !== null ? `지난주 활성 ${number(prior)}건 중 ${number(returning)}건 재참여` :
    prior === 0    ? "지난주 활성 설치가 0건입니다" :
    prior === null ? "지난주 활성 기록이 없습니다" :
                     "이번 주 재참여 수를 확인할 수 없습니다";
  return `<section class="cards" aria-label="이번 주 잠정 집계">
    <article class="feature">
      <h2>주간 재참여율 <i>${icon("rate")}</i></h2>
      <strong>${percent(rate)}</strong><p>${detail}</p>
    </article>
    <article>
      <h2>활성 설치 <i>${icon("active")}</i></h2>
      <strong>${number(active)}</strong><p>이번 주에 활동한 설치</p>
    </article>
    <article>
      <h2>재참여 설치 <i>${icon("returning")}</i></h2>
      <strong>${number(returning)}</strong><p>지난주에 이어 활동한 설치</p>
    </article>
  </section>`;
}

function bars(points, max) {
  return points
    .map(({active, returning}, i) => {
      const center = ((i + 0.5) * 100) / WINDOW;
      return [active, returning]
        .map((n, j) => {
          if (n === null) return "";
          const height = (n / max) * 100;
          const x = center + (j ? 0.25 : -3.5);
          if (n === 0)
            return `<circle class="${j ? "return" : "active"}" cx="${
              x + 1.625}%" cy="100%" r="2"><title>0</title></circle>`;
          return `<rect class="${j ? "return" : "active"}" x="${x}%" y="${100 - height}%"
        width="3.25%" height="${height}%" rx="3"><title>${j ? "재참여" : "활성"} ${number(n)}</title></rect>`;
        })
        .join("");
    })
    .join("");
}

function curve(points) {
  const segments = [];
  const dots = [];
  points.forEach(({rate, current}, i) => {
    if (rate === null) return;
    const x = ((i + 0.5) * 100) / WINDOW;
    const y = 100 - rate;
    const previous = points[i - 1]?.rate;
    if (previous != null) {
      const left = x - 100 / WINDOW;
      const line = `M${left} ${100 - previous} L${x} ${y}`;
      segments.push(`<path d="${line} V100 H${left} Z" fill="url(#wash)"/>
        <path d="${line}" fill="none" stroke="var(--green)" stroke-width="2.6"
          vector-effect="non-scaling-stroke" ${current ? 'stroke-dasharray="5 4"' : ""}/>`);
    }
    dots.push(`<circle cx="${x}%" cy="${y}%" r="4" stroke="var(--green)" stroke-width="2.3"
      fill="${current ? "var(--lime)" : "white"}"><title>${percent(rate)}</title></circle>`);
  });
  return `<svg width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
    <defs><linearGradient id="wash" x2="0" y2="1">
      <stop stop-color="#16b87f" stop-opacity=".24"/><stop offset="1" stop-color="#16b87f" stop-opacity=".02"/>
    </linearGradient></defs>${segments.join("")}</svg>${dots.join("")}`;
}

function chart(points, isRate) {
  const title = isRate ? "재참여율 추이" : "설치 활동 추이";
  const peak = Math.max(1, ...points.flatMap((p) => [p.active, p.returning]));
  const step = isRate ? 25 : Math.ceil(peak / 4);
  const hasData = points.some((p) => isRate ? p.rate !== null : p.active !== null || p.returning !== null);
  const legend = isRate ? '<span class="line">재참여율</span>' : '<span>활성</span><span>재참여</span>';
  const grid = [4, 3, 2, 1, 0]
                 .map((v) => `<div><small>${isRate ? `${v * step}%` : ticks.format(v * step)}</small></div>`)
                 .join("");
  const labels = points.map((p) => `<span>${p.current ? "이번 주" : date(p.start)}</span>`).join("");
  const content = hasData ?
    `<div class="plot" aria-hidden="true">
    <div class="grid">${grid}</div>
    <svg width="100%" height="100%">${isRate ? curve(points) : bars(points, 4 * step)}</svg>
    <div class="labels">${labels}</div>
  </div>` :
    `<p class="empty">${isRate ? "재참여율을 계산할 수 있는 주가 없습니다." : "최근 8주간 설치 기록이 없습니다."}</p>`;
  return `<article class="chart"><div class="heading"><h2>${title}</h2>
    <div class="legend">${legend}</div></div>${content}</article>`;
}

function table(history) {
  const rows = history
                 .map((p) => `<tr${p.current ? ' class="current"' : ""}>
    <th scope="row">${escape(p.week)}${p.current ? ' <em>진행 중</em>' : ""}
      <small>${date(p.start)} – ${date(p.start + 6 * DAY)}</small></th>
    <td>${number(p.active)}</td><td>${number(p.returning)}</td><td>${number(p.prior)}</td>
    <td>${p.rate === null ? "—" : `<span class="meter"><b style="width:${p.rate}%"></b></span>${percent(p.rate)}`}</td>
  </tr>`).join("");
  return `<article class="history">
    <h2>주간 기록</h2>
    <table aria-label="주간 설치 활동과 재참여율">
      <thead><tr><th scope="col">ISO 주차</th><th scope="col">활성 설치</th>
        <th scope="col">재참여 설치</th><th scope="col">직전 주 활성</th><th scope="col">재참여율</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="empty">아직 기록된 주간 데이터가 없습니다.</td></tr>'}</tbody>
    </table>
    <p>재참여율 = 해당 주 재참여 설치 ÷ 직전 주 활성 설치 × 100. 기록이 없거나 계산할 수 없는 값은 —로 표시합니다.</p>
  </article>`;
}

function content(rows, currentWeek) {
  const end = monday(currentWeek);
  if (end === null) return '<h1>주간 리텐션</h1><p>기준 주차를 확인할 수 없습니다.</p>';
  const {recent, history} = series(rows, end);
  return `<div class="intro">
    <div><h1>주간 리텐션</h1>
    <p>통계 수집에 참여한 설치 단위로 집계합니다. 사용자 수나 다운로드 수와는 다릅니다.</p></div>
    <div class="period"><b>${escape(currentWeek)}</b> <em>집계 중</em>
      <small>${date(end)} – ${date(end + 6 * DAY)} UTC · 이번 주는 잠정치입니다</small></div>
  </div>
  ${cards(recent.at(-1))}
  <section aria-label="최근 8주 추이">
    <div class="sub"><h2>최근 8주</h2><p>월요일 시작 · UTC 기준</p></div>
    <div class="charts">${chart(recent, false)}${chart(recent, true)}</div>
  </section>
  ${table(history)}`;
}

export function dashboard(rows, currentWeek) {
  return `<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex,nofollow">
  <title>주간 리텐션 · FPL Intelligence</title>
  <style>${styles}</style>
</head>
<body>
  <header><div class="wrap">
    <div class="brand">
      <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
        <rect width="34" height="34" rx="10" fill="#073d32"/>
        <path d="M6 24 12 10h5l-6 14zm8 0 6-14h5l-6 14z" fill="#cbfc70"/>
        <circle cx="25" cy="21.5" r="2.7" fill="white"/>
      </svg> FPL Intelligence
    </div>
    <span class="private">${icon("lock")} 비공개 운영 대시보드</span>
  </div></header>
  <main class="wrap">${content(rows, currentWeek)}</main>
</body>
</html>`;
}

const styles = `
:root {
  --ink: #102e28; --muted: #576e68; --green: #007954; --lime: #c0fa68;
  --border: #dce7e2; --soft: #e3f7ed; --mint: #87e4b5;
  font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif;
  font-variant-numeric: tabular-nums;
  color: var(--ink);
  background: #f5f8f6;
  word-break: keep-all;
}
* { box-sizing: border-box }
body, h1, h2, p { margin: 0 }
.wrap { width: min(1120px, 92%); margin: auto }
header { border-bottom: 1px solid var(--border); background: #fff }
header .wrap, .intro, .heading, .sub, h2 {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
}
header .wrap { height: 72px }
.brand, .private, .legend, .legend span, em { display: inline-flex; align-items: center; gap: 9px }
.brand { font-size: 19px; font-weight: 750; letter-spacing: -.7px }
.private, small, p, .legend { color: var(--muted); font-size: 13px; line-height: 1.6 }
.private { gap: 6px; font-weight: 600 }
.private svg { width: 15px }
main { padding: 44px 0 60px }
.intro { margin-bottom: 26px }
h1 { font-size: 34px; letter-spacing: -.055em; margin-bottom: 8px }
.intro p { font-size: 14px }
.period { text-align: right }
.period b { letter-spacing: -.03em }
em {
  padding: 4px 9px; border-radius: 20px; background: var(--soft); color: #066345;
  font-size: 12px; font-style: normal; font-weight: 650; margin-left: 5px; gap: 6px;
}
em::before { content: ""; width: 6px; height: 6px; background: #009962; border-radius: 50% }
small { display: block; font-weight: 450; font-size: 12px }
.period small { margin-top: 6px }
.cards, .charts { display: grid; gap: 18px }
.cards { grid-template-columns: 1.15fr 1fr 1fr }
article {
  background: white; border: 1px solid var(--border); border-radius: 19px;
  padding: 24px; min-width: 0; box-shadow: 0 3px 6px #0b302504;
}
h2 { font-size: 17px; letter-spacing: -.035em }
.cards h2 { font-size: 15px }
i {
  background: var(--soft); color: var(--green); display: grid;
  place-items: center; width: 34px; height: 34px; border-radius: 11px;
}
strong {
  display: block; font-size: clamp(34px, 4vw, 46px); letter-spacing: -.055em;
  margin: 12px 0 7px; line-height: 1.1; overflow-wrap: anywhere;
}
.feature {
  background: repeating-radial-gradient(circle at 119% 140%, transparent 0 21px, #a6ffbf1c 22px 23px),
    linear-gradient(115deg, #063d32, #075843);
  color: #fff; border-color: transparent;
}
.feature i { color: var(--lime); background: #ffffff16 }
.feature strong { color: var(--lime) }
.feature p { color: #d4f5e8 }
.sub { margin: 34px 0 14px }
.sub h2 { font-size: 20px }
.charts { grid-template-columns: repeat(2, minmax(0, 1fr)) }
.legend { gap: 14px; font-size: 12px }
.legend span { gap: 5px }
.legend span::before { content: ""; width: 10px; height: 10px; border-radius: 3px; background: var(--green) }
.legend span:first-child:not(.line)::before { background: var(--mint) }
.legend .line::before { width: 14px; height: 3px }
.plot { position: relative; height: 176px; margin: 32px 0 30px 42px }
.plot::before {
  content: ""; position: absolute; right: 0; inset-block: -8px;
  width: 12.5%; background: #f2f9ee; border-radius: 6px;
}
.grid { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: space-between }
.grid div { position: relative; border-top: 1px dashed #dbe6e1 }
.grid div:last-child { border-top-style: solid }
.grid small { position: absolute; right: calc(100% + 9px); transform: translateY(-50%); font-size: 11px }
.plot svg { position: relative; overflow: visible }
.active { fill: var(--mint) }
.return { fill: var(--green) }
.labels {
  display: grid; grid-template-columns: repeat(8, 1fr); position: absolute;
  top: calc(100% + 14px); width: 100%; text-align: center; color: var(--muted); font-size: 11px;
}
.labels span:last-child { color: var(--green); font-weight: bold }
.empty { text-align: center; padding: 36px 0; color: var(--muted) }
.chart .empty { display: grid; place-items: center; min-height: 238px }
.history { margin-top: 22px; padding: 0; overflow: hidden }
.history h2 { padding: 22px 24px }
table { border-collapse: collapse; font-size: 14px; width: 100%; text-align: right; table-layout: fixed }
th, td { border-block: 1px solid #e6eee9; padding: 14px 24px; overflow-wrap: anywhere }
th:first-child { width: 26%; text-align: left }
th:last-child { width: 24% }
thead { background: #f7faf8; color: var(--muted); font-size: 12px }
tbody tr:hover { background: #f6fcf9 }
.current { background: #f4fcf7 }
td:last-child:not(.empty) { color: var(--green); font-weight: bold }
th small { margin-top: 3px }
.meter { display: inline-block; background: #e6f1eb; width: 40%; height: 6px; border-radius: 8px; margin: 0 12px 2px 0 }
.meter b { display: block; height: 100%; background: #0aa773; border-radius: inherit }
.history p { padding: 18px 24px; font-size: 12px }
@media (max-width: 900px) {
  .charts { grid-template-columns: 1fr }
  .cards, .charts { gap: 12px }
  article { padding: 18px }
  .intro { align-items: start; flex-direction: column; gap: 16px }
  .period { text-align: left }
  .period small { display: inline-block; margin-left: 6px }
  th, td { padding: 13px 10px }
  th:first-child { width: 30% }
  th:last-child { width: 19% }
  .meter { display: none }
}
@media (max-width: 650px) {
  header .wrap { height: 60px }
  .brand { font-size: 16px; gap: 6px }
  .brand svg { width: 28px }
  .private { font-size: 11px; gap: 3px }
  main { padding: 26px 0 36px }
  h1 { font-size: 28px }
  .intro { margin-bottom: 18px }
  .intro p { font-size: 13px }
  .period small { display: block; margin: 4px 0 0 }
  .cards { grid-template-columns: repeat(2, minmax(0, 1fr)) }
  .cards article { padding: 15px }
  .cards .feature { grid-column: 1 / -1; padding: 18px }
  .feature strong { font-size: 40px }
  .cards h2 { font-size: 14px }
  .cards p, .sub p { font-size: 12px }
  i { width: 28px; height: 28px; border-radius: 8px }
  .sub { margin-top: 26px }
  .plot { height: 146px; margin-left: 34px }
  .labels { font-size: 10px; letter-spacing: -.04em }
  .chart .empty { min-height: 142px }
  .history h2, .history p { padding: 16px }
  table { font-size: 12px }
  thead { font-size: 11px }
  th, td { padding: 12px 4px }
  th:first-child { padding-left: 10px; width: 27% }
  th:last-child, td:last-child { padding-right: 10px; width: 20% }
  th small { display: none }
  th em { display: flex; width: fit-content; font-size: 10px; margin: 4px 0 0; padding: 2px 5px }
}
@media (max-width: 410px) {
  .labels span:nth-child(odd) { visibility: hidden }
  .labels span:last-child { white-space: nowrap }
  .brand { font-size: 15px }
  .private { font-size: 10px }
  .legend { gap: 8px }
  th:first-child { font-size: 11px }
}
`;
