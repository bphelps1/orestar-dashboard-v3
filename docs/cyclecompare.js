/**
 * cyclecompare.js — cycle-over-cycle comparison for three Overview charts.
 *
 *   Who Funds Oregon Campaigns  → donor-type composition, this cycle vs a past one
 *   Who Funds Oregon's Parties  → party composition, same treatment
 *   Fundraising vs past cycles  → cumulative raised, cut at the same calendar day
 *
 * The first two keep their "Trend" view and gain a "Compare" view, so the
 * filter toolbar keeps working on them as before. The fundraising tile is the
 * comparison alone, with only a cycle picker.
 *
 * A cycle is Dec of the pre-election year → Nov of the election year, the same
 * definition the cycle preset buttons use.
 */
"use strict";

const CC_MONTHS = 24;                       // a full cycle
const CC_PALETTE = ["#2a78d6", "#eb6834"];  // validated categorical slots 1 & 2

/** ["YYYY-MM", …] for the cycle ending in `year`, in order. */
function ccCycleMonths(year) {
  const out = [];
  let y = year - 2, m = 12;
  for (let i = 0; i < CC_MONTHS; i++) {
    out.push(`${y}-${String(m).padStart(2, "0")}`);
    m += 1;
    if (m > 12) { m = 1; y += 1; }
  }
  return out;
}

function ccCurrentCycle() {
  const now = new Date();
  let y = now.getFullYear();
  if (y % 2 !== 0) y += 1;
  else if (now.getMonth() >= 11) y += 2;
  return y;
}

/**
 * How many months of the current cycle the data actually covers.
 *
 * Counted rather than looked up, because the newest month is often not IN the
 * window. Every December the cycle rolls over while reporting still ends in
 * November, and an exact lookup misses — a fallback of "the whole cycle" would
 * then compare a cycle that has barely started against a finished one and
 * label it complete. Floors at 1 so the comparison is visibly empty instead.
 */
function ccElapsed(year, latestMonth) {
  const months = ccCycleMonths(year);
  const n = months.filter(m => m <= latestMonth).length;
  return Math.min(Math.max(n, 1), months.length);
}

const ccFmt$ = v => "$" + Math.round(v).toLocaleString("en-US");
const ccPct = v => `${v.toFixed(1)}%`;

// ── Composition (donor type / party) ────────────────────────────────────────

/** {type: total} over a cycle, from a {month: [{type,total}]} blob. */
function ccSumByType(byMonth, year) {
  const want = new Set(ccCycleMonths(year));
  const out = {};
  for (const [m, rows] of Object.entries(byMonth || {})) {
    if (!want.has(m)) continue;
    for (const r of rows || []) {
      // Merge the "(out of state)" variants — composition is about who gives,
      // not where they live; the trend chart already splits that out.
      const t = (r.type || "").replace(/ \(out of state\)$/, "");
      out[t] = (out[t] || 0) + (r.total || 0);
    }
  }
  return out;
}

/** Percentage composition, sorted by the past cycle's share. `sum` is year → {type: total}. */
function ccComposition(sum_, cycleA, cycleB) {
  const a = sum_(cycleA);
  const b = sum_(cycleB);
  const sum = o => Object.values(o).reduce((x, y) => x + y, 0) || 1;
  const [ta, tb] = [sum(a), sum(b)];
  const types = [...new Set([...Object.keys(a), ...Object.keys(b)])]
    .sort((x, y) => (b[y] || 0) / tb - (b[x] || 0) / tb);
  return {
    types,
    a: types.map(t => 100 * (a[t] || 0) / ta),
    b: types.map(t => 100 * (b[t] || 0) / tb),
    rawA: types.map(t => a[t] || 0),
    rawB: types.map(t => b[t] || 0),
  };
}

