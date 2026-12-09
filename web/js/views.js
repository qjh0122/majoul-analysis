/**
 * 所有 DOM 渲染：KPI、表格、复盘列表、段位刻度。
 *
 * 视图只负责把已经算好的数摆到页面上，统计口径都在 core.js。
 */

import { analyzedOnly, computeSegments, computeStats, danLabel, effTotals, fmt, mean, median, quantile, roomName, searchStableLevel, SMALL_SAMPLE, spearman, state } from "./core.js";

/* ------------------------------ 术语提示 ------------------------------ */

// 口径说明不占页面位置：标签旁挂一个 ?，桌面 hover、手机点击展开。
// 用事件委托绑在 document 上，所以后续 innerHTML 重建的所有视图都自动生效，
// 不用在每个 render* 里重新绑定（切换数据集会重建整棵 DOM）。
let tipsBound = false;

export function initTips() {
  if (tipsBound) return;
  tipsBound = true;
  document.addEventListener("click", (e) => {
    const mark = e.target.closest(".tip-mark");
    if (!mark) {
      document.querySelectorAll('.tip-mark[aria-expanded="true"]').forEach((m) => m.setAttribute("aria-expanded", "false"));
      return;
    }
    const open = mark.getAttribute("aria-expanded") === "true";
    document.querySelectorAll('.tip-mark[aria-expanded="true"]').forEach((m) => m.setAttribute("aria-expanded", "false"));
    mark.setAttribute("aria-expanded", open ? "false" : "true");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll('.tip-mark[aria-expanded="true"]').forEach((m) => m.setAttribute("aria-expanded", "false"));
    }
  });

  // 手机上浮层比 ? 宽得多，固定向左或向右都会溢出：按问号在视口里的位置选边。
  // 桌面交给 CSS :hover 定位，不需要 JS 介入。
  document.addEventListener("mouseover", (e) => {
    const mark = e.target.closest?.(".tip-mark");
    if (mark) placeTip(mark);
  });
  document.addEventListener("click", (e) => {
    const mark = e.target.closest?.(".tip-mark");
    if (mark) placeTip(mark);
  });
}

function placeTip(mark) {
  const body = mark.nextElementSibling;
  if (!body || !body.classList.contains("tip-body")) return;
  const r = mark.getBoundingClientRect();
  // 竖排布局里数值在标签正下方，浮层无论上下都会盖住本项。
  // 改成放到问号右侧「一整个列宽之外」：桌面用固定 300px 偏移，
  // 手机空间不够时退回贴视口左边缘。
  const w = Math.min(290, window.innerWidth * 0.82);
  if (r.right + 300 + w <= window.innerWidth - 8) {
    body.style.left = "300px";
    body.style.right = "auto";
  } else if (r.left - w >= 8) {
    body.style.left = "auto";
    body.style.right = "0";
  } else {
    body.style.left = `${8 - r.left}px`;
    body.style.right = "auto";
  }
}

// text 允许简单 HTML（<b>/<code>），因为口径里有要强调的英文列名与「不等于」。
export function tip(label, text, cls = "") {
  return `<span class="tip ${cls}"><span>${label}</span>` +
    `<button class="tip-mark" type="button" aria-label="查看${label}的口径说明" aria-expanded="false">?</button>` +
    `<span class="tip-body">${text}</span></span>`;
}

// 统计项共用的渲染器：标签（可带 tip）、数值、分子/分母副文本
export function effItem([label, value, sub, cls, note]) {
  return `<div class="sum-item">` +
    `<span>${note ? tip(label, note) : label}</span>` +
    `<b class="${cls || ""}">${value}</b>` +
    (sub ? `<em class="eff-sub">${sub}</em>` : "") +
    `</div>`;
}

export function renderKpis(rows) {
  const s = computeStats(rows);
  const analyzed = analyzedOnly(rows);
  const rated = analyzed.map((g) => g.rating).filter((v) => v !== null);
  const times = rows.map((g) => g.startTime).filter(Boolean).sort();
  const span = times.length ? `${times[0].slice(0, 7)} → ${times[times.length - 1].slice(0, 7)}` : "";

  const cards = [
    {
      label: "对局数",
      value: fmt.int(s.n),
      unit: "局",
      foot: `已分析 ${s.analyzedCount} 局${span ? ` · ${span}` : ""}`,
    },
    {
      label: "平均顺位",
      value: fmt.num(s.avgRank, 3),
      unit: "",
      tip: "所有对局位次的算术平均。四麻随机基准 2.5；东场与半庄点棒结构不同，混算仅供参考。",
      // 1 局也能算出 3.000，但「落后于随机基准」是关于水平的结论，样本不够就不该下
      foot:
        s.avgRank === null
          ? "无数据"
          : s.n < SMALL_SAMPLE
            ? `样本少（${s.n} 局），暂不比较`
            : s.avgRank < 2.5
              ? "优于随机基准 2.5"
              : "落后于随机基准 2.5",
    },
    { label: "一位率", value: fmt.pct(s.firstRate), unit: "", foot: `二位率 ${fmt.pct(s.secondRate)}` },
    {
      label: "四位率",
      value: fmt.pct(s.fourthRate),
      unit: "",
      foot: "四麻基准 25%，越低越好",
    },
    {
      label: "Rating 中位数",
      value: fmt.num(s.medianRating, 1),
      unit: "",
      foot:
        `均值 ${fmt.num(s.meanRating, 1)} · σ ${fmt.num(s.ratingSd, 1)}` +
        (rated.length ? ` · ${fmt.num(Math.min(...rated), 1)}–${fmt.num(Math.max(...rated), 1)}` : ""),
    },
    {
      label: "加权一致率",
      tip: "Σmatches ÷ Σtotal，按每局决策数加权。简单平均会让决策少的小局与大局等权，所以主口径用加权。",
      value: fmt.pct(s.weightedMr),
      unit: "",
      foot: `简单均值 ${fmt.pct(s.simpleMr)}`,
    },
  ];

  document.getElementById("kpiGrid").innerHTML = cards
    .map(
      (c) => `
      <div class="kpi">
        <div class="kpi-label">${c.tip ? tip(c.label, c.tip) : c.label}</div>
        <div class="kpi-value ${c.cls || ""}">${c.value}${c.unit ? `<small>${c.unit}</small>` : ""}</div>
        <div class="kpi-foot">${c.foot}</div>
      </div>`
    )
    .join("");
}

/* ------------------------------ 渲染：最近对局 ------------------------------ */

export function renderRecent(rows) {
  const list = rows.slice(0, 10);
  const host = document.getElementById("recentList");
  document.getElementById("recentHint").textContent = `最近 ${list.length} 局`;

  if (!list.length) {
    host.innerHTML = `<div class="empty">当前筛选条件下没有对局</div>`;
    return;
  }

  host.innerHTML = list
    .map((g) => {
      const rating = g.rating === null ? "未分析" : fmt.num(g.rating, 1);
      const mr = g.matchRate === null ? "-" : fmt.pct(g.matchRate);
      const scoreCls = (g.scoreDelta || 0) >= 0 ? "pos" : "neg";
      return `
        <div class="recent-row">
          <span class="dim">${fmt.date(g.startTime)}</span>
          <span>${roomName(g)}</span>
          <span><i class="rank-tag rank-${g.rank}">${g.rank}</i></span>
          <span class="${scoreCls}">${fmt.signed(g.scoreDelta)}</span>
          <span>${rating}</span>
          <span class="dim">${mr}</span>
          <span>${[
            g.reportUrl ? `<a href="${g.reportUrl}" target="_blank" rel="noreferrer">报告</a>` : "",
            g.paipuUrl ? `<a href="${g.paipuUrl}" target="_blank" rel="noreferrer">牌谱</a>` : "",
          ]
            .filter(Boolean)
            .join(" · ")}</span>
        </div>`;
    })
    .join("");
}

/* ------------------------------ 图表通用 ------------------------------ */