function ccRenderComposition(elId, sum_, cycleA, cycleB, elapsedNote) {
  const el = document.getElementById(elId);
  if (!el) return;
  const { types, a, b, rawA, rawB } = ccComposition(sum_, cycleA, cycleB);
  const inst = echarts.getInstanceByDom(el);
  if (inst) inst.dispose();
  const chart = echarts.init(el, null, { renderer: "svg" });
  chart.setOption({
    grid: ccCategoryGrid(30, 24),
    legend: { top: 0, data: [`${cycleA} cycle${elapsedNote}`, `${cycleB} cycle`] },
    tooltip: {
      trigger: "axis", axisPointer: { type: "shadow" },
      formatter: p => p.map((x, i) =>
        `${x.marker}${x.seriesName}: <b>${ccPct(x.value)}</b> ` +
        `(${ccFmt$(x.seriesIndex === 0 ? rawA[x.dataIndex] : rawB[x.dataIndex])})`).join("<br/>"),
    },
    xAxis: { type: "value", axisLabel: { formatter: "{value}%", color: "#718096" },
             splitLine: { lineStyle: { color: "#edf2f7" } } },
    yAxis: { type: "category", data: types, inverse: true,
             axisLabel: ccCategoryLabel(), axisLine: { lineStyle: { color: "#e2e8f0" } } },
    series: [
      { name: `${cycleA} cycle${elapsedNote}`, type: "bar", data: a,
        itemStyle: { color: CC_PALETTE[0], borderRadius: [0, 4, 4, 0] }, barGap: "10%" },
      { name: `${cycleB} cycle`, type: "bar", data: b,
        itemStyle: { color: CC_PALETTE[1], borderRadius: [0, 4, 4, 0] } },
    ],
  });
  chart.resize();
}

// ── Cash flow: where both cycles are cut, and the words above the chart ─────

/**
 * The last day the data covers: its newest filing, or its newest transaction
 * in a summary built before newest_filed_date existed.
 *
 * Not the visitor's today. From 2026-11-06 the scraper was down for five
 * weeks, and every day without filings counted as $0 raised.
 */
const ccDataThrough = () => summaryData.newest_filed_date || summaryData.date_range_end;

/**
 * Both cycles' totals through `day`, or that this cycle has nothing reported
 * yet, which is not the same as having raised $0.
 *
 * No percentage before February. Gifts can be reported 30 days late and the
 * past cycle's are all in, so an early one reads far too low: on December 31
 * the 2024 and 2026 cycles would each have read −63%. Once every gift was
 * reported, the figures for that same day were −10% and −6%.
 */
function ccCashCaption(host, { cycleA, cycleB, day, a, b, nothing }) {
  let headline = `${nothing} reported for the ${cycleA} cycle yet  ·  filings through ${ccShortDate(ccDataThrough())}`;
  if (a > 0) {
    const dayB = `${+day.slice(0, 4) - (cycleA - cycleB)}${day.slice(4)}`;
    const pct = b > 0 && day >= `${cycleA - 1}-02-01`
      ? ` (${a >= b ? "+" : "−"}${Math.abs(Math.round(100 * (a - b) / b))}%)` : "";
    headline = `Through ${ccShortDate(day)}: ${ccFmt$(a)}  ·  through ${ccShortDate(dayB)}: ${ccFmt$(b)}${pct}`;
  }
  ccCaption(host, [
    ["cc-headline", headline],
    // Recent gifts are still being reported; the past cycle's are all in.
    ["cmp-note", "Committees report gifts up to 30 days after receiving them (7 days in the last six weeks before an election), so the latest weeks of this cycle are still filling in."],
  ]);
}

// ── Cash flow, aligned by month-in-cycle ────────────────────────────────────

/** The last day of a "YYYY-MM" month: day 0 of the month after it. */
const ccMonthEnd = m => ccDay(new Date(+m.slice(0, 4), +m.slice(5), 0));

function ccCumulative(timeline, year, limit) {
  const months = ccCycleMonths(year);
  const by = {};
  for (const e of timeline || []) by[e.month] = (by[e.month] || 0) + (e.contributions || 0);
  let run = 0;
  return months.slice(0, limit).map(m => (run += by[m] || 0));
}

function ccRenderCashFlow(elId, timeline, cycleA, cycleB) {
  const el = document.getElementById(elId);
  if (!el) return;
  const inst = echarts.getInstanceByDom(el);
  if (inst) inst.dispose();
  const chart = echarts.init(el, null, { renderer: "svg" });

  // Whole months only: one still under way would be set against all of the
  // same month last cycle.
  const ends = ccCycleMonths(cycleA).map(ccMonthEnd).filter(d => d <= ccDataThrough());
  const whole = ends.length;
  const aCum = ccCumulative(timeline, cycleA, whole);            // this cycle so far
  const bCum = ccCumulative(timeline, cycleB, whole);            // same point last time
  const bFull = ccCumulative(timeline, cycleB, CC_MONTHS);       // where it ended

  const [a, b] = whole ? [aCum[whole - 1], bCum[whole - 1]] : [0, 0];
  ccCashCaption(el, { cycleA, cycleB, day: ends[whole - 1], a, b, nothing: "No full month of contributions" });

  const names = [`${cycleA} so far`, `${cycleB} same point`, `${cycleB} full cycle`];
  chart.setOption({
    grid: { left: 76, right: 24, top: 30, bottom: 36 },
    legend: { top: 0, data: a > 0 ? names : [names[2]] },
    tooltip: { trigger: "axis", valueFormatter: ccFmt$ },
    xAxis: {
      type: "category",
      data: Array.from({ length: CC_MONTHS }, (_, i) => `M${i + 1}`),
      axisLabel: { color: "#718096" }, axisLine: { lineStyle: { color: "#e2e8f0" } },
    },
    yAxis: {
      type: "value", splitLine: { lineStyle: { color: "#edf2f7" } },
      axisLabel: { color: "#718096",
        formatter: v => v >= 1e6 ? `$${(v / 1e6).toFixed(0)}M`
                            : v > 0 ? `$${Math.round(v / 1e3)}K` : "$0" },
    },
    series: [
      // Faded first so the like-for-like pair reads on top of it.
      { name: names[2], type: "line", data: bFull, smooth: false,
        lineStyle: { width: 2, color: CC_PALETTE[1], opacity: 0.28 },
        itemStyle: { color: CC_PALETTE[1], opacity: 0.28 }, symbol: "none" },
      { name: names[1], type: "line", data: bCum, smooth: false,
        lineStyle: { width: 2, color: CC_PALETTE[1] },
        itemStyle: { color: CC_PALETTE[1], borderColor: "#fff", borderWidth: 2 }, symbolSize: 8 },
      { name: names[0], type: "line", data: aCum, smooth: false,
        lineStyle: { width: 2, color: CC_PALETTE[0] },
        itemStyle: { color: CC_PALETTE[0], borderColor: "#fff", borderWidth: 2 }, symbolSize: 8 },
    ].slice(0, a > 0 ? 3 : 1),              // nothing yet: only the past cycle's line
  });
  chart.resize();
}

// ── Cash flow, to the day ───────────────────────────────────────────────────

const ccDailyRequests = new Map();

/** "YYYY-MM-DD" for a local Date — toISOString would shift it to UTC. */
const ccDay = d =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Every day of the cycle ending in `year`, Dec 1 through Nov 30. */
function ccCycleDays(year) {
  const out = [];
  for (const d = new Date(year - 2, 11, 1); d <= new Date(year, 10, 30); d.setDate(d.getDate() + 1)) {
    out.push(ccDay(d));
  }
  return out;
}

/**
 * {"YYYY-MM-DD": cash raised that day} for one cycle, from daily_contributions
 * (migration 039). null when the function is not there yet, so the caller can
 * fall back to the monthly chart instead of drawing zeros.
 */