// 这一张固定吃全量，与其它卡片不同。它和筛选结果同屏时，光靠页脚一行小字
// 说明不了「为什么这里还是全量局数」，所以把范围写在卡片最上面：
// 有筛选时同时给出两个数，读者一眼能看出差在哪。
export function renderSelfcheck(insights, filtered = []) {
  const host = document.getElementById("selfcheck");
  if (!host) return;

  const sc = insights?.selfcheck;
  if (!sc || sc.error) {
    host.innerHTML = `<p class="sc-note">${sc?.error || "无自查数据"}</p>`;
    return;
  }

  const grade = sc.grade || "";
  const warn = grade.includes("疑似") || grade.includes("置信");
  const mid = grade.includes("异常") || grade.includes("不明");
  const cls = warn ? "is-warn" : mid ? "is-mid" : "";

  const cp = sc.changepoint || {};
  const varDim = (sc.dims || []).find((d) => d.key === "dim3");
  const varP = varDim?.p;
  const varRatio = varDim?.detail?.var_ratio;

  const rows = [
    ["样本", `${sc.n} 局`],
    ["全局一致率", `${fmt.num(sc.meanMr, 1)}%`],
    ["变点位置", cp.time ? fmt.day(cp.time) : "未检出"],
    ["变点前后", cp.nBefore ? `${cp.nBefore} → ${cp.nAfter} 局` : "-"],
    ["一致率变化", cp.delta === null || cp.delta === undefined ? "-" : `${cp.delta >= 0 ? "+" : ""}${fmt.num(cp.delta, 1)} pp`],
    ["变点显著性", cp.p === null || cp.p === undefined ? "-" : `p = ${cp.p < 0.001 ? "<0.001" : fmt.num(cp.p, 3)}`],
    ["方差比（前/后）", varRatio === undefined || varRatio === null ? "-" : fmt.num(varRatio, 2)],
    ["方差检验", varP === undefined || varP === null ? "-" : `p = ${varP < 0.001 ? "<0.001" : fmt.num(varP, 3)}`],
  ];

  const dimRows = (sc.dims || [])
    .map((d) => {
      const pTxt = d.insufficient ? "样本不足" : d.p === null ? "-" : d.p < 0.001 ? "<0.001" : d.p.toFixed(3);
      return `<div class="sc-row"><span>${d.label}</span><b>${pTxt}</b></div>`;
    })
    .join("");

  const all = sc.n;
  const shown = Array.isArray(filtered) ? filtered.length : all;
  const scope = shown !== all
    ? `当前筛选 <b>${shown}</b> 局 · 本卡仍用全部 <b>${all}</b> 局`
    : `固定用全部 <b>${all}</b> 局 · 不随上方筛选变化`;

  host.innerHTML = `
    <div class="sc-scope">${scope}</div>
    <div class="sc-verdict ${cls}">
      <span>${grade}</span>
      <em>方差门控</em>
    </div>
    <p class="sc-desc">${sc.description || ""}</p>
    <div class="sc-rows">
      ${rows.map(([k, v]) => `<div class="sc-row"><span>${k}</span><b>${v}</b></div>`).join("")}
    </div>
    <div class="sc-rows">${dimRows}</div>
  `;
}

/* ------------------------------ 牌效率 ------------------------------ */

// 指标来自 Mortal 报告 JSON 里的事件流（见 majoul/reports.py），与 Rating 同源。
// 和了点 / 铳点取的是结算 deltas，因此含本场费与立直棒——不是纯打点，图注里要说清楚。
/* ------------------------------ 段位基准对照 ------------------------------ */

// 牌谱屋 DATA 页的段位是「按单一房间 + 南场」统计的，所以这里也先按主战房间
// 收窄，再拿最近一个段位去对照。混房间比出来的差值没有意义。