function ccFetchDaily(year, filerIds) {
  const key = `${year}|${(filerIds || []).join(",")}`;
  if (!ccDailyRequests.has(key)) {
    ccDailyRequests.set(key, (async () => {
      try {
        const sb = await getSupabase();
        const { data, error } = await sb.rpc("daily_contributions", {
          p_start: `${year - 2}-12-01`, p_end: `${year}-11-30`,
          p_filer_ids: filerIds && filerIds.length ? filerIds : null,
        });
        if (error) throw error;
        const out = {};
        for (const r of data || []) out[r.d] = r.total || 0;
        return out;
      } catch (e) {
        console.warn("[cyclecompare] daily totals unavailable:", e.message || e);
        ccDailyRequests.delete(key);   // retry on the next pick
        return null;
      }
    })());
  }
  return ccDailyRequests.get(key);
}

/**
 * Cumulative raised in cycle B through the day that matches each of A's days.
 *
 * Days are matched by calendar date, not by day count: Oct 1, 2026 sets
 * against Oct 1, 2024. A leap day in B is counted from Mar 1 on, and string
 * comparison handles a Feb 29 in A with no partner in B.
 */
function ccCumulativeByDay(daily, daysA, shiftYears) {
  const daysB = Object.keys(daily).sort();
  const out = [];
  let i = 0, run = 0;
  for (const a of daysA) {
    const b = `${+a.slice(0, 4) - shiftYears}${a.slice(4)}`;
    while (i < daysB.length && daysB[i] <= b) run += daily[daysB[i++]];
    out.push(run);
  }
  return out;
}

/** Category-axis layout for the composition charts: long type names need
 *  178px on a wide screen; on a phone they are capped and truncated so the
 *  bars keep most of the width. app.js redraws on crossing the breakpoint. */
const ccPhone = () => typeof IS_MOBILE !== "undefined" && IS_MOBILE;
const ccCategoryGrid = (top, bottom) => ccPhone()
  ? { left: 4, right: 16, top, bottom, containLabel: true }
  : { left: 178, right: 40, top, bottom };
const ccCategoryLabel = () => ccPhone()
  ? { color: "#4a5568", width: 110, overflow: "truncate", fontSize: 11 }
  : { color: "#4a5568" };

/**
 * A caption above a comparison chart, as page text rather than drawn into the
 * chart: drawn text keeps the width it had when the chart was first drawn,
 * so after a rotation it ran off a phone screen.
 */
function ccCaption(host, lines) {
  let box = document.getElementById(`${host.id}-caption`);
  if (!box) {
    box = document.createElement("div");
    box.id = `${host.id}-caption`;
    box.className = "cc-caption";
    host.parentNode.insertBefore(box, host);
  }
  box.hidden = host.hidden;
  box.innerHTML = lines.map(([cls, text]) => `<p class="${cls}">${esc(text)}</p>`).join("");
}

const ccShortDate = (d, withYear = true) => {
  const [y, m, day] = d.split("-").map(Number);
  return new Date(y, m - 1, day).toLocaleDateString("en-US",
    withYear ? { month: "short", day: "numeric", year: "numeric" } : { month: "short", day: "numeric" });
};

function ccRenderCashFlowDaily(elId, dailyA, dailyB, cycleA, cycleB) {
  const el = document.getElementById(elId);
  if (!el) return;
  const inst = echarts.getInstanceByDom(el);
  if (inst) inst.dispose();
  const chart = echarts.init(el, null, { renderer: "svg" });

  const days = ccCycleDays(cycleA);
  const shift = cycleA - cycleB;
  const through = ccDataThrough();
  const cut = days.filter(d => d <= through).length;      // days of A covered; 0 before it begins

  const aAll = ccCumulativeByDay(dailyA, days, 0);
  const bAll = ccCumulativeByDay(dailyB, days, shift);
  const aCum = aAll.map((v, i) => i < cut ? v : null);
  const bCum = bAll.map((v, i) => i < cut ? v : null);

  // The headline: both cycles cut at the same calendar day.
  const [a, b] = cut ? [aAll[cut - 1], bAll[cut - 1]] : [0, 0];
  ccCashCaption(el, { cycleA, cycleB, day: through, a, b, nothing: "No contributions" });

  const names = [`${cycleA} so far`, `${cycleB} same day`, `${cycleB} full cycle`];
  chart.setOption({
    grid: { left: 76, right: 24, top: 30, bottom: 36 },
    legend: { top: 0, data: a > 0 ? names : [names[2]] },
    tooltip: {
      trigger: "axis",
      formatter: ps => {
        const d = days[ps[0].dataIndex];
        const dB = `${+d.slice(0, 4) - shift}${d.slice(4)}`;
        // This cycle first; the full-cycle line only past the cut, where it is
        // the one past-cycle figure left (before that it repeats "same day").
        const shown = ps.filter(p => p.value !== null && p.value !== undefined);
        const sameDay = shown.some(p => p.seriesName === names[1]);
        return [`${ccShortDate(d)} · ${ccShortDate(dB)}`].concat(shown
          .filter(p => !(sameDay && p.seriesName === names[2]))
          .sort((x, y) => names.indexOf(x.seriesName) - names.indexOf(y.seriesName))
          .map(p => `${p.marker}${p.seriesName}: <b>${ccFmt$(p.value)}</b>`)).join("<br/>");
      },
    },
    xAxis: {
      type: "category", data: days, boundaryGap: false,
      axisLabel: {
        color: "#718096",
        // Quarter starts only — 731 daily labels would be a smear — and half
        // years on a phone, where four a year still ran together.
        interval: (i, v) => v.endsWith("-01") && (ccPhone() ? [12, 6] : [12, 3, 6, 9]).includes(+v.slice(5, 7)),
        formatter: v => new Date(+v.slice(0, 4), +v.slice(5, 7) - 1, 1)
          .toLocaleDateString("en-US", { month: "short", year: "2-digit" }),
      },
      axisLine: { lineStyle: { color: "#e2e8f0" } },
      axisTick: { show: false },
    },
    yAxis: {
      type: "value", splitLine: { lineStyle: { color: "#edf2f7" } },
      axisLabel: { color: "#718096",
        formatter: v => v >= 1e6 ? `$${(v / 1e6).toFixed(0)}M`
                            : v > 0 ? `$${Math.round(v / 1e3)}K` : "$0" },
    },
    series: [
      // Faded first so the like-for-like pair reads on top of it.
      { name: names[2], type: "line", data: bAll, showSymbol: false,
        lineStyle: { width: 2, color: CC_PALETTE[1], opacity: 0.28 },
        itemStyle: { color: CC_PALETTE[1], opacity: 0.28 } },
      { name: names[1], type: "line", data: bCum, showSymbol: false,
        lineStyle: { width: 2, color: CC_PALETTE[1] }, itemStyle: { color: CC_PALETTE[1] } },
      { name: names[0], type: "line", data: aCum, showSymbol: false,
        lineStyle: { width: 2, color: CC_PALETTE[0] }, itemStyle: { color: CC_PALETTE[0] },
        // Mark where both lines stop, so the comparison point is explicit.
        markPoint: { symbol: "circle", symbolSize: 9, label: { show: false },
          itemStyle: { color: CC_PALETTE[0], borderColor: "#fff", borderWidth: 2 },
          data: [{ coord: [cut - 1, a] }] } },
    ].slice(0, a > 0 ? 3 : 1),              // nothing yet: only the past cycle's line
  });
  chart.resize();
}

let ccCashPick = 0;