export function renderBaseline(rows) {
  const card = document.getElementById("baselineCard");
  const tbody = document.getElementById("baselineBody");
  const hint = document.getElementById("baselineHint");
  const note = document.getElementById("baselineNote");
  if (!card || !tbody) return;

  const baseline = state.dataset?.baseline;
  if (!baseline?.rooms) {
    card.hidden = true;
    return;
  }

  const tally = new Map();
  rows.forEach((g) => tally.set(g.room, (tally.get(g.room) || 0) + 1));
  const room = [...tally.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
  const dan = rows.find((g) => g.dan)?.dan;
  const b = room && dan ? baseline.rooms[room]?.[dan] : null;
  if (!b) {
    card.hidden = true;
    return;
  }

  const mine = rows.filter((g) => g.room === room);
  const t = effTotals(mine);
  const s = computeStats(mine);
  const comparable = t.kyoku >= 100;
  if (!t.kyoku || !s.n) {
    card.hidden = true;
    return;
  }
  card.hidden = false;

  const pct = (v) => (v === null || v === undefined ? "-" : `${(v * 100).toFixed(1)}%`);
  const defs = [
    ["平均顺位", s.avgRank, b.avgRank, "lower", 3],
    ["一位率", s.counts[0] / s.n, b.firstRate, "higher", 1],
    ["四位率", s.counts[3] / s.n, b.fourthRate, "lower", 1],
    ["和了率", t.agari / t.kyoku, b.winRate, "higher", 1],
    ["放铳率", t.houjuu / t.kyoku, b.dealInRate, "lower", 1],
    ["副露率", t.furoHands / t.kyoku, b.callRate, "none", 1],
    ["立直率", t.reach / t.kyoku, b.riichiRate, "none", 1],
    ["自摸率", t.agari ? t.tsumo / t.agari : null, b.tsumoRate, "higher", 1],
    ["流局率", t.ryukyoku / t.kyoku, b.exhaustiveRate, "none", 1],
  ];

  tbody.innerHTML = defs
    .map(([label, a, z, dir, digits]) => {
      if (a === null || a === undefined || z === null || z === undefined) {
        return `<tr><td>${label}</td><td>-</td><td>-</td><td>-</td></tr>`;
      }
      const diff = a - z;
      const isRank = digits === 3;
      let cls = "flat";
      // 不足 100 小局时只列数不判好坏：9 小局就把一位率差出 24pp，
      // 红绿一上色，读者先看到的是结论，再看到下面那句「差值不可比」
      if (comparable && dir !== "none" && Math.abs(diff) > 1e-9) {
        cls = (dir === "lower" ? diff < 0 : diff > 0) ? "better" : "worse";
      }
      const show = (v) => (isRank ? Number(v).toFixed(3) : pct(v));
      const delta = isRank
        ? `${diff >= 0 ? "+" : ""}${diff.toFixed(3)}`
        : `${diff >= 0 ? "+" : ""}${(diff * 100).toFixed(1)}pp`;
      return `<tr><td>${label}</td><td>${show(a)}</td><td>${show(z)}</td><td class="${cls}">${delta}</td></tr>`;
    })
    .join("");

  if (hint) hint.textContent = `${state.rooms[room] || room} · ${dan}`;
  if (note) {
    // 基准来源、为什么只取单一房间、样本量级的警告都在标题的 ? 里
    note.textContent =
      `本人 ${t.kyoku} 局 · 基准 ${fmt.int(b.matches || 0)} 局` +
      `（${(baseline.fetchedAt || "").slice(0, 10)} 抓取）` +
      // 12 小局就能把一位率差出 20pp，差值那列的红绿会被当成结论
      (t.kyoku < 100 ? ` · 样本少，差值不可比` : "");
  }
}

// 牌效率与段位基准必须共用同一套计数，否则同一指标在两张卡里会有两个值。
// 细分指标（立直 / 和铳 / 副露）也挂在这张卡上，而不是单独一页：它们回答的是
// 同一个问题「哪一环弱」，拆成两个导航项只会让两页各装一半、都显得空。

export function renderStats(rows) {
  const host = document.getElementById("statPanels");
  const tabs = document.getElementById("statTabs");
  const hint = document.getElementById("efficiencyHint");
  if (!host) return;

  const t = effTotals(rows);
  if (!t.games) {
    // 三种情况必须分开说：筛选后没对局、这批对局没有牌效率、整体就没跑过 reports。
    // 混成一句「缺少 mortal_stats.csv」，在只是筛空了的时候会让人去重跑一遍回填。
    const datasetHasStats = state.games.some((g) => g.kyoku > 0);
    host.innerHTML = !rows.length
      ? `<div class="empty">当前筛选条件下没有对局</div>`
      : datasetHasStats
        ? `<div class="empty">当前筛选的 ${rows.length} 局没有牌效率数据。放宽筛选，或对这批对局运行 python -m majoul reports 回填。</div>`
        : `<div class="empty">缺少 mortal_stats.csv。运行 python -m majoul reports 可从已有报告回填，不消耗代解额度。</div>`;
    if (tabs) tabs.innerHTML = "";
    if (hint) hint.textContent = "";
    return;
  }

  const { kyoku, agari, houjuu, tsumo, reach, furo, furoHands, ryukyoku, winPts, dealPts, scorePts } = t;
  const rate = (part, whole) => (whole ? (part / whole) * 100 : null);
  const pct = (a, b) => fmt.pct(b ? (a / b) * 100 : null);
  if (hint) hint.textContent = `${t.games} 场 · ${kyoku} 局`;

  const groups = {
    base: {
      label: "基础",
      sections: [
        {
          title: "频率 · 分母为本人经历的小局",
          columns: 6,
          items: [
            ["和了率", fmt.pct(rate(agari, kyoku)), `${agari} / ${kyoku} 局`, "", "本人和牌的小局 ÷ 经历的小局（含流局）。"],
            ["放铳率", fmt.pct(rate(houjuu, kyoku)), `${houjuu} / ${kyoku} 局`, "", "本人放铳的小局 ÷ 经历的小局。和了率 + 放铳率 + 流局率 + 他家和了 = 100%。"],
            ["自摸率", fmt.pct(rate(tsumo, agari)), `${tsumo} / ${agari} 次和了`, "", "<b>分母是和了次数</b>，不是局数：一局可能和两次（连庄续局）。"],
            ["立直率", fmt.pct(rate(reach, kyoku)), `${reach} 次`, "", "立直成立（reach_accepted）的小局 ÷ 经历的小局。"],
            ["副露率", fmt.pct(rate(furoHands, kyoku)), `${furoHands} 局鸣牌 · ${furo} 次`, "", "数<b>有鸣牌的局</b>，不是鸣牌次数——一局鸣两三次按次数算会出现 &gt;100% 的「率」。只数吃、碰、明杠、加杠；暗杠仍算门清。"],
            ["流局率", fmt.pct(rate(ryukyoku, kyoku)), `${ryukyoku} 局流局`, "", "荒牌流局的小局 ÷ 经历的小局。中途流局（四风连打等）也计入。"],
          ],
        },
        {
          title: "点数 · 结算差值与每局均值",
          columns: 3,
          items: [
            ["平均和了点", fmt.int(agari ? Math.round(winPts / agari) : null), "含本场 / 立直棒", "", "取结算点差，<b>含本场费与立直供托</b>，比纯打点略高。"],
            ["平均铳点", fmt.signed(houjuu ? Math.round(dealPts / houjuu) : null), "含本场 / 立直棒", "neg", "取结算点差，含本场费与放铳时交出的立直棒。"],
            ["平打", fmt.signed(kyoku ? Math.round(scorePts / kyoku) : null), "点数收支 / 局", "", "Σ点数收支 ÷ 局数，表示每局平均点数变化。<b>与段位分无关</b>——段位战只看顺位，点数不结转。"],
          ],
        },
      ],
    },
    riichi: {
      label: "立直",
      note: "分母 = 本人立直成立的小局（巡目、收支除外）",
      sections: [
        {
          columns: 4,
          items: [
            ["立直后和牌", pct(t.reachAgari, t.reach), `${t.reachAgari} / ${t.reach} 局`, "", "立直成立的小局里最终和牌的比例，牌谱屋叫「立直和了」。"],
            ["里宝率", pct(t.uraHit, t.uraWin), `${t.uraHit} / ${t.uraWin} 局`, "", "立直和了时，里宝指示牌对应的宝牌出现在和牌牌型里的比例。<b>分母只含能判定里宝的局</b>；荣和会把放铳张补进牌型。"],
            ["立直后放铳", pct(t.reachHoujuu, t.reach), `${t.reachHoujuu} / ${t.reach} 局`, "neg", "立直后放铳的小局 ÷ 立直小局。包含立直宣言瞬间被 ron 的情况。"],
            ["立直流局", pct(t.reachRyukyoku, t.reach), `${t.reachRyukyoku} / ${t.reach} 局`, "", "立直后荒牌流局的小局 ÷ 立直小局。立棒留场，不返还。"],
            ["先制率", pct(t.reachFirst, t.reach), `${t.reachFirst} / ${t.reach} 局`, "", "本人立直时场上<b>无人已立直</b>的比例。先制能压制对手，追立则要防被反击。"],
            ["追立率", pct(t.reachChase, t.reach), `${t.reachChase} / ${t.reach} 局`, "", "本人立直时场上已有人立直的比例。与先制率互补。"],
            ["立直巡目", fmt.num(t.reach ? t.reachJunme / t.reach : null, 1), "巡", "", "立直成立时的本人摸牌次数。数值越小越早。"],
            ["和了巡目", fmt.num(t.agari ? t.agariJunme / t.agari : null, 1), "巡", "", "和牌时的本人摸牌次数。"],
            ["立直收支", fmt.signed(Math.round((t.reachIncome - t.reachExpense - t.reach * 1000) / Math.max(1, t.kyoku))), "点 / 局", "", "立直和牌收入 − 立直放铳支出 − 立直棒 1000×次数，再除以本人经历的小局数。含供托。"],
          ],
        },
      ],
    },
    states: {
      label: "和铳",
      note: "分母 = 和了 / 放铳次数",
      sections: [
        {
          columns: 3,
          items: [
            ["和牌时立直", pct(t.agariReach, t.agari), `${t.agariReach} / ${t.agari} 次`, "", "和牌的局里，本人当时处于立直状态的比例。"],
            ["和牌时副露", pct(t.agariFuro, t.agari), `${t.agariFuro} / ${t.agari} 次`, "", "和牌的局里，本人已经副露的比例。与「和牌时立直」互斥。"],
            ["放铳时立直", pct(t.houjuuReach, t.houjuu), `${t.houjuuReach} / ${t.houjuu} 次`, "", "放铳的局里，本人当时已立直的比例。"],
            ["放铳时副露", pct(t.houjuuFuro, t.houjuu), `${t.houjuuFuro} / ${t.houjuu} 次`, "", "放铳的局里，本人当时已副露的比例。"],
            ["放铳至立直家", pct(t.houjuuToReach, t.houjuu), `${t.houjuuToReach} / ${t.houjuu} 次`, "", "放铳给立直家的比例——通常损失更大（含供托与里宝）。"],
            ["放铳至副露家", pct(t.houjuuToFuro, t.houjuu), `${t.houjuuToFuro} / ${t.houjuu} 次`, "", "放铳给已副露家的比例。"],
          ],
        },
      ],
    },
    furo: {
      label: "副露后",
      note: "分母 = 本人有副露的小局",
      sections: [
        {
          columns: 3,
          items: [
            ["副露后和牌", pct(t.furoAgari, t.furoHands), `${t.furoAgari} / ${t.furoHands} 局`, "", "本人副露过的局里最终和牌的比例。"],
            ["副露后放铳", pct(t.furoHoujuu, t.furoHands), `${t.furoHoujuu} / ${t.furoHands} 局`, "neg", "本人副露过的局里最终放铳的比例。副露后防守变难，这项用来看代价。"],
            ["副露后流局", pct(t.furoRyukyoku, t.furoHands), `${t.furoRyukyoku} / ${t.furoHands} 局`, "", "本人副露过的局里流局的比例。"],
            ["被炸次数", fmt.int(t.bombed), "次", "", "被别人自摸且失点 ≥ 8000 的次数，牌谱屋口径的「被炸」。"],
            ["平均被炸点", fmt.int(t.bombed ? Math.round(t.bombedPts / t.bombed) : null), "点", "neg", "被炸时的平均失点。"],
          ],
        },
      ],
    },
  };

  const key = groups[state.statTab] ? state.statTab : "base";
  const g = groups[key];

  if (tabs) {
    tabs.innerHTML = Object.entries(groups)
      .map(([k, v]) => `<button class="sub-tab ${k === key ? "is-active" : ""}" data-tab="${k}">${v.label}</button>`)
      .join("");
  }

  // 6 列是基础页的默认栅格，其余按 items 数量收窄，避免 3 项摊在 6 列里
  const gridClass = (n) => (n === 6 ? "eff-grid" : `eff-grid eff-grid--${n}`);

  // 页签的主分母：不到 10 时，那几个「100.0%」其实就是 3/3，光看百分号读不出来
  const mainDenom = { base: kyoku, riichi: reach, states: agari, furo: furoHands }[key] || 0;
  const denomNote =
    mainDenom > 0 && mainDenom < 10 ? `分母仅 ${mainDenom}，比例仅供参考` : "";
  const noteText = [g.note, denomNote].filter(Boolean).join(" · ");

  host.innerHTML =
    (noteText ? `<div class="detail-note">${noteText}</div>` : "") +
    g.sections
      .map(
        (sec) =>
          (sec.title ? `<div class="eff-group-label">${sec.title}</div>` : "") +
          `<div class="${gridClass(sec.columns)}">${sec.items.map(effItem).join("")}</div>`
      )
      .join("");
}


/* ------------------------------ 过程 × 结果：四象限 ------------------------------ */

// 用四象限而不是散点：要读的是每格的平均顺位，散点云只会让人去追单个离群点。
// 分割线取当前筛选样本的中位数，所以它随筛选变化——图注里必须写出实际取值。

// 门槛 40 局：每格约 10 局。20 局时每格只剩 3–9 局，一格里「一位 75%」其实是 3/4，
// 却会被当成结论；而门控的注释说的正是「每组只剩几局就不该画」。
const QUAD_MIN_GAMES = 40;

export function renderProcessOutcome(rows) {
  const host = document.getElementById("quadMatrix");
  const hint = document.getElementById("quadHint");
  const note = document.getElementById("quadNote");
  if (!host) return;

  const withStats = rows.filter((g) => g.kyoku > 0 && g.rank >= 1 && g.rank <= 4);
  if (withStats.length < QUAD_MIN_GAMES) {
    host.innerHTML = `<div class="empty" style="grid-column:1/-1">样本不足（${withStats.length} 局，至少需要 ${QUAD_MIN_GAMES} 局）</div>`;
    if (hint) hint.textContent = "";
    // 三种下一步不一样：筛空了应该是放宽条件，缺牌效率应该回填，样本薄是等更多局
    if (note) {
      note.textContent = !rows.length
        ? "当前筛选条件下没有对局；放宽时间或房间再看。"
        : rows.some((g) => g.kyoku > 0)
          ? `当前筛选下只有 ${withStats.length} 局。按中位数四分后每格不足 10 局，一格里「一位 75%」可能只是 3/4，画出来是误导；放宽月份或房间再看。`
          : "牌效率来自报告 JSON，缺数据时先运行 python -m majoul reports 回填，不消耗代解额度。";
    }
    return;
  }

  const ar = (g) => (g.agari / g.kyoku) * 100;
  const hr = (g) => (g.houjuu / g.kyoku) * 100;
  const cutA = median(withStats.map(ar));
  const cutH = median(withStats.map(hr));

  const defs = [
    { name: "低和了 × 高放铳", test: (a, h) => a < cutA && h >= cutH },
    { name: "高和了 × 高放铳", test: (a, h) => a >= cutA && h >= cutH },
    { name: "低和了 × 低放铳", test: (a, h) => a < cutA && h < cutH },
    { name: "高和了 × 低放铳", test: (a, h) => a >= cutA && h < cutH },
  ];

  const cells = defs.map((d) => {
    const gs = withStats.filter((g) => d.test(ar(g), hr(g)));
    return {
      name: d.name,
      n: gs.length,
      avgRank: gs.length ? mean(gs.map((g) => g.rank)) : null,
      first: gs.length ? (gs.filter((g) => g.rank === 1).length / gs.length) * 100 : null,
      fourth: gs.length ? (gs.filter((g) => g.rank === 4).length / gs.length) * 100 : null,
    };
  });

  // 色阶按顺位排：0 档最深（最好），3 档最浅（最差）
  const order = [...cells].filter((c) => c.n).sort((a, b) => a.avgRank - b.avgRank);
  const levelOf = (c) => {
    const i = order.indexOf(c);
    return i < 0 ? 3 : i;
  };

  const cellHtml = (c) =>
    c.n
      ? `<div class="quad-cell lv${levelOf(c)}">
          <b>${c.avgRank.toFixed(2)}</b>
          <i>平均顺位</i>
          <em>${c.n} 局 · 一位 ${c.first.toFixed(1)}% · 四位 ${c.fourth.toFixed(1)}%</em>
        </div>`
      : `<div class="quad-cell lv3"><b>—</b><i>无样本</i><em>0 局</em></div>`;

  host.innerHTML = `
    <div class="quad-axis top"></div>
    <div class="quad-axis top">低和了 &lt; ${cutA.toFixed(1)}%</div>
    <div class="quad-axis top">高和了 ≥ ${cutA.toFixed(1)}%</div>
    <div class="quad-axis">高放铳<br>≥ ${cutH.toFixed(1)}%</div>${cellHtml(cells[0])}${cellHtml(cells[1])}
    <div class="quad-axis">低放铳<br>&lt; ${cutH.toFixed(1)}%</div>${cellHtml(cells[2])}${cellHtml(cells[3])}
  `;

  const rhoA = spearman(withStats.map(ar), withStats.map((g) => g.rank));
  const rhoH = spearman(withStats.map(hr), withStats.map((g) => g.rank));
  // 对照组必须现算：写成常数会和右图算出的 ρ 对不上，而这两张图是并排给人比着看的
  const scored = withStats.filter((g) => g.rating !== null);
  const rhoR = scored.length > 2 ? spearman(scored.map((g) => g.rating), scored.map((g) => g.rank)) : null;
  const span = order.length >= 2 ? order[order.length - 1].avgRank - order[0].avgRank : 0;

  if (hint) hint.textContent = `${withStats.length} 局`;
  if (note) {
    // 分割线取中位数、ρ 与顺位的关系写在标题的 ? 里，这里只给三个数
    const rhoTxt = (v) => (v === null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(3)}`);
    note.textContent =
      `ρ 和了 ${rhoTxt(rhoA)} · 放铳 ${rhoTxt(rhoH)} · Rating ${rhoTxt(rhoR)}` +
      ` · 好坏两格差 ${span.toFixed(2)} 位`;
  }
}

/* ------------------------------ 过程与结果背离 ------------------------------ */

// 背离比"评分异常"更值得回看：评分异常的局往往只是波动，而背离局是
// 「决策对、结果错」或「决策错、结果对」，正好是复盘收益最高的样本。

export function renderDivergence(rows) {
  const hosts = {
    good: document.getElementById("divergeGoodList"),
    bad: document.getElementById("divergeBadList"),
  };
  if (!hosts.good || !hosts.bad) return;

  const hintGood = document.getElementById("divergeGoodHint");
  const hintBad = document.getElementById("divergeBadHint");
  const note = document.getElementById("divergeNote");

  const scored = rows.filter((g) => g.rating !== null && g.rank >= 1 && g.rank <= 4);
  if (scored.length < 20) {
    hosts.good.innerHTML = `<div class="empty">样本不足 20 局</div>`;
    hosts.bad.innerHTML = `<div class="empty">样本不足 20 局</div>`;
    if (hintGood) hintGood.textContent = "";
    if (hintBad) hintBad.textContent = "";
    if (note) note.textContent = "背离要用分位数切「高评分」和「低评分」，样本太少时两边边界会挤在一起，列出来的局不可信。";
    return;
  }

  const ratings = scored.map((g) => g.rating);
  const p75 = quantile(ratings, 0.75);
  const p25 = quantile(ratings, 0.25);

  // 排序按放铳率：同样是高评分四位，「铳得多」的局比「单纯没和到」更值得先看
  const rate = (g, k) => (g.kyoku ? g[k] / g.kyoku : 0);
  const good = scored
    .filter((g) => g.rating >= p75 && g.rank === 4)
    .sort((a, b) => rate(b, "houjuu") - rate(a, "houjuu"));
  const bad = scored
    .filter((g) => g.rating <= p25 && g.rank === 1)
    .sort((a, b) => rate(a, "houjuu") - rate(b, "houjuu"));

  const renderList = (list, cap) =>
    list.length
      ? list
          .slice(0, cap)
          .map(
            (g) => `<div class="anomaly-row">
              <span>${fmt.day(g.startTime)} · ${roomName(g)} · ${g.rank}位</span>
              <b class="${g.rank === 1 ? "pos" : "neg"}">${fmt.num(g.rating, 1)}</b>
              <span class="hint">和 ${g.agari ?? "-"}/${g.kyoku ?? "-"} · 铳 ${g.houjuu ?? "-"} · ${fmt.signed(g.scoreDelta)}</span>
            </div>`
          )
          .join("")
      : `<div class="empty">当前筛选下没有这类对局</div>`;

  hosts.good.innerHTML = renderList(good, 8);
  hosts.bad.innerHTML = renderList(bad, 8);

  const total = good.length + bad.length;
  if (hintGood) hintGood.textContent = `${good.length} 局 · Rating ≥ ${p75.toFixed(1)}`;
  if (hintBad) hintBad.textContent = `${bad.length} 局 · Rating ≤ ${p25.toFixed(1)}`;

  if (!note) return;
  if (!good.length) {
    note.textContent =
      `背离 ${total} 局（${((total / scored.length) * 100).toFixed(1)}%）· 无高评分四位局`;
    return;
  }

  const sum = (list, k) => list.reduce((a, g) => a + (g[k] || 0), 0);
  const gk = sum(good, "kyoku");
  const allK = sum(scored, "kyoku");
  const pct = (part, whole) => ((whole ? (part / whole) * 100 : 0)).toFixed(1);
  const gDeal = pct(sum(good, "houjuu"), gk);
  const aDeal = pct(sum(scored, "houjuu"), allK);
  const gWin = pct(sum(good, "agari"), gk);
  const aWin = pct(sum(scored, "agari"), allK);

  // 一行放下「背离规模 + 高评分四位的形态」：和/铳对比是这条图注真正要说的，
  // 立直率两个数留给上面的 ?，否则会挤成两行
  note.textContent =
    `背离 ${total} 局（${((total / scored.length) * 100).toFixed(1)}%）` +
    ` · 高评分四位 铳 ${gDeal}% 和 ${gWin}%（全局 ${aDeal}% / ${aWin}%）`;
}


/* ------------------------------ 表格 ------------------------------ */

export function renderTable(rows) {
  const tbody = document.querySelector("#gamesTable tbody");
  const q = state.search.trim().toLowerCase();
  let list = rows;

  if (q) list = rows.filter((g) => (g.startTime || "").toLowerCase().includes(q) || g.uuid.toLowerCase().includes(q));

  const { key, asc } = state.sort;
  // 房间按中文名排序，不按内部代码：代码的字母序在这里没有意义。
  // 和了/放铳按比率排序而不是按次数：局数不同的两局，「和了 3 次」不可比。
  const valueOf = (g) => {
    if (key === "room") return roomName(g);
    if (key === "agariRate") return g.kyoku ? g.agari / g.kyoku : null;
    if (key === "houjuuRate") return g.kyoku ? g.houjuu / g.kyoku : null;
    return g[key];
  };
  list = [...list].sort((a, b) => {
    const va = valueOf(a);
    const vb = valueOf(b);
    if (va === null && vb === null) return 0;
    if (va === null) return 1;
    if (vb === null) return -1;
    if (typeof va === "number" && typeof vb === "number") return asc ? va - vb : vb - va;
    return asc ? String(va).localeCompare(String(vb)) : String(vb).localeCompare(String(va));
  });

  document.getElementById("tableCount").textContent = `${list.length} / ${rows.length} 局`;

  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="empty">没有匹配的对局</td></tr>`;
  } else {
    tbody.innerHTML = list
      .map((g) => {
        const scoreCls = (g.scoreDelta || 0) >= 0 ? "pos" : "neg";
        const hasK = g.kyoku > 0;
        const pct = (v) => (hasK ? `${((v / g.kyoku) * 100).toFixed(0)}%` : "-");
        return `<tr>
          <td>${fmt.date(g.startTime)}</td>
          <td>${roomName(g)}</td>
          <td><i class="rank-tag rank-${g.rank}">${g.rank}</i></td>
          <td class="num ${scoreCls}">${fmt.signed(g.scoreDelta)}</td>
          <td class="num">${g.rating === null ? '<span class="hint">未分析</span>' : fmt.num(g.rating, 2)}</td>
          <td class="num">${g.matchRate === null ? "-" : fmt.pct(g.matchRate, 2)}</td>
          <td class="num">${g.total === null ? "-" : `${g.matches}/${g.total}`}</td>
          <td class="num" title="${hasK ? `和了率 ${pct(g.agari)}` : ""}">${hasK ? `${g.agari}/${g.kyoku}` : "-"}</td>
          <td class="num" title="${hasK ? `放铳率 ${pct(g.houjuu)}` : ""}">${hasK ? g.houjuu : "-"}</td>
          <td class="row-links">${[
            g.reportUrl ? `<a href="${g.reportUrl}" target="_blank" rel="noreferrer">报告</a>` : "",
            g.paipuUrl ? `<a href="${g.paipuUrl}" target="_blank" rel="noreferrer">牌谱</a>` : "",
            (g.decisions || []).length
              ? `<button type="button" class="row-link" data-review="${g.uuid}">复盘</button>`
              : "",
          ]
            .filter(Boolean)
            .join(" · ")}</td>
        </tr>`;
      })
      .join("");
  }

  document.querySelectorAll("#gamesTable th.sortable").forEach((th) => {
    th.classList.toggle("is-sorted", th.dataset.sort === key);
    th.classList.toggle("asc", th.dataset.sort === key && asc);
  });
}

/* ------------------------------ 逐手复盘 ------------------------------ */

// 只展示每局 Mortal 最有把握的 3 次偏离，不是完整逐手流水。
// 全量约 7 万条决策，塞进数据集会让载荷翻倍，而绝大多数本来就与最优解一致。

export function renderDecisions(rows) {
  const select = document.getElementById("decisionGame");
  const host = document.getElementById("decisionList");
  const hint = document.getElementById("decisionHint");
  const meta = document.getElementById("decisionMeta");
  const note = document.getElementById("decisionNote");
  if (!select || !host) return;

  const withDec = rows.filter((g) => (g.decisions || []).length);
  if (!withDec.length) {
    select.innerHTML = `<option value="">当前筛选下无逐手数据</option>`;
    host.innerHTML = `<div class="empty">当前筛选下没有可复盘的偏离决策</div>`;
    if (meta) meta.textContent = "";
    if (note) note.textContent = "逐手摘要来自 Mortal 报告 JSON，运行 python -m majoul decisions 可回填，不消耗代解额度。";
    return;
  }

  const chosen = withDec.find((g) => g.uuid === state.decisionUuid) || withDec[0];
  state.decisionUuid = chosen.uuid;

  select.innerHTML = withDec
    .map(
      (g) =>
        `<option value="${g.uuid}"${g.uuid === chosen.uuid ? " selected" : ""}>` +
        `${fmt.date(g.startTime)} · ${roomName(g)} · ${g.rank}位 · ` +
        `${g.rating === null ? "未分析" : fmt.num(g.rating, 1)}</option>`
    )
    .join("");

  if (meta) {
    meta.innerHTML =
      `${chosen.decisions.length} 次偏离` +
      (chosen.reportUrl ? ` · <a href="${chosen.reportUrl}" target="_blank" rel="noreferrer">查看完整报告</a>` : "");
  }

  const kyokuName = (k, h) => {
    const v = k || 0;
    return `${["东", "南", "西", "北"][Math.floor(v / 4)]}${(v % 4) + 1}局${h ? ` · ${h}本场` : ""}`;
  };

  host.innerHTML = chosen.decisions
    .map(
      (d) => `<div class="decision-row">
        <div class="dec-head">
          <b>${kyokuName(d.kyoku, d.honba)} · 第 ${d.junme} 巡</b>
          <span>向听 ${d.shanten ?? "-"} · Mortal 把握 ${d.confidence === null ? "-" : fmt.pct(d.confidence * 100, 1)}</span>
        </div>
        <div class="dec-hand">手牌 ${d.tehai || "-"}</div>
        <div class="dec-actions">
          <span class="actual">实际 ${d.actual}</span>
          <span class="expected">建议 ${d.expected}</span>
        </div>
      </div>`
    )
    .join("");

  if (hint) hint.textContent = `当前筛选下 ${withDec.length} 局有逐手摘要`;
  if (note) {
    // 「把握」是什么、为什么只留 3 条、为什么不在页面里渲染牌桌，都在标题的 ? 里
    note.textContent = `每局最多 3 条 · 按 Mortal 把握排序`;
  }
}

/* ------------------------------ 视图调度 ------------------------------ */

/* ------------------------------ 段位分走势 ------------------------------ */

// 段位这一页现在全部消费筛选后的 rows：筛「最近三个月」就只看这三个月的段位变化，
// 筛「玉之间」就只按玉之间的对局重算。筛选器是贯通所有视图的，这一页不该例外。

export function renderStableLevel(rows) {
  const host = document.getElementById("stableCard");
  const note = document.getElementById("stableNote");
  if (!host) return;

  // 顺位率取筛选结果里局数最多的房间；跨房间时沿用同一组，不加折减，
  // 所以结果是「按现在这个顺位结构一直打」的上界，不是预测。
  const tally = new Map();
  for (const g of rows) tally.set(g.room, (tally.get(g.room) || 0) + 1);
  const byCount =
    [...tally.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || state.dataset?.rankPoints?.mainRoom;

  // 房间最终由段位决定：豪/圣只能打玉之间，杰只能打金之间。只看局数会在
  // 「补抓了几局玉之间、段位已升到豪1」之后，拿金之间 75 局去算豪1——
  // 金之间根本打不到豪1，结果会冒出「魂+」这种不可能的值。
  const latestRow = [...rows]
    .filter((g) => g.dan)
    .sort((a, b) => (a.startTime < b.startTime ? 1 : -1))[0];
  const c = state.dataset?.rankPoints?.constants;
  const major = latestRow && c?.danMajor ? c.danMajor[latestRow.dan.slice(0, 2)] : null;
  const needRoom = major && c?.levelRoom ? c.levelRoom[major] : null;
  const room = needRoom || byCount;
  const stable = searchStableLevel(rows, room);
  const roomLabel = { Jade: "玉之间", Gold: "金之间", Throne: "王座间", "Jade East": "玉之间（东）", "Gold East": "金之间（东）", "Throne East": "王座间（东）" }[room] || room || "";

  if (!stable || stable.insufficient) {
    const have = stable?.games ?? 0;
    const reason = !rows.length ? "empty" : (stable?.reason || "room");
    const title = {
      empty: "当前筛选条件下没有对局",
      room: `「${roomLabel}」没有可用的段位表`,
      noFourth: `${have} 局${roomLabel}里没有四位局，期望值无解`,
      few: needRoom && needRoom !== byCount
        ? `当前段位 ${latestRow ? danLabel(latestRow.dan) : "-"} 只能打${roomLabel}，但这批数据里${roomLabel}只有 ${have} 局`
        : `当前筛选只有 ${have} 局${roomLabel}对局，不足 ${SMALL_SAMPLE} 局`,
    }[reason];
    host.innerHTML = `<div class="empty">${title}</div>`;
    if (note) {
      note.textContent = {
        empty: "放宽时间或房间筛选后再看。",
        room: "这个段位在牌谱屋的段位表里没有对应房间，无法逐级试算。",
        noFourth: "四位率为 0 时期望 pt 不随段位变化，搜索找不到零点。",
        few: `逐级搜索至少要 ${SMALL_SAMPLE} 局同房间对局，否则每一级的期望都由一两局决定。`,
      }[reason];
    }
    return;
  }

  // 当前段位取筛选范围内最后一局，避免「筛了旧数据却拿今天的段位比」；
  // 上面的 room 判定已经取过一次，这里直接复用
  const latest = latestRow;
  const fourth = (stable.rates[3] * 100).toFixed(1);
  const ladderText = stable.ladder
    .map((x) => `${x.label} ${x.expected > 0 ? "+" : ""}${x.expected}`)
    .join(" · ");
  const sub = stable.saturated
    ? "按当前顺位率一直打，已超出段位表上限"
    : stable.belowFloor
      ? "按当前顺位率，这个房间的每一级都在掉分"
      : "长期稳定到的段位";

  host.innerHTML = `
    <div class="stable-main">
      <div class="stable-value">${stable.label}</div>
      <div class="stable-sub">${sub}</div>
    </div>
    <div class="stable-grid">
      <div><span>样本</span><b>${stable.games} 局</b></div>
      <div><span>四位率</span><b>${fourth}%</b></div>
      ${
        stable.saturated
          ? `<div><span>漂移</span><b>+${stable.drift} pt/局</b></div>`
          : ""
      }
      ${
        stable.gamesToKonten
          ? `<div><span>到魂天</span><b>约 ${stable.gamesToKonten} 局</b></div>`
          : ""
      }
      <div><span>范围末段位</span><b>${latest?.dan ? danLabel(latest.dan) : "-"}</b></div>
    </div>
    <div class="stable-comp">各段期望：${ladderText}</div>
  `;
  if (note) {
    note.textContent =
      `${stable.games} 局 ${roomLabel} · 末段位 ${latest?.dan ? danLabel(latest.dan) : "-"}` +
      ` · 逐级搜索，顺位率沿用实测、未扣对手变强`;
  }
}

export function renderCurrentSegment(rows) {
  const host = document.getElementById("segScale");
  const hint = document.getElementById("currentSegHint");
  const note = document.getElementById("lastSegmentNote");
  if (!host) return;
  const segs = computeSegments(rows);
  if (!segs.length) {
    // 筛空了和「这批对局没有段位列」是两件事：后者要补抓，前者只要放宽
    host.innerHTML = rows.length
      ? `<div class="empty">这些对局没有段位列。重新运行 python -m majoul crawl 可补抓。</div>`
      : `<div class="empty">当前筛选条件下没有对局</div>`;
    if (hint) hint.textContent = "";
    if (note) note.textContent = "";
    return;
  }

  // 当前段 = 时间上最后一段（已按连续段位合并，不再是碎片段）
  const seg = segs[segs.length - 1];
  const cur = Math.round(seg.endPoint);
  // 标尺与「距段起点」用段位固定起始分；段内变化另外按窗口起点算
  const start = seg.segStart ?? seg.startPoint;
  const full = seg.maxPoint;
  const toFull = full - cur;          // 距升段
  const toStart = cur - start;        // 距回到本段起点（负=已跌破）
  const toDrop = cur - seg.dropPoint; // 距掉段（低于 0 掉回上一小段）
  const winDelta = Math.round(seg.endPoint - seg.startPoint); // 筛选窗口内涨跌

  // 横向标尺：起点在 50%（因为起始分=满点一半），当前位置按满点比例铺
  const pct = Math.max(0, Math.min(100, (cur / full) * 100));
  const startPct = (start / full) * 100;
  const room = Object.entries(seg.rooms || {}).sort((a, b) => b[1] - a[1])[0]?.[0];
  const roomName = { Jade: "玉之间", Gold: "金之间", Throne: "王座间", "Jade East": "玉之间（东）", "Gold East": "金之间（东）", "Throne East": "王座间（东）" }[room] || room || "";

  host.innerHTML = `
    <div class="seg-head">
      <div class="seg-dan">${seg.label}</div>
      <div class="seg-room">${roomName} · ${seg.games} 局</div>
    </div>
    <div class="seg-current">${fmt.int(cur)} <small>段内分</small></div>
    <div class="seg-track">
      <div class="seg-fill" style="width:${pct}%"></div>
      <div class="seg-tick seg-tick-start" style="left:${startPct}%" title="本段起点"></div>
      <div class="seg-now" style="left:${pct}%" title="当前 ${cur}"></div>
    </div>
    <div class="seg-labels">
      <span>0 <em>掉段线</em></span>
      <span style="left:${startPct}%">${start} <em>本段起点</em></span>
      <span style="right:0">${full} <em>升段线</em></span>
    </div>
    <div class="seg-dists">
      <div><span>距升段</span><b>${toFull > 0 ? "还差 " + fmt.int(toFull) : "已达升段线"}</b></div>
      <div><span>距本段起点</span><b class="${toStart < 0 ? "neg" : "pos"}">${toStart < 0 ? "低 " + fmt.int(-toStart) : "高 " + fmt.int(toStart)}</b></div>
      <div><span>距掉段</span><b class="${toDrop < seg.segStart ? "neg" : ""}">${fmt.int(toDrop)}</b></div>
    </div>
  `;
  if (hint) hint.textContent = "筛选范围内最后一段 · 按连续段位合并";
  if (note) {
    // 一条线就是全部内容：起 / 满 / 现在 / 本段局数与涨跌。起始分为何是满点一半，在标题的 ? 里
    note.textContent =
      `${seg.label} · 起 ${start} / 满 ${full} · 本段 ${seg.games} 局` +
      ` · 段内 ${winDelta >= 0 ? "+" : "−"}${Math.abs(winDelta)}`;
  }
}

/* ------------------------------ 三麻 ------------------------------ */

// 三麻没有逐局记录（牌谱屋的 records 接口要验证码），所有数字都来自两个聚合
// 接口。所以这里只摆聚合值：KPI、牌效率、顺位分布、安定段位、段位刻度。
// 卡片顺序与四麻一致；缺数据的卡（滚动均位、最近对局、段位分走势、基准对照）
// 直接不出现，而不是留一张写着「不可用」的空卡。

export function threeRoomOf(data, room) {
  if (!room) return threeAll(data);
  return data?.rooms?.[room] || data?.rooms?.[data?.defaultRoom] || null;
}

// 「全部」：两个房间合在一起看。顺位与平均顺位用逐局清单算（精确），
// 牌效率那几项只有各房间的聚合值，按局数加权——脚注里要写明是加权值，
// 不能让它看起来像逐局统计。段位取最近一局所在房间，段位分本来就是账号唯一一套。
function threeAll(data) {
  const rooms = Object.values(data?.rooms || {});
  if (!rooms.length) return null;
  const games = data?.games || [];
  const count = rooms.reduce((a, r) => a + (r.count || 0), 0);
  const weighted = (fn) => {
    let s = 0;
    let w = 0;
    for (const r of rooms) {
      const v = fn(r);
      if (v == null) continue;
      s += v * (r.count || 0);
      w += r.count || 0;
    }
    return w ? s / w : null;
  };

  const extended = {};
  for (const r of rooms) {
    for (const k of Object.keys(r.extended || {})) {
      extended[k] = weighted((x) => x.extended?.[k] ?? null);
    }
  }

  let rankRates;
  let avgRank;
  if (games.length) {
    const n = games.length;
    rankRates = [1, 2, 3].map((k) => games.filter((g) => g.rank === k).length / n);
    avgRank = games.reduce((a, g) => a + g.rank, 0) / n;
  } else {
    rankRates = [0, 1, 2].map((k) => weighted((r) => r.rankRates?.[k] ?? null));
    avgRank = weighted((r) => r.avgRank ?? null);
  }

  const latest = [...games].sort((a, b) => (a.startTime < b.startTime ? 1 : -1))[0];
  const cur = (latest && data.rooms?.[latest.room]) || rooms[0];
  const top = rooms.reduce(
    (a, r) => ((r.maxLevel?.id || 0) > (a?.maxLevel?.id || 0) ? r : a),
    rooms[0]
  );

  return {
    room: "",
    roomLabel: "全部房间",
    count,
    avgRank,
    rankRates,
    level: cur?.level || {},
    maxLevel: top?.maxLevel || {},
    extended,
    stable: null,
    isAll: true,
  };
}

const threePct = (v) => (v == null ? "-" : `${(v * 100).toFixed(1)}%`);
const threeNum = (v, d = 1) => (v == null ? "-" : Number(v).toFixed(d));
const threeInt = (v) => (v == null ? "-" : Math.round(v).toLocaleString("en-US"));

// 牌谱屋的扩展统计有 50 多项，按四麻的四个页签归位：基础 / 立直 / 和铳 / 副露。
// 不是照抄四麻的指标——三麻没有 Mortal，这里全是牌谱屋从牌谱算的聚合值。
function threeGroups(t) {
  const e = t.extended || {};
  return {
    base: {
      label: "基础",
      note: `分母为 ${t.count} 局（牌谱屋聚合值）`,
      sections: [
        {
          title: "频率",
          columns: 6,
          items: [
            ["和了率", threePct(e["和牌率"]), "", "", "和了局 ÷ 对局数。"],
            ["放铳率", threePct(e["放铳率"]), "", "", "放铳局 ÷ 对局数。三家时放铳代价比四麻更重。"],
            ["自摸率", threePct(e["自摸率"]), "", "", "自摸局 ÷ 和了局。"],
            ["立直率", threePct(e["立直率"]), "", "", "立直局 ÷ 对局数。"],
            ["副露率", threePct(e["副露率"]), "", "", "有鸣牌的局 ÷ 对局数。"],
            ["流局率", threePct(e["流局率"]), "", "", "流局局数 ÷ 对局数。"],
          ],
        },
        {
          title: "点数",
          columns: 4,
          items: [
            ["平均打点", threeInt(e["平均打点"]), "点", "", "和了时的平均点数。"],
            ["平均铳点", threeInt(e["平均铳点"]), "点", "neg", "放铳时平均付出的点数。"],
            ["和了巡数", threeNum(e["和了巡数"]), "巡", "", "和了时的平均巡目，越小越快。"],
            ["被飞率", threePct(t.negativeRate), "", "neg", "点数归零被飞的局数占比。"],
          ],
        },
      ],
    },
    riichi: {
      label: "立直",
      note: "分母为立直成立的小局",
      sections: [
        {
          columns: 4,
          items: [
            ["立直后和牌", threePct(e["立直后和牌率"]), "", "", "立直后最终和牌的比例。"],
            ["立直后放铳", threePct(e["立直后放铳率"]), "", "neg", "立直后放铳的比例。"],
            ["立直好型", threePct(e["立直好型"]), "", "", "立直时听牌为好型的比例。"],
            ["立直多面", threePct(e["立直多面"]), "", "", "立直时多面听的比例。"],
          ],
        },
        {
          columns: 4,
          items: [
            ["先制率", threePct(e["先制率"]), "", "", "本人先立直的比例。"],
            ["追立率", threePct(e["追立率"]), "", "", "追立（他人已立直后立直）的比例。"],
            ["被追率", threePct(e["被追率"]), "", "", "本人立直后被追立的比例。"],
            ["振听立直", threePct(e["振听立直率"]), "", "neg", "振听状态下立直的比例。"],
          ],
        },
        {
          columns: 4,
          items: [
            ["立直巡目", threeNum(e["立直巡目"]), "巡", "", "立直时的平均巡目。"],
            ["立直收支", threeInt(e["立直收支"]), "点", "", "立直局的平均点数收支。"],
            ["一发率", threePct(e["一发率"]), "", "", "和了中带一发的比例。"],
            ["W立直", threeInt(e["W立直"]), "次", "", "两巡内立直的次数。"],
          ],
        },
      ],
    },
    deal: {
      label: "和铳",
      note: "分母为和了 / 放铳次数",
      sections: [
        {
          columns: 4,
          items: [
            ["和了巡数", threeNum(e["和了巡数"]), "巡", "", "和了时的平均巡目。"],
            ["平均打点", threeInt(e["平均打点"]), "点", "", "和了时的平均点数。"],
            ["平均铳点", threeInt(e["平均铳点"]), "点", "neg", "放铳时平均付出的点数。"],
            ["被炸率", threePct(e["被炸率"]), "", "neg", "被炸（放铳给役满等大牌）的比例。"],
          ],
        },
        {
          columns: 3,
          items: [
            ["打点效率", threeInt(e["打点效率"]), "点/局", "", "和了收益按局摊平。"],
            ["铳点损失", threeInt(e["铳点损失"]), "点/局", "neg", "放铳损失按局摊平。"],
            ["净打点效率", threeInt(e["净打点效率"]), "点/局", "", "打点效率 − 铳点损失。"],
          ],
        },
        {
          columns: 4,
          items: [
            ["一发率", threePct(e["一发率"]), "", "", "和了中带一发的比例。"],
            ["里宝率", threePct(e["里宝率"]), "", "", "和了中带里宝牌的比例。"],
            ["役满", threeInt(e["役满"]), "次", "", "役满和了次数。"],
            ["最大累计番数", threeInt(e["最大累计番数"]), "番", "", "单局最大累计番数。"],
          ],
        },
      ],
    },
    furo: {
      label: "副露",
      note: "分母为副露后的小局",
      sections: [
        {
          columns: 4,
          items: [
            ["副露后和牌", threePct(e["副露后和牌率"]), "", "", "副露后最终和牌的比例。"],
            ["副露后放铳", threePct(e["副露后放铳率"]), "", "neg", "副露后放铳的比例。"],
            ["副露后流局", threePct(e["副露后流局率"]), "", "", "副露后流局的比例。"],
            ["默听率", threePct(e["默听率"]), "", "", "听牌但未立直的比例。"],
          ],
        },
        {
          columns: 4,
          items: [
            ["放铳时立直", threePct(e["放铳时立直率"]), "", "neg", "放铳的那一局本人处于立直状态的比例。"],
            ["放铳时副露", threePct(e["放铳时副露率"]), "", "neg", "放铳的那一局本人已副露的比例。"],
            ["放铳至立直", threeInt(e["放铳至立直"]), "次", "neg", "放铳给立直家（点炮）的次数。"],
            ["放铳至副露", threeInt(e["放铳至副露"]), "次", "neg", "放铳给副露家的次数。"],
          ],
        },
      ],
    },
  };
}

export function renderThree(data, room) {
  const t = threeRoomOf(data, room);
  const host = document.getElementById("threeKpis");
  if (!host) return;
  if (!t) {
    host.innerHTML = `<div class="kpi"><div class="kpi-label">没有可显示的房间</div></div>`;
    return;
  }

  const rates = t.rankRates || [];
  const e = t.extended || {};
  const lv = t.level || {};
  const top = t.maxLevel || {};
  const n = t.count || 0;
  const avg = t.avgRank;
  const rankFoot =
    avg == null
      ? "无数据"
      : n < SMALL_SAMPLE
        ? `样本少（${n} 局），暂不比较`
        : avg < 2
          ? "优于随机基准 2.0"
          : "落后于随机基准 2.0";

  const cards = [
    {
      label: "对局数",
      value: String(n),
      unit: "局",
      foot: t.isAll ? "两房间合计 · 逐局清单" : `${t.roomLabel} · 牌谱屋收录`,
    },
    {
      label: "平均顺位",
      value: avg == null ? "-" : avg.toFixed(3),
      tip: "所有对局位次的算术平均。三麻随机基准 2.0（四麻是 2.5）。",
      foot: rankFoot,
    },
    {
      label: "一位率",
      value: threePct(rates[0]),
      foot: `二位率 ${threePct(rates[1])}`,
    },
    {
      label: "三位率",
      value: threePct(rates[2]),
      foot: "基准 33.3%，越低越好",
    },
    {
      label: "最高段位",
      value: top.label || "-",
      tip: "牌谱屋记录的历史最高段位，与当前段位分开存。",
      foot: `当前 ${lv.label || "-"} ${lv.score ?? 0}/${lv.max ?? 0}`,
    },
    {
      label: "平均打点",
      value: threeInt(e["平均打点"]),
      unit: "点",
      foot: `平均铳点 ${threeInt(e["平均铳点"])}`,
    },
  ];

  host.innerHTML = cards
    .map(
      (c) => `
      <div class="kpi">
        <div class="kpi-label">${c.tip ? tip(c.label, c.tip) : c.label}</div>
        <div class="kpi-value ${c.cls || ""}">${c.value}${c.unit ? `<small>${c.unit}</small>` : ""}</div>
        <div class="kpi-foot">${c.foot}</div>
      </div>`
    )
    .join("");

  // 牌效率：与四麻同样的四页签骨架
  const groups = threeGroups(t);
  const key = groups[state.threeTab] ? state.threeTab : "base";
  const g = groups[key];
  const tabs = document.getElementById("threeTabs");
  const panels = document.getElementById("threePanels");
  const hint = document.getElementById("threeEffHint");
  if (hint) hint.textContent = `${n} 局 · ${t.roomLabel}` + (t.isAll ? " · 牌效率按局数加权" : "");
  if (tabs) {
    tabs.innerHTML = Object.entries(groups)
      .map(
        ([k, v]) =>
          `<button class="sub-tab ${k === key ? "is-active" : ""}" data-tab="${k}">${v.label}</button>`
      )
      .join("");
  }
  if (panels) {
    const gridClass = (cols) => (cols === 6 ? "eff-grid" : `eff-grid eff-grid--${cols}`);
    panels.innerHTML =
      (g.note ? `<div class="detail-note">${g.note}</div>` : "") +
      g.sections
        .map(
          (sec) =>
            (sec.title ? `<div class="eff-group-label">${sec.title}</div>` : "") +
            `<div class="${gridClass(sec.columns)}">${sec.items.map(effItem).join("")}</div>`
        )
        .join("");
  }

  const note = document.getElementById("threeNote");
  if (note) {
    note.textContent = `${n} 局 · ${t.roomLabel} · 平均顺位 ${avg == null ? "-" : avg.toFixed(2)}（基准 2.0）`;
  }
}

export function renderThreeRank(data, room, segments = []) {
  const t = threeRoomOf(data, room);
  const host = document.getElementById("threeStableCard");
  if (!host || !t) return;
  const lv = t.level || {};
  // 刻度卡与安定段位是两件事：样本不足只影响安定段位，刻度照样要有。
  renderThreeScale(t, room, segments);

  // 「全部」没有单一房间的顺位率可用：两个房间的对手强度与罚分不同，
  // 混在一起算出来的安定段位没有含义。把两个房间的结果并列摆出来，
  // 比一句「请选房间」有用——一眼能看到差一整段。
  if (t.isAll) {
    const cells = Object.values(data.rooms || {}).map((r) => {
      const s = r.stable;
      const value = s && !s.insufficient ? s.label : "样本不足";
      return `<div><span>${r.roomLabel || ""}</span><b>${value}</b></div>`;
    });
    host.innerHTML = `
      <div class="stable-main">
        <div class="stable-value" style="font-size:21px;line-height:1.5">按房间看</div>
        <div class="stable-sub">对手强度与罚分不同，合在一起没有意义</div>
      </div>
      <div class="stable-grid">${cells.join("")}</div>
      <div class="stable-comp">选一个房间，可以看逐级期望与到魂天的局数。</div>
    `;
    const allNote = document.getElementById("threeStableNote");
    if (allNote) {
      allNote.textContent = "三金南与三玉南的安定段位可以差一整段；上方走势与刻度不受影响，是跨房间的连续阶梯。";
    }
    return;
  }

  const stable = t.stable || null;
  const roomLabel = t.roomLabel || "";

  if (!stable || stable.insufficient) {
    const have = stable?.games ?? t.count ?? 0;
    const few = have < SMALL_SAMPLE;
    host.innerHTML = `<div class="empty">${
      few ? `当前房间只有 ${have} 局，不足 ${SMALL_SAMPLE} 局` : "这个房间没有足够的顺位数据"
    }</div>`;
    const note = document.getElementById("threeStableNote");
    if (note) {
      note.textContent = few
        ? `安定段位需要至少 ${SMALL_SAMPLE} 局同房间对局；样本太少时结果会随几局剧烈跳动。`
        : "牌谱屋没有给出这个房间的顺位分布。";
    }
    return;
  }

  const rates = stable.rates || [];
  host.innerHTML = `
    <div class="stable-main">
      <div class="stable-value">${stable.label}</div>
      <div class="stable-sub">在${roomLabel}一直打，长期稳定到的段位</div>
    </div>
    <div class="stable-grid">
      <div><span>样本</span><b>${stable.games} 局</b></div>
      <div><span>起点段位</span><b>${stable.start || lv.label || "-"}</b></div>
      <div><span>三位率</span><b>${stable.lastRate ?? "-"}%</b></div>
      <div><span>当前段位</span><b>${lv.label || "-"}</b></div>
    </div>
    <div class="stable-comp">各段期望 Pt：${(stable.ladder || [])
      .map((x) => `${x.label} ${x.expected >= 0 ? "+" : ""}${x.expected}`)
      .join(" · ")}</div>
  `;
  const note = document.getElementById("threeStableNote");
  if (note) {
    note.textContent =
      `${stable.games} 局 ${roomLabel} · 逐级搜索（杰金 / 豪玉 / 圣玉 / 魂王座），顺位率沿用本房间` +
      (stable.gamesToKonten ? ` · 到魂天约 ${stable.gamesToKonten} 局` : "");
  }
}

// 段位刻度：优先用「筛选后重算的阶梯末段」，没有逐局清单时退回牌谱屋的聚合值。
// 两者只在一种情况下不同：牌谱屋按房间分开统计，而段位分是账号唯一的一套；
// 同页出现两个分（刻度 2247、走势末点 1788）就是从这里来的。
function renderThreeScale(t, room, segments) {
  const scale = document.getElementById("threeSegScale");
  const segNote = document.getElementById("threeSegNote");
  if (!scale) return;
  const lv = t?.level || {};
  const roomLabel = t?.roomLabel || "";
  const last = segments.length ? segments[segments.length - 1] : null;
  const label = last?.label || lv.label || "-";
  const max = Math.round(last?.maxPoint ?? lv.max ?? 0);
  const score = Math.round(last?.endPoint ?? lv.score ?? 0);
  const start = Math.round(last?.segStart ?? max / 2);
  const games = last?.games ?? t?.count ?? 0;
  // 副标题要的是「当前筛选下多少局」，不是末段几局：豪1 只有 2 局时写「2 局」会误导
  const shown = segments.length ? segments.reduce((a, s) => a + (s.games || 0), 0) : games;
  const pct = max ? Math.max(0, Math.min(100, (score / max) * 100)) : 0;
  const startPct = max ? Math.max(0, Math.min(100, (start / max) * 100)) : 0;

  scale.innerHTML = `
    <div class="seg-head">
      <div class="seg-dan">${label}</div>
      <div class="seg-room">${roomLabel} · ${shown} 局</div>
    </div>
    <div class="seg-current">${score} <small>段内分</small></div>
    <div class="seg-track">
      <div class="seg-fill" style="width:${pct}%"></div>
      <div class="seg-tick seg-tick-start" style="left:${startPct}%" title="本段起点"></div>
      <div class="seg-now" style="left:${pct}%" title="当前 ${score}"></div>
    </div>
    <div class="seg-labels">
      <span>0 <em>掉段线</em></span>
      <span style="left:${startPct}%">${start} <em>本段起点</em></span>
      <span style="right:0">${max} <em>升段线</em></span>
    </div>
    <div class="seg-dists">
      <div><span>距升段</span><b>${max > score ? "还差 " + (max - score) : "已达升段线"}</b></div>
      <div><span>距本段起点</span><b class="${score < start ? "neg" : "pos"}">${
        score < start ? "低 " + (start - score) : "高 " + (score - start)
      }</b></div>
      <div><span>距掉段</span><b class="${score < start ? "neg" : ""}">${score}</b></div>
    </div>
  `;
  if (segNote) {
    segNote.textContent =
      `${roomLabel} · 当前 ${label} ${score}/${max}` + (last ? " · 按逐局清单推算" : " · 牌谱屋聚合值");
  }
}