/** Draw the to-the-day comparison, or the monthly one if daily totals are unavailable. */
async function ccDrawCash(cur, cycle) {
  const pick = ++ccCashPick;
  const ids = ccScope.filerIds;
  const [a, b] = await Promise.all([ccFetchDaily(cur, ids), ccFetchDaily(cycle, ids)]);
  if (pick !== ccCashPick) return;                         // a later pick wins
  if (a && b) ccRenderCashFlowDaily("cc-cash-chart", a, b, cur, cycle);
  else ccRenderCashFlow("cc-cash-chart", ccTimeline(), cur, cycle);
}

// ── Wiring ──────────────────────────────────────────────────────────────────

let ccWired = false;

/**
 * What the comparison charts are comparing.
 *
 *   statewide — every committee; all three charts
 *   filer     — one committee's own money; donor mix and fundraising only,
 *               since "who funds the parties" is not a question about one
 *               committee
 *   none      — several committees at once; fundraising only, as their
 *               combined total. A pair of composition bars cannot say which
 *               of them moved, but one total over time reads fine.
 *
 * filerIds is what the fundraising chart sums: null for every committee.
 */
let ccScope = { mode: "statewide", profile: null, profiles: [], filerIds: null };

const ccIdsOf = p => (p && p.filer_ids && p.filer_ids.length ? p.filer_ids : [p && p.filer_id])
  .filter(Boolean).map(String);

const ccByMonth = () => ccScope.mode === "filer"
  ? (ccScope.profile.by_contributor_type_by_month || {})
  : ((typeof byTypeDataGlobal !== "undefined" && byTypeDataGlobal || {}).by_month || {});

// Monthly fallback for the fundraising chart, while daily totals are missing.
const ccTimeline = () => ccScope.mode === "filer" ? (ccScope.profile.timeline || [])
  : ccScope.mode === "none" ? ccScope.profiles.flatMap(p => p.timeline || [])
  : (typeof timelineData !== "undefined" ? timelineData || [] : []);

/** Controls this scope supports, by control id. */
const CC_IN_SCOPE = {
  statewide: ["cc-donortype", "cc-party"],
  filer:     ["cc-donortype"],
  none:      [],
};

/**
 * Point the comparisons at a committee, several, or the whole state.
 *
 * Controls that fall out of scope snap back to Trend before hiding, so the
 * chart on screen is always the one the visible buttons describe. Controls
 * that stay in scope re-render, since the underlying numbers just changed.
 * The fundraising chart is redrawn by loadTimeline(), once its data is in.
 */
function ccSetScope(mode, profile, profiles) {
  const list = profiles || [];
  ccScope = {
    mode, profile: profile || null, profiles: list,
    filerIds: mode === "filer" ? ccIdsOf(profile)
      : mode === "none" ? [...new Set(list.flatMap(ccIdsOf))] : null,
  };
  ccApplyScope();
}

function ccApplyScope() {
  const allowed = CC_IN_SCOPE[ccScope.mode] || [];
  for (const id of ["cc-donortype", "cc-party"]) {
    const sel = document.getElementById(id);
    const bar = sel && sel.closest(".cc-bar");
    if (!bar) continue;
    const ok = allowed.includes(id);
    if (!ok) {
      const trend = bar.querySelector('button[data-v="trend"]');
      if (trend && !trend.classList.contains("active")) trend.click();
    } else if (!sel.hidden) {
      sel.dispatchEvent(new Event("change"));   // same cycle, new numbers
    }
    bar.hidden = !ok;
  }
}

function ccBuildControl(boxSel, id, onPick) {
  const box = document.querySelector(boxSel);
  if (!box || box.querySelector(`#${id}`)) return null;
  const cur = ccCurrentCycle();
  const opts = [cur - 2, cur - 4, cur - 6]
    .map(y => `<option value="${y}">vs ${y} cycle</option>`).join("");
  const bar = document.createElement("div");
  bar.className = "cc-bar";
  bar.innerHTML = `
    <div class="cmp-toggle" id="${id}-mode">
      <button data-v="trend" class="active">Trend</button>
      <button data-v="compare">Compare cycles</button>
    </div>
    <select id="${id}" class="cc-select" hidden>${opts}</select>`;
  const h2 = box.querySelector("h2");
  (h2 ? h2.parentNode : box).insertBefore(bar, h2 ? h2.nextSibling : box.firstChild);

  const sel = bar.querySelector(`#${id}`);
  bar.querySelector(`#${id}-mode`).addEventListener("click", e => {
    const b = e.target.closest("button[data-v]");
    if (!b) return;
    bar.querySelectorAll(`#${id}-mode button`).forEach(x => x.classList.toggle("active", x === b));
    const compare = b.dataset.v === "compare";
    sel.hidden = !compare;
    onPick(compare ? +sel.value : null);
  });
  sel.addEventListener("change", () => onPick(+sel.value));
  return sel;
}

/** The fundraising tile's only control: which past cycle to set against this one. */
function ccBuildCycleSelect(boxSel, id, onPick) {
  const box = document.querySelector(boxSel);
  if (!box || box.querySelector(`#${id}`)) return null;
  const cur = ccCurrentCycle();
  const bar = document.createElement("div");
  bar.className = "cc-bar";
  bar.innerHTML = `<select id="${id}" class="cc-select" aria-label="Compare with">${
    [cur - 2, cur - 4, cur - 6].map(y => `<option value="${y}">vs ${y} cycle</option>`).join("")}</select>`;
  const h2 = box.querySelector("h2");
  (h2 ? h2.parentNode : box).insertBefore(bar, h2 ? h2.nextSibling : box.firstChild);
  const sel = bar.querySelector(`#${id}`);
  sel.addEventListener("change", () => onPick(+sel.value));
  return sel;
}

let ccDrawFundraising = () => {};

function initCycleCompare() {
  // loadTimeline() runs on every filter change; the controls are built once.
  if (ccWired) return;
  ccWired = true;

  const cur = ccCurrentCycle();
  const latest = (timelineData || []).map(r => r.month).sort().pop() || "";
  const elapsed = ccElapsed(cur, latest);
  const note = ` (first ${elapsed} mo)`;

  /** Swap the trend chart for the comparison chart, or back. */
  const swap = (origId, hostId, cycle, draw) => {
    const orig = document.getElementById(origId);
    const host = document.getElementById(hostId);
    if (!host) return;
    host.hidden = !cycle;
    if (orig) orig.hidden = !!cycle;
    const caption = document.getElementById(`${hostId}-caption`);
    if (caption) caption.hidden = !cycle;
    if (cycle) draw();
    // A chart sized while display:none comes back 0×0, so re-measure on reveal.
    const shown = cycle ? host : orig;
    const inst = shown && echarts.getInstanceByDom(shown);
    if (inst) inst.resize();
  };

  ccBuildControl("#overview-donut-box", "cc-donortype", cycle => {
    swap("chart-contributor-type", "cc-donortype-chart", cycle, () =>
      ccRenderComposition("cc-donortype-chart",
        y => ccSumByType(ccByMonth(), y), cur, cycle, note));
    // That legend's dollar figures are all-time; they don't belong to a
    // two-cycle comparison and would be read as if they did.
    const tot = document.querySelector("#overview-donut-box .stacked-area-legend");
    if (tot) tot.hidden = !!cycle;
  });

  ccBuildControl("#party-fundraising-box", "cc-party", cycle =>
    swap("chart-party-fundraising", "cc-party-chart", cycle, () =>
      ccRenderParty("cc-party-chart", cur, cycle)));

  const cashSel = ccBuildCycleSelect("#overview-timeline-box", "cc-cash", cycle =>
    ccDrawCash(cur, cycle));
  ccDrawFundraising = () => cashSel && ccDrawCash(cur, +cashSel.value);

  // A scope set before the controls existed (a committee page opened first)
  // still has to hide the controls it does not support.
  ccApplyScope();
}

// ── Party composition ───────────────────────────────────────────────────────

// Party hue carries identity, the step within it carries the cycle. These are
// a shade darker than the trend chart's pastels: there the light step sits on
// top of its dark partner in a stack, here each bar stands alone on the page
// surface, so it has to clear 3:1 on its own. All four pass the validator.
const CC_PARTY_COLOR = {
  Democrat:   ["#1d4ed8", "#5b8ae0"],
  Republican: ["#b91c1c", "#d9694f"],
};

/**
 * Who gives to one party's committees, summed over a cycle.
 *
 * by_party_type is keyed by YEAR, not month, so a cycle is approximated as the
 * two calendar years it mostly covers (2025 + 2026 for the 2026 cycle). The
 * true window starts one month earlier; splitting a yearly figure across
 * months to recover that December would be inventing precision the source
 * doesn't have, and it cannot move a share-of-total read meaningfully.
 */
function ccPartySums(party, year) {
  const src = (window.partyTypeData && window.partyTypeData.by_year) || {};
  const out = {};
  for (const yr of [year - 1, year]) {
    for (const r of (src[String(yr)] || {})[party] || []) {
      const t = (r.type || "").replace(/ \(out of state\)$/, "");
      out[t] = (out[t] || 0) + (r.total || 0);
    }
  }
  return out;
}

/**
 * Both parties, both cycles, on one donor-type axis.
 *
 * Each bar is a share of *that party's* own total, so the question it answers
 * is "what does this party's money look like, and has the mix moved?" — not
 * which party raised more, which the trend chart already shows in dollars.
 */
function ccRenderParty(elId, cycleA, cycleB) {
  const el = document.getElementById(elId);
  if (!el) return;
  // Say plainly what the window is — the source is yearly, not monthly.
  ccCaption(el, [["cmp-note", "Share of each party's own total · cycle read as its two calendar years"]]);
  const parties = Object.keys(CC_PARTY_COLOR);
  const sums = {};
  for (const p of parties) for (const y of [cycleA, cycleB]) sums[`${p}|${y}`] = ccPartySums(p, y);

  const totals = {};
  for (const [k, o] of Object.entries(sums)) totals[k] = Object.values(o).reduce((a, b) => a + b, 0) || 1;
  const types = [...new Set(Object.values(sums).flatMap(Object.keys))]
    .sort((x, y) => (sums[`Democrat|${cycleB}`][y] || 0) - (sums[`Democrat|${cycleB}`][x] || 0));

  // Four bars per row need room; a fixed 300px box would crush them.
  el.style.height = Math.max(320, types.length * 62) + "px";
  const inst = echarts.getInstanceByDom(el);
  if (inst) inst.dispose();
  const chart = echarts.init(el, null, { renderer: "svg" });

  const series = [];
  for (const p of parties) {
    [cycleA, cycleB].forEach((yr, i) => {
      const k = `${p}|${yr}`;
      series.push({
        name: `${p.slice(0, 3)} ${yr}${i === 0 ? " so far" : ""}`,
        type: "bar",
        data: types.map(t => 100 * (sums[k][t] || 0) / totals[k]),
        itemStyle: { color: CC_PARTY_COLOR[p][i], borderRadius: [0, 4, 4, 0] },
      });
    });
  }

  chart.setOption({
    grid: ccCategoryGrid(ccPhone() ? 52 : 30, 24),
    legend: { top: 0, itemGap: 14 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" },
               valueFormatter: v => ccPct(v || 0) },
    xAxis: { type: "value", axisLabel: { formatter: "{value}%", color: "#718096" },
             splitLine: { lineStyle: { color: "#edf2f7" } } },
    yAxis: { type: "category", data: types, inverse: true,
             axisLabel: ccCategoryLabel(), axisLine: { lineStyle: { color: "#e2e8f0" } } },
    series,
  });
  chart.resize();
}
