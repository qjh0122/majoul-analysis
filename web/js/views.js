/**
 * 所有 DOM 渲染：KPI、表格、复盘列表、段位刻度。
 *
 * 视图只负责把已经算好的数摆到页面上，统计口径都在 core.js。
 */

import { analyzedOnly, computeSegments, computeStats, danLabel, effTotals, fmt, mean, median, quantile, roomLabel, roomName, searchStableLevel, SMALL_SAMPLE, spearman, state } from "./core.js";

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
    const mark = e.target.closest?.(".tip")?.querySelector(".tip-mark");
    if (mark) placeTip(mark);
  });
  document.addEventListener("focusin", (e) => {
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
  const tipEl = mark.parentElement;
  if (!tipEl) return;
  const r = mark.getBoundingClientRect();
  const tr = tipEl.getBoundingClientRect();
  const w = Math.min(300, window.innerWidth - 16);
  const desired = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
  body.style.left = `${Math.round(desired - tr.left)}px`;
  body.style.right = "auto";
  // 垂直方向防溢出：底部剩余空间不足时向上翻转，避免页面底部卡片的口径浮层掉出视口
  const spaceBelow = window.innerHeight - r.bottom - 12;
  const estHeight = body.offsetHeight || 140;
  if (spaceBelow < estHeight && r.top > estHeight + 16) {
    body.style.top = "auto";
    body.style.bottom = "calc(100% + 6px)";
  } else {
    body.style.top = "calc(100% + 6px)";
    body.style.bottom = "auto";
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
  const stripList = rows.slice(0, 20).reverse();
  const host = document.getElementById("recentList");
  const hint = document.getElementById("recentHint");

  // 极值与连胜：从当前筛选样本算（升序遍历）
  let maxTop = 0;
  let curTop = 0;
  let maxAvoid = 0;
  let curAvoid = 0;
  let bestScore = null;
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const g = rows[i];
    if (g.rank === 1) {
      curTop += 1;
      if (curTop > maxTop) maxTop = curTop;
    } else if (g.rank >= 2 && g.rank <= 4) {
      curTop = 0;
    }
    if (g.rank >= 1 && g.rank <= 3) {
      curAvoid += 1;
      if (curAvoid > maxAvoid) maxAvoid = curAvoid;
    } else if (g.rank === 4) {
      curAvoid = 0;
    }
    if (g.scoreDelta != null && (bestScore === null || g.scoreDelta > bestScore)) bestScore = g.scoreDelta;
  }

  if (hint) {
    hint.textContent = rows.length
      ? `色块 ${stripList.length} 局 / 明细 ${list.length} 局 · 连一 ${maxTop} · 避四 ${maxAvoid}` +
        (bestScore != null ? ` · 最高 ${fmt.int(25000 + bestScore)}` : "")
      : "0 局";
  }

  if (!list.length) {
    host.innerHTML = `<div class="empty">当前筛选条件下没有对局</div>`;
    return;
  }

  const stripHtml =
    `<div class="recent-strip" aria-label="最近 ${stripList.length} 局顺位与 Rating">` +
    stripList
      .map((g) => {
        const rTxt = g.rating == null ? "-" : fmt.num(g.rating, 0);
        const hasDec = (g.decisions || []).length > 0;
        const title = `${fmt.date(g.startTime)} · ${roomName(g)} · ${g.rank}位 · ${fmt.signed(g.scoreDelta)}` +
          (g.rating != null ? ` · Rating ${fmt.num(g.rating, 1)}` : "") +
          (hasDec ? " · 点击直达复盘" : "");
        return hasDec
          ? `<button type="button" class="rs-cell is-clickable" data-review="${g.uuid}" title="${title}"><i class="rank-tag rank-${g.rank}">${g.rank}</i><b>${rTxt}</b></button>`
          : `<div class="rs-cell" title="${title}"><i class="rank-tag rank-${g.rank}">${g.rank}</i><b>${rTxt}</b></div>`;
      })
      .join("") +
    `</div>`;

  const headHtml =
    `<div class="recent-row recent-head" aria-hidden="true">` +
    `<span>时间</span><span>房间</span><span>位次</span><span class="num">点数收支</span><span class="num">Rating</span><span class="num">一致率</span><span class="ops">操作</span>` +
    `</div>`;

  host.innerHTML =
    stripHtml +
    headHtml +
    list
      .map((g) => {
        const rating = g.rating === null ? "未分析" : fmt.num(g.rating, 1);
        const mr = g.matchRate === null ? "-" : fmt.pct(g.matchRate);
        const scoreCls = (g.scoreDelta || 0) >= 0 ? "pos" : "neg";
        return `
          <div class="recent-row">
            <span class="dim">${fmt.date(g.startTime)}</span>
            <span>${roomName(g)}</span>
            <span><i class="rank-tag rank-${g.rank}">${g.rank}</i></span>
            <span class="num ${scoreCls}">${fmt.signed(g.scoreDelta)}</span>
            <span class="num">${rating}</span>
            <span class="num dim">${mr}</span>
            <span class="ops">${[
              g.reportUrl ? `<a href="${g.reportUrl}" target="_blank" rel="noreferrer">报告</a>` : "",
              g.paipuUrl ? `<a href="${g.paipuUrl}" target="_blank" rel="noreferrer">牌谱</a>` : "",
              (g.decisions || []).length
                ? `<button type="button" class="row-link" data-review="${g.uuid}">复盘</button>`
                : "",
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

// 牌谱屋 DATA 页英文版用 Ad=士、Ex=杰、Ms=豪、St=圣、Cl=魂天（Celestial），单独映射避免把 Cl 误作士段
const BASELINE_PREFIX_CN = { Ad: "士", Ex: "杰", Ms: "豪", St: "圣", Cl: "魂", Ce: "魂" };
const BASELINE_ORDER = { Ad: 1, Ex: 2, Ms: 3, St: 4, Cl: 5, Ce: 5 };

function baselineRankLabel(code) {
  const m = String(code || "").match(/^([A-Za-z]{2})(\d+)$/);
  if (!m) return danLabel(code);
  const p = BASELINE_PREFIX_CN[m[1]];
  return p ? `${p}${m[2]}` : danLabel(code);
}

function listBaselineRanks(roomObj, ownDan) {
  if (!roomObj) return [];
  return Object.entries(roomObj)
    .filter(([code, v]) => {
      if (code === ownDan) return true;
      if (!v || (v.matches || 0) < 1000) return false;
      const m = code.match(/^([A-Za-z]{2})(\d+)$/);
      if (!m || m[1] === "Ad") return false;
      // 魂天仅保留魂1 / 魂3 代表档位，避免下拉列出 20 个细档
      if ((m[1] === "Cl" || m[1] === "Ce") && Number(m[2]) > 1 && Number(m[2]) !== 3) return false;
      return true;
    })
    .map(([code]) => code)
    .sort((a, b) => {
      const ma = a.match(/^([A-Za-z]{2})(\d+)$/);
      const mb = b.match(/^([A-Za-z]{2})(\d+)$/);
      const oa = (BASELINE_ORDER[ma?.[1]] || 9) * 100 + Number(ma?.[2] || 0);
      const ob = (BASELINE_ORDER[mb?.[1]] || 9) * 100 + Number(mb?.[2] || 0);
      return oa - ob;
    });
}

function syncBaselineSelect(selectEl, colHead, roomObj, ownDan, ownLabel, targetKey) {
  const validTarget = state[targetKey] && roomObj?.[state[targetKey]] && state[targetKey] !== ownDan
    ? state[targetKey]
    : "";
  if (state[targetKey] !== validTarget) state[targetKey] = validTarget;
  if (selectEl) {
    const ranks = listBaselineRanks(roomObj, ownDan).filter((c) => c !== ownDan);
    selectEl.innerHTML =
      `<option value="">同段位（${ownLabel}）</option>` +
      ranks.map((c) => `<option value="${c}">对比 ${baselineRankLabel(c)}</option>`).join("");
    selectEl.value = validTarget;
    selectEl.hidden = ranks.length === 0;
  }
  if (colHead) {
    colHead.textContent = validTarget ? `目标基准（${baselineRankLabel(validTarget)}）` : "同段位基准";
  }
  return validTarget || ownDan;
}

export function renderBaseline(rows) {
  const card = document.getElementById("baselineCard");
  const tbody = document.getElementById("baselineBody");
  const hint = document.getElementById("baselineHint");
  const note = document.getElementById("baselineNote");
  const selectEl = document.getElementById("baselineTarget");
  const colHead = document.getElementById("baselineColHead");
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
  const roomObj = room ? baseline.rooms[room] : null;
  if (!roomObj || !dan || !roomObj[dan]) {
    card.hidden = true;
    return;
  }
  const ownLabel = danLabel(dan);
  const activeDan = syncBaselineSelect(selectEl, colHead, roomObj, dan, ownLabel, "baselineTarget");
  const b = roomObj[activeDan];
  if (!b) {
    card.hidden = true;
    return;
  }

  const mine = rows.filter((g) => g.room === room);
  const t = effTotals(mine);
  const s = computeStats(mine);
  const mineBusted = mine.filter((g) => g.scoreDelta != null && g.scoreDelta < -25000).length;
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
    ["被飞率", mineBusted / s.n, b.bustingRate, "lower", 1],
    ["和了率", t.agari / t.kyoku, b.winRate, "higher", 1],
    ["放铳率", t.houjuuHands / t.kyoku, b.dealInRate, "lower", 1],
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

  const roomLbl = state.rooms[room] || room;
  if (hint) {
    hint.textContent = activeDan !== dan
      ? `${roomLbl} · 本人 ${ownLabel} vs ${baselineRankLabel(activeDan)}`
      : `${roomLbl} · ${ownLabel}`;
  }
  if (note) {
    // 基准来源、为什么只取单一房间、样本量级的警告都在标题的 ? 里
    note.textContent =
      `本人 ${t.kyoku} 小局 · 基准 ${fmt.int(b.matches || 0)} 局` +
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
    if (tabs) tabs.replaceChildren();
    if (hint) hint.textContent = "";
    return;
  }

  const { kyoku, agari, houjuu, houjuuHands, tsumo, reach, furo, furoHands, ryukyoku, winPts, dealPts, scorePts } = t;
  const busted = rows.filter((g) => g.scoreDelta != null && g.scoreDelta < -25000).length;
  const agariDama = Math.max(0, agari - t.agariReach - t.agariFuro);
  const houjuuToDama = Math.max(0, houjuuHands - t.houjuuToReach - t.houjuuToFuro);
  const rate = (part, whole) => (whole ? (part / whole) * 100 : null);
  const pct = (a, b) => fmt.pct(b ? (a / b) * 100 : null);
  const diffPp = kyoku ? ((agari - houjuuHands) / kyoku) * 100 : null;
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
            ["放铳率", fmt.pct(rate(houjuuHands, kyoku)), `${houjuuHands} / ${kyoku} 局`, "neg", "本人放铳的小局 ÷ 经历的小局（一炮双响按 1 局计）。和了率 + 放铳率 + 流局率 + 他家和了 = 100%。"],
            ["自摸率", fmt.pct(rate(tsumo, agari)), `${tsumo} / ${agari} 次和了`, "", "<b>分母是和了次数</b>，不是局数：一局可能和两次（连庄续局）。"],
            ["立直率", fmt.pct(rate(reach, kyoku)), `${reach} 次`, "", "立直成立（reach_accepted）的小局 ÷ 经历的小局。"],
            ["副露率", fmt.pct(rate(furoHands, kyoku)), `${furoHands} 局鸣牌 · ${furo} 次`, "", "数<b>有鸣牌的局</b>，不是鸣牌次数——一局鸣两三次按次数算会出现 &gt;100% 的「率」。只数吃、碰、明杠、加杠；暗杠仍算门清。"],
            ["流局率", fmt.pct(rate(ryukyoku, kyoku)), `${ryukyoku} 局流局`, "", "荒牌流局的小局 ÷ 经历的小局。中途流局（四风连打等）也计入。"],
          ],
        },
        {
          title: "攻守与生存",
          columns: 3,
          items: [
            ["和铳差", diffPp == null ? "-" : `${diffPp >= 0 ? "+" : ""}${diffPp.toFixed(1)}pp`, "和了率 − 放铳率", diffPp != null && diffPp < 0 ? "neg" : "", "和了率减去放铳率的百分点差值，直观看攻守净优势。"],
            ["被飞率", fmt.pct(rate(busted, rows.length)), `${busted} / ${rows.length} 场`, "neg", "终局点数小于 0 被飞的对局占比（scoreDelta &lt; −25000）。"],
            ["最大连庄", `${t.maxHonba} 本场`, "单局最高本场", "", "筛选范围内出现过的最大本场数。"],
          ],
        },
        {
          title: "点数与效率 · 含本场费与立直棒",
          columns: 6,
          items: [
            ["平均和了点", fmt.int(agari ? Math.round(winPts / agari) : null), "点 / 次", "", "取结算点差，<b>含本场费与立直供托</b>，比纯打点略高。"],
            ["平均铳点", fmt.signed(houjuu ? Math.round(dealPts / houjuu) : null), "点 / 次", "neg", "按放铳次数求均值，含本场费与放铳时交出的立直棒。"],
            ["平打", fmt.signed(kyoku ? Math.round(scorePts / kyoku) : null), "点 / 局", "", "Σ点数收支 ÷ 局数，表示每局平均点数变化。<b>与段位分无关</b>——段位战只看顺位，点数不结转。"],
            ["打点效率", fmt.int(kyoku ? Math.round(winPts / kyoku) : null), "点 / 局", "", "总和了点 ÷ 经历小局数，等价于和了率 × 平均和了点。"],
            ["铳点损失", fmt.int(kyoku ? Math.round(Math.abs(dealPts) / kyoku) : null), "点 / 局", "neg", "总放铳失点 ÷ 经历小局数，等价于放铳率 × 平均铳点。"],
            ["净打点效率", fmt.signed(kyoku ? Math.round((winPts + dealPts) / kyoku) : null), "点 / 局", winPts + dealPts < 0 ? "neg" : "", "打点效率 − 铳点损失，衡量每小局攻守净经济收益。"],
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
            ["立直后放铳", pct(t.reachHoujuu, t.reach), `${t.reachHoujuu} / ${t.reach} 局` + (t.reachDeclareHoujuu ? ` · 宣言铳 ${t.reachDeclareHoujuu}` : ""), "neg", "立直成立后放铳的小局 ÷ 立直小局（非瞬间放铳）；立直宣言牌瞬间被 ron 的次数附在下方。"],
            ["立直流局", pct(t.reachRyukyoku, t.reach), `${t.reachRyukyoku} / ${t.reach} 局`, "", "立直后荒牌流局的小局 ÷ 立直小局。立棒留场，不返还。"],
            ["先制率", pct(t.reachFirst, t.reach), `${t.reachFirst} / ${t.reach} 局`, "", "本人立直时场上<b>无人已立直</b>的比例。先制能压制对手，追立则要防被反击。"],
            ["追立率", pct(t.reachChase, t.reach), `${t.reachChase} / ${t.reach} 局`, "", "本人立直时场上已有人立直的比例。与先制率互补。"],
            ["被追率", pct(t.reachChased, t.reach), `${t.reachChased} / ${t.reach} 局`, "", "本人立直后有对手追立的小局 ÷ 立直小局（多家追立计 1 局）。"],
            ["立直巡目", fmt.num(t.reach ? t.reachJunme / t.reach : null, 1), "巡", "", "立直成立时的本人摸牌次数。数值越小越早。"],
            ["和了巡目", fmt.num(t.agari ? t.agariJunme / t.agari : null, 1), "巡", "", "和牌时的本人摸牌次数。"],
            ["立直收入", fmt.int(t.reachAgari ? Math.round(t.reachIncome / t.reachAgari) : null), "点 / 和了", "", "立直和牌的平均点数收入（含本场与供托）。"],
            ["立直支出", fmt.int(t.reachHoujuu ? Math.round(t.reachExpense / t.reachHoujuu) : null), "点 / 放铳", "neg", "立直后放铳的平均失点（不含立直棒）。"],
            ["立直收支", fmt.signed(Math.round((t.reachIncome - t.reachExpense - t.reach * 1000) / Math.max(1, t.kyoku))), "点 / 局", "", "立直和牌收入 − 立直放铳支出 − 立直棒 1000×次数，再除以本人经历的小局数。含供托。"],
          ],
        },
      ],
    },
    states: {
      label: "和铳",
      note: "分母 = 和了次数 / 放铳小局数（被炸率分母为经历小局）",
      sections: [
        {
          title: "和牌时状态",
          columns: 3,
          items: [
            ["和牌时立直", pct(t.agariReach, t.agari), `${t.agariReach} / ${t.agari} 次`, "", "和牌的局里，本人当时处于立直状态的比例。"],
            ["和牌时副露", pct(t.agariFuro, t.agari), `${t.agariFuro} / ${t.agari} 次`, "", "和牌的局里，本人已经副露的比例。与「和牌时立直」互斥。"],
            ["默听和了", pct(agariDama, t.agari), `${agariDama} / ${t.agari} 次`, "", "门清未立直和牌的比例（和了 − 立直和了 − 副露和了）。"],
          ],
        },
        {
          title: "放铳对象 · 一炮双响按 立直 > 副露 > 默听 归类",
          columns: 3,
          items: [
            ["放铳至立直家", pct(t.houjuuToReach, houjuuHands), `${t.houjuuToReach} / ${houjuuHands} 局`, "neg", "放铳给立直家的比例——通常损失更大（含供托与里宝）。"],
            ["放铳至副露家", pct(t.houjuuToFuro, houjuuHands), `${t.houjuuToFuro} / ${houjuuHands} 局`, "", "放铳给已副露家的比例。"],
            ["放铳至默听", pct(houjuuToDama, houjuuHands), `${houjuuToDama} / ${houjuuHands} 局`, "", "放铳给门清未立直家的比例。"],
          ],
        },
        {
          title: "放铳时状态与被炸",
          columns: 4,
          items: [
            ["放铳时立直", pct(t.houjuuReach, houjuuHands), `${t.houjuuReach} / ${houjuuHands} 局`, "", "放铳的小局里，本人当时已立直的比例。"],
            ["放铳时副露", pct(t.houjuuFuro, houjuuHands), `${t.houjuuFuro} / ${houjuuHands} 局`, "", "放铳的小局里，本人当时已副露的比例。"],
            ["被炸率", fmt.pct(rate(t.bombed, kyoku)), `${t.bombed} / ${kyoku} 局`, "neg", "被他家自摸且失点 ≥ 8000 的小局占比，牌谱屋口径的「被炸」。"],
            ["平均被炸点", fmt.int(t.bombed ? Math.round(t.bombedPts / t.bombed) : null), "点 / 次", "neg", "被炸时的平均失点。"],
          ],
        },
        ...(t.oyaKyokus > 0
          ? [{
              title: `亲家（庄）vs 子家（闲）· ${t.oyaGames} 局样本`,
              columns: 6,
              items: [
                ["亲家和了率", pct(t.oyaAgari, t.oyaKyokus), `${t.oyaAgari} / ${t.oyaKyokus} 局`, "", "坐庄小局的和了率。"],
                ["亲家放铳率", pct(t.oyaHoujuu, t.oyaKyokus), `${t.oyaHoujuu} / ${t.oyaKyokus} 局`, "neg", "坐庄小局的放铳率。"],
                ["亲家均打点", fmt.int(t.oyaAgari ? Math.round(t.oyaWinPts / t.oyaAgari) : null), "点 / 次", "", "坐庄和了的平均打点（理论约为子家 1.5 倍）。"],
                ["子家和了率", pct(t.koAgari, t.koKyokus), `${t.koAgari} / ${t.koKyokus} 局`, "", "闲家小局的和了率。"],
                ["子家放铳率", pct(t.koHoujuu, t.koKyokus), `${t.koHoujuu} / ${t.koKyokus} 局`, "neg", "闲家小局的放铳率。"],
                ["子家均打点", fmt.int(t.koAgari ? Math.round(t.koWinPts / t.koAgari) : null), "点 / 次", "", "闲家和了的平均打点。"],
              ],
            }]
          : []),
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

  const renderList = (list, expanded, side) => {
    if (!list.length) return `<div class="empty">当前筛选下没有这类对局</div>`;
    const cap = expanded ? list.length : 5;
    const rowsHtml = list
      .slice(0, cap)
      .map(
        (g) => `<div class="anomaly-row">
          <span>${fmt.day(g.startTime)} · ${roomName(g)} · ${g.rank}位</span>
          <b class="${g.rank === 1 ? "pos" : "neg"}">${fmt.num(g.rating, 1)}</b>
          <span class="hint">和 ${g.agari ?? "-"}/${g.kyoku ?? "-"} · 铳 ${g.houjuu ?? "-"} · ${fmt.signed(g.scoreDelta)}</span>
          ${(g.decisions || []).length ? `<button type="button" class="row-link" data-review="${g.uuid}">复盘</button>` : "<span></span>"}
        </div>`
      )
      .join("");
    const moreBtn =
      list.length > 5
        ? `<button type="button" class="review-more" data-diverge-expand="${side}">${
            expanded ? "收起为前 5 局" : `展开其余 ${list.length - 5} 局（共 ${list.length} 局）`
          }</button>`
        : "";
    return rowsHtml + moreBtn;
  };

  hosts.good.innerHTML = renderList(good, state.divergeGoodExpanded, "good");
  hosts.bad.innerHTML = renderList(bad, state.divergeBadExpanded, "bad");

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

/* ------------------------------ 牌风与短板摘要条 ------------------------------ */

// 复用与 MCP _compute_style_tags 相同的透明量化阈值，让总览首屏 3 秒即可看到牌风与短板。
export function renderStyleStrip(rows) {
  const host = document.getElementById("styleStrip");
  if (!host) return;
  if (state.variant === "3p" || rows.length < SMALL_SAMPLE) {
    host.hidden = true;
    host.replaceChildren();
    return;
  }
  const t = effTotals(rows);
  if (!t.kyoku) {
    host.hidden = true;
    host.replaceChildren();
    return;
  }

  const agari = (t.agari / t.kyoku) * 100;
  const houjuu = (t.houjuuHands / t.kyoku) * 100;
  const furo = (t.furoHands / t.kyoku) * 100;
  const reach = (t.reach / t.kyoku) * 100;
  const avgWin = t.agari ? t.winPts / t.agari : null;
  const avgDeal = t.houjuu ? t.dealPts / t.houjuu : null;
  const diff = agari - houjuu;
  const tags = [];

  if (houjuu <= 11.8) tags.push(["#防守稳健型", `放铳率 ${houjuu.toFixed(1)}% ≤ 11.8%`, "is-good"]);
  else if (houjuu >= 14.5) tags.push(["#高风险强攻型", `放铳率 ${houjuu.toFixed(1)}% ≥ 14.5%`, "is-warn"]);

  if (diff >= 10.5) tags.push(["#和铳差优势", `和铳差 +${diff.toFixed(1)}pp ≥ 10.5pp`, "is-good"]);
  else if (diff <= 6.5) tags.push(["#和铳差偏紧", `和铳差 +${diff.toFixed(1)}pp ≤ 6.5pp`, "is-warn"]);

  if (furo >= 36.0) tags.push(["#高频副露型", `副露率 ${furo.toFixed(1)}% ≥ 36%`, ""]);
  else if (furo <= 26.0 && reach >= 19.5) tags.push(["#门清立直型", `副露率 ${furo.toFixed(1)}% ≤ 26% 且立直率 ${reach.toFixed(1)}% ≥ 19.5%`, ""]);
  else if (furo >= 30.0 && furo < 36.0) tags.push(["#中度副露型", `副露率 ${furo.toFixed(1)}%（30%–36%）`, ""]);

  if (avgWin != null && avgWin >= 6800) tags.push(["#高打点重炮型", `平均和了点 ${Math.round(avgWin)} ≥ 6800`, "is-good"]);
  else if (avgWin != null && avgWin <= 5800) tags.push(["#速攻小和型", `平均和了点 ${Math.round(avgWin)} ≤ 5800`, ""]);

  if (avgDeal != null && avgDeal >= 5500) tags.push(["#放铳偏贵", `平均铳点 ${Math.round(avgDeal)} ≥ 5500`, "is-warn"]);
  if (t.kyoku >= 50 && (t.bombed / t.kyoku) * 100 >= 1.5) {
    tags.push(["#被炸体质", `被炸 ${t.bombed} 次（${((t.bombed / t.kyoku) * 100).toFixed(1)}% ≥ 1.5%）`, "is-warn"]);
  }

  // 同时找出当前筛选下的四维短板（决策数 ≥ 20 且一致率最低）
  const skTotals = { heqie: [0, 0], furo: [0, 0], riichi: [0, 0], defense: [0, 0] };
  for (const g of rows) {
    if (!g.skills) continue;
    for (const [k] of SKILL_META) {
      const cell = g.skills[k];
      if (!cell) continue;
      skTotals[k][0] += cell[0] || 0;
      skTotals[k][1] += cell[1] || 0;
    }
  }
  let worstKey = null;
  let worstRate = Infinity;
  for (const [k] of SKILL_META) {
    const [d, m] = skTotals[k];
    if (d >= 20 && m / d < worstRate) {
      worstRate = m / d;
      worstKey = k;
    }
  }

  if (!tags.length && !worstKey) {
    host.hidden = true;
    host.replaceChildren();
    return;
  }

  const tagHtml = tags
    .map(([label, title, cls]) => `<span class="style-tag ${cls}" title="${title}">${label}</span>`)
    .join("");
  const worstMeta = worstKey ? SKILL_META.find(([k]) => k === worstKey) : null;
  const weakHtml = worstMeta
    ? `<button type="button" class="style-weak" data-skill-jump="${worstKey}" title="点击直达复盘页查看该类恶手">四维短板：<b>${worstMeta[1]}</b> ${fmt.pct(worstRate * 100)} · 看恶手 →</button>`
    : "";

  host.hidden = false;
  host.innerHTML = `<div class="style-tags"><span class="style-label">牌风画像</span>${tagHtml || '<span class="dim">均衡型</span>'}</div>${weakHtml}`;
}

/* ------------------------------ 四维决策画像 ------------------------------ */

const SKILL_META = [
  ["heqie", "一般何切", "场上无人立直时的出牌选择。"],
  ["furo", "副露判断", "存在吃 / 碰 / 杠候选时的鸣牌或跳过决策。"],
  ["riichi", "立直判断", "听牌出现立直候选时的立直或默听决策。"],
  ["defense", "面对立直防守", "他家已立直且本人未听牌时的弃和或对攻选择。"],
];

export function renderSkillProfile(rows) {
  const host = document.getElementById("skillStats");
  const hint = document.getElementById("skillHint");
  const tabs = document.getElementById("skillTabs");
  const trendWrap = document.getElementById("skillTrendWrap");
  if (!host) return;

  if (tabs) {
    tabs.querySelectorAll(".sub-tab").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.stab === state.skillTab)
    );
  }
  const showTrend = state.skillTab === "trend";
  host.hidden = showTrend;
  if (trendWrap) trendWrap.hidden = !showTrend;

  const totals = {
    heqie: [0, 0, 0, 0, 0, 0, 0],
    furo: [0, 0, 0, 0, 0, 0, 0],
    riichi: [0, 0, 0, 0, 0, 0, 0],
    defense: [0, 0, 0, 0, 0, 0, 0],
  };
  let gamesWithSkills = 0;
  for (const g of rows) {
    if (!g.skills) continue;
    gamesWithSkills += 1;
    for (const [k] of SKILL_META) {
      const cell = g.skills[k];
      if (!cell) continue;
      const dCnt = cell[0] || 0;
      totals[k][0] += dCnt;
      totals[k][1] += cell[1] || 0;
      totals[k][2] += cell[2] || 0;
      // 恶手率分母只统计回填了 blunders 列（长度 >= 4）的对局，防止 404 过期老行稀释分母
      if (cell.length >= 4 && cell[3] != null) {
        totals[k][3] += dCnt;
        totals[k][4] += cell[3] || 0;
      }
      if (cell.length >= 6) {
        totals[k][5] += cell[4] || 0;
        totals[k][6] += cell[5] || 0;
      }
    }
  }
  const sumD = Object.values(totals).reduce((a, c) => a + c[0], 0);
  if (hint) hint.textContent = sumD ? `${gamesWithSkills} 局 · ${fmt.int(sumD)} 次决策` : "";
  if (!sumD) {
    host.innerHTML = `<div class="empty">暂无四维决策画像（仅未过期的近期报告可通过 python -m majoul decisions --refresh 免费回填）。</div>`;
    return;
  }

  // 找出决策数 ≥ 20 且一致率最低的一项标为短板（红字提示）
  let worstKey = null;
  let worstRate = Infinity;
  for (const [k] of SKILL_META) {
    const [d, m] = totals[k];
    if (d >= 20) {
      const r = m / d;
      if (r < worstRate) {
        worstRate = r;
        worstKey = k;
      }
    }
  }

  const formatSkillBias = (k, overAct, underAct) => {
    if ((k !== "furo" && k !== "riichi") || overAct + underAct < 3) return "";
    const share = overAct / (overAct + underAct);
    if (k === "furo") {
      if (share >= 0.6) return `偏激进副露（过鸣 ${overAct} / 漏鸣 ${underAct}）`;
      if (share <= 0.4) return `偏门清保守（漏鸣 ${underAct} / 过鸣 ${overAct}）`;
      return `鸣牌双向波动（过鸣 ${overAct} / 漏鸣 ${underAct}）`;
    }
    if (share >= 0.6) return `偏激进立直（过立 ${overAct} / 漏立 ${underAct}）`;
    if (share <= 0.4) return `偏默听保守（漏立 ${underAct} / 过立 ${overAct}）`;
    return `立直双向波动（过立 ${overAct} / 漏立 ${underAct}）`;
  };

  const cardsHtml = SKILL_META.map(([k, label, desc]) => {
    const [d, m, ql, blDecs, blCnt, ovCnt, unCnt] = totals[k];
    const rate = d ? (m / d) * 100 : null;
    const avgLoss = d ? ql / d : null;
    const blRate = blDecs ? (blCnt / blDecs) * 100 : null;
    const cls = k === worstKey ? "neg" : "";
    const blTxt = blRate !== null ? `恶手率 ${fmt.pct(blRate)} · ` : "";
    const sub = d ? `${blTxt}均 Q 损 ${avgLoss.toFixed(3)} · ${fmt.int(d)} 次` : "无样本";
    const biasTxt = formatSkillBias(k, ovCnt, unCnt);
    const biasHtml = biasTxt ? `<small class="skill-bias">${biasTxt}</small>` : "";
    const weakBadge = k === worstKey ? `<i class="skill-weak-badge">短板</i>` : "";
    const goHtml = d ? `<span class="skill-go-row"><span class="skill-go">看恶手 →</span></span>` : "";
    return `<div class="sum-item skill-item${k === worstKey ? " is-weak" : ""}" data-skill-jump="${k}">` +
      `<div class="skill-head"><span>${tip(label, desc)}</span>${weakBadge}</div>` +
      `<b class="${cls}">${fmt.pct(rate)}</b>` +
      biasHtml +
      `<em class="eff-sub">${sub}</em>` +
      goHtml +
      `</div>`;
  }).join("");
  host.innerHTML = `<div class="eff-grid eff-grid--4">${cardsHtml}</div>`;
}

/* ------------------------------ 坐席顺位对照 ------------------------------ */

const SEAT_NAMES = ["东起", "南起", "西起", "北起"];

export function renderSeatStats(rows) {
  const host = document.getElementById("seatStats");
  const hint = document.getElementById("seatHint");
  if (!host) return;

  const usable = rows.filter((g) => g.seat != null && g.seat >= 0 && g.seat <= 3 && g.rank >= 1 && g.rank <= 4);
  const bySeat = [0, 1, 2, 3].map((s) => usable.filter((g) => g.seat === s));
  const minSeat = Math.min(...bySeat.map((arr) => arr.length));
  if (hint) hint.textContent = usable.length ? `${usable.length} 局（每席 ${bySeat.map((a) => a.length).join("/")}）` : "";
  if (minSeat < 25) {
    host.innerHTML = `<div class="empty">各坐席至少需 25 局（当前最少 ${minSeat} 局）</div>`;
    return;
  }

  const items = [0, 1, 2, 3].map((seat) => {
    const sub = bySeat[seat];
    const n = sub.length;
    const avg = n ? mean(sub.map((g) => g.rank)) : null;
    const r1 = n ? (sub.filter((g) => g.rank === 1).length / n) * 100 : null;
    const r4 = n ? (sub.filter((g) => g.rank === 4).length / n) * 100 : null;
    const cls = avg == null ? "" : avg < 2.5 ? "pos" : avg > 2.5 ? "neg" : "";
    return [
      SEAT_NAMES[seat],
      fmt.num(avg, 3),
      `${n} 局 · 一位 ${fmt.pct(r1)} · 四位 ${fmt.pct(r4)}`,
      cls,
    ];
  });
  host.innerHTML = `<div class="eff-grid eff-grid--4">${items.map(effItem).join("")}</div>`;
}


/* ------------------------------ 表格 ------------------------------ */

const tableCollator = new Intl.Collator("zh-CN", { numeric: true, sensitivity: "base" });

export function renderTable(rows) {
  const tbody = document.querySelector("#gamesTable tbody");
  const q = state.search.trim().toLowerCase();
  let list = rows;

  if (q) {
    const rankCn = ["", "一位", "二位", "三位", "四位"];
    list = rows.filter((g) => {
      const hay = [
        g.startTime || "",
        g.uuid || "",
        roomName(g),
        g.dan ? danLabel(g.dan) : "",
        g.dan || "",
        rankCn[g.rank] || "",
        g.rank ? `${g.rank}位` : "",
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }

  const { key, asc } = state.sort;
  // 房间按中文名排序，不按内部代码：代码的字母序在这里没有意义。
  // 和了/放铳按比率排序而不是按次数：局数不同的两局，「和了 3 次」不可比。
  const valueOf = (g) => {
    if (key === "room") return roomName(g);
    if (key === "agariRate") return g.kyoku ? g.agari / g.kyoku : null;
    if (key === "houjuuRate") return g.kyoku ? (g.houjuuHands ?? g.houjuu ?? 0) / g.kyoku : null;
    return g[key];
  };
  list = list.toSorted((a, b) => {
    const va = valueOf(a);
    const vb = valueOf(b);
    if (va === null && vb === null) return 0;
    if (va === null) return 1;
    if (vb === null) return -1;
    if (typeof va === "number" && typeof vb === "number") return asc ? va - vb : vb - va;
    return asc ? tableCollator.compare(String(va), String(vb)) : tableCollator.compare(String(vb), String(va));
  });

  document.getElementById("tableCount").textContent = `${list.length} / ${rows.length} 局`;

  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="11" class="empty">没有匹配的对局</td></tr>`;
  } else {
    tbody.innerHTML = list
      .map((g) => {
        const scoreCls = (g.scoreDelta || 0) >= 0 ? "pos" : "neg";
        const ptCls = g.pt == null ? "" : g.pt >= 0 ? "pos" : "neg";
        const ptCell = g.dan
          ? `<span class="dim">${danLabel(g.dan)}</span> <span class="${ptCls}">${g.pt == null ? "-" : fmt.signed(g.pt)}</span>`
          : "-";
        const hasK = g.kyoku > 0;
        const pct = (v) => (hasK ? `${((v / g.kyoku) * 100).toFixed(0)}%` : "-");
        return `<tr>
          <td>${fmt.date(g.startTime)}</td>
          <td>${roomName(g)}</td>
          <td><i class="rank-tag rank-${g.rank}">${g.rank}</i></td>
          <td class="num">${ptCell}</td>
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
    const active = th.dataset.sort === key;
    th.classList.toggle("is-sorted", active);
    th.classList.toggle("asc", active && asc);
    if (active) th.setAttribute("aria-sort", asc ? "ascending" : "descending");
    else th.removeAttribute("aria-sort");
  });
}

/* ------------------------------ 逐手复盘 ------------------------------ */

// 纯 CSS 麻将牌面渲染：零图片依赖，离线 report.html 同样清晰可读。
const KIND_LABEL = { heqie: "何切", furo: "副露", riichi: "立直", defense: "防守" };
const HONOR_CN = { E: "东", S: "南", W: "西", N: "北", P: "白", F: "发", C: "中" };
const SUIT_CN = { m: "万", p: "筒", s: "索" };

function parseDiscardTile(actionText) {
  const m = String(actionText || "").match(/^打\s+([1-9][mps]r?|[ESWNPFC])/);
  return m ? m[1] : "";
}

function formatTileCode(code) {
  const isRed = code.endsWith("r");
  const base = isRed ? code.slice(0, -1) : code;
  if (/^[1-9][mps]$/.test(base)) {
    return `${isRed ? "赤" : ""}${base[0]}${SUIT_CN[base[1]]}`;
  }
  return HONOR_CN[base] || code;
}

// 统一中文牌面展示：把动作中的 9m / 5pr / S 转为 9万 / 赤5筒 / 南，避免手牌与文案记号割裂
function formatActionText(text) {
  return String(text || "").replace(/(?<![A-Za-z0-9])([1-9][mps]r?|[ESWNPFC])(?![A-Za-z0-9])/g, (_, code) =>
    formatTileCode(code)
  );
}

const WIND_CN = { E: "东·亲", S: "南", W: "西", N: "北" };

function renderTileSpan(code, extraCls = []) {
  const isRed = code.endsWith("r");
  const base = isRed ? code.slice(0, -1) : code;
  let suit = "z";
  let face = HONOR_CN[base] || base;
  if (/^[1-9][mps]$/.test(base)) {
    suit = base[1];
    face = `${base[0]}${SUIT_CN[suit]}`;
  }
  const cls = ["tile", `suit-${suit}`, ...extraCls];
  if (isRed) cls.push("is-red");
  return `<span class="${cls.join(" ")}" title="${code}">${face}</span>`;
}

function renderContextBar(d) {
  const parts = [];
  if (d.jikaze) {
    const isOya = d.jikaze === "E";
    parts.push(`<span class="ctx-wind${isOya ? " is-oya" : ""}">${WIND_CN[d.jikaze] || d.jikaze}</span>`);
  }
  if (d.kyokuRank != null && d.kyokuScore != null) {
    parts.push(`<span>${d.kyokuRank}位 ${fmt.int(d.kyokuScore)}</span>`);
  }
  const doras = String(d.dora || "").trim().split(/\s+/).filter(Boolean);
  if (doras.length) {
    parts.push(`<span class="ctx-dora">宝牌指示 ${doras.map((c) => renderTileSpan(c, ["tile-sm"])).join("")}</span>`);
  }
  if (d.tilesLeft != null) {
    parts.push(`<span class="ctx-left${d.tilesLeft <= 14 ? " is-low" : ""}">余 ${d.tilesLeft} 枚</span>`);
  }
  if (d.furiten) {
    parts.push(`<span class="ctx-furiten">振听</span>`);
  }
  if (d.oppRiichi > 0) {
    parts.push(`<span class="ctx-riichi">${d.oppRiichi}家立直</span>`);
  }
  return parts.length ? `<div class="dec-ctx">${parts.join('<span class="ctx-sep">·</span>')}</div>` : "";
}

const MELD_CN = { chi: "吃", pon: "碰", daiminkan: "大明杠", kakan: "加杠", ankan: "暗杠" };

function renderMeldsHtml(fuurosStr) {
  const raw = String(fuurosStr || "").trim();
  if (!raw) return "";
  const groups = raw
    .split(";")
    .map((g) => g.trim())
    .filter(Boolean)
    .map((group) => {
      const sep = group.indexOf(":");
      if (sep <= 0) return "";
      const type = group.slice(0, sep).trim();
      const tokens = group
        .slice(sep + 1)
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean)
        .map((tok) => (tok.startsWith("*") ? { code: tok.slice(1), called: true } : { code: tok, called: false }));
      if (!tokens.length) return "";
      const title = MELD_CN[type] || type;
      if (type === "ankan" && tokens.length === 4) {
        // 暗杠：把可能存在的赤宝牌放到中间亮牌位置，两侧画牌背
        const sorted = tokens.toSorted((a, b) => (b.code.endsWith("r") ? 1 : 0) - (a.code.endsWith("r") ? 1 : 0));
        const inner = [
          `<span class="tile tile-back" title="${title} ${tokens[0].code}"></span>`,
          renderTileSpan(sorted[0].code),
          renderTileSpan(sorted[1].code),
          `<span class="tile tile-back" title="${title} ${tokens[0].code}"></span>`,
        ].join("");
        return `<span class="meld-group" title="${title}">${inner}</span>`;
      }
      if (type === "kakan" && tokens.length === 4 && tokens[0].called && tokens[1].called) {
        const stack = `<span class="meld-kakan">${renderTileSpan(tokens[0].code, ["is-kakan"])}${renderTileSpan(tokens[1].code, ["is-kakan"])}</span>`;
        const rest = tokens.slice(2).map((t) => renderTileSpan(t.code)).join("");
        return `<span class="meld-group" title="${title}">${stack}${rest}</span>`;
      }
      const tiles = tokens
        .map((t) => renderTileSpan(t.code, t.called ? ["is-called"] : []))
        .join("");
      return `<span class="meld-group" title="${title}">${tiles}</span>`;
    })
    .filter(Boolean);
  return groups.length ? `<div class="meld-row">${groups.join("")}</div>` : "";
}

function parseCandidates(candStr) {
  return String(candStr || "")
    .split(";")
    .map((s) => s.trim())
    .filter(Boolean)
    .map((entry) => {
      const [act, probRaw, dqRaw] = entry.split("|");
      const prob = Number(probRaw);
      const dq = Number(dqRaw);
      return act
        ? {
            act: act.trim(),
            prob: Number.isFinite(prob) ? prob : 0,
            dq: Number.isFinite(dq) ? dq : 0,
          }
        : null;
    })
    .filter(Boolean);
}

function renderCandidatesBar(d, pickedText = null) {
  const list = parseCandidates(d.candidates);
  if (!list.length) return "";
  const actNorm = quizNormAction(d.actual);
  const pickNorm = pickedText ? quizNormAction(pickedText) : "";
  const rows = list
    .map((c, idx) => {
      const cNorm = quizNormAction(c.act);
      const isBest = idx === 0;
      const isActual = Boolean(actNorm && cNorm === actNorm);
      const isPick = Boolean(pickNorm && pickNorm !== actNorm && cNorm === pickNorm);
      const badges = [];
      if (isBest) badges.push('<i class="cand-tag is-best">荐</i>');
      if (isActual) badges.push('<i class="cand-tag is-act">实</i>');
      if (isPick) badges.push('<i class="cand-tag is-pick">选</i>');
      const barCls = isBest ? "is-best" : isActual || isPick ? "is-act" : "";
      const width = Math.max(1.5, Math.min(100, c.prob)).toFixed(1);
      const dqTxt = isBest ? "最优" : `ΔQ ${c.dq > 0 ? "+" : ""}${c.dq.toFixed(3)}`;
      return `<div class="cand-row${isBest ? " is-top" : ""}">` +
        `<span class="cand-act">${formatActionText(c.act)}${badges.join("")}</span>` +
        `<span class="cand-track"><span class="cand-fill ${barCls}" style="width:${width}%"></span></span>` +
        `<span class="cand-num"><b>${c.prob.toFixed(1)}%</b><em>${dqTxt}</em></span>` +
        `</div>`;
    })
    .join("");
  return `<div class="cand-list">${rows}</div>`;
}

function renderTiles(tehai, actualText, expectedText, { quizMode = false, pickIdx = null } = {}) {
  const raw = String(tehai || "").trim().split(/\s+/).filter(Boolean);
  if (!raw.length) return `<div class="dec-hand">手牌 -</div>`;
  const actTile = parseDiscardTile(actualText);
  const expTile = parseDiscardTile(expectedText);
  const sameHit = quizMode && quizNormAction(actualText) === quizNormAction(expectedText);

  let actIdx = -1;
  let expIdx = -1;
  if (sameHit) {
    if (expTile) {
      expIdx = pickIdx != null && raw[pickIdx] === expTile ? pickIdx : raw.indexOf(expTile);
    }
  } else {
    if (actTile) {
      actIdx = quizMode && pickIdx != null && raw[pickIdx] === actTile ? pickIdx : raw.indexOf(actTile);
    }
    if (expTile) {
      expIdx = raw.findIndex((c, idx) => c === expTile && idx !== actIdx);
      if (expIdx === -1) expIdx = raw.indexOf(expTile);
    }
  }

  const html = raw
    .map((code, idx) => {
      const extra = [];
      if (idx === actIdx) extra.push("is-actual");
      if (idx === expIdx) extra.push("is-expected");
      return renderTileSpan(code, extra);
    })
    .join("");
  const hasMarks = actIdx !== -1 || expIdx !== -1;
  const legendHtml = hasMarks
    ? `<span class="tile-legend" aria-hidden="true">` +
      (expIdx !== -1 ? `<span><i class="tl-dot is-exp"></i>推荐</span>` : "") +
      (actIdx !== -1 ? `<span><i class="tl-dot is-act"></i>${quizMode ? "所选" : "实打"}</span>` : "") +
      `</span>`
    : "";
  return `<div class="tile-row">${html}${legendHtml}</div>`;
}

const QUIZ_STORAGE_KEY = "majoul.quiz.v1";

function quizStorageKey() {
  const scope = state.dataset?.player?.sapkId || state.datasetFile || "default";
  return `${QUIZ_STORAGE_KEY}:${scope}`;
}

export function loadQuizStore() {
  try {
    const raw = JSON.parse(localStorage.getItem(quizStorageKey()) || "{}");
    return {
      wrong: raw && typeof raw.wrong === "object" && raw.wrong ? raw.wrong : {},
      right: Number(raw?.right) || 0,
      total: Number(raw?.total) || 0,
    };
  } catch {
    return { wrong: {}, right: 0, total: 0 };
  }
}

export function saveQuizStore(store) {
  try {
    localStorage.setItem(quizStorageKey(), JSON.stringify(store));
  } catch {
    // 隐私模式忽略
  }
}

export function quizNormAction(text) {
  return String(text || "").replace(/（摸切）$/, "").trim();
}

function renderQuiz(withDec, kindOk, kyokuName, host, hint, note) {
  const store = loadQuizStore();
  const fullPool = [];
  for (const g of withDec) {
    for (const d of g.decisions || []) {
      if (kindOk(d)) fullPool.push({ d, g, key: `${g.uuid}:${d.kyoku}:${d.honba}:${d.junme}` });
    }
  }
  fullPool.sort((a, b) => {
    const qa = a.d.qLoss ?? -1;
    const qb = b.d.qLoss ?? -1;
    if (qb !== qa) return qb - qa;
    return (b.d.confidence || 0) - (a.d.confidence || 0);
  });

  if (state.quizShuffle && fullPool.length > 1) {
    let seed = (state.quizSeed || 1) >>> 0;
    const nextRand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    for (let i = fullPool.length - 1; i > 0; i -= 1) {
      const j = Math.floor(nextRand() * (i + 1));
      [fullPool[i], fullPool[j]] = [fullPool[j], fullPool[i]];
    }
  }

  const wrongInPool = fullPool.filter((x) => store.wrong[x.key]);
  // 「只练错题」答对本题后，保留本题在当前视口直到点「下一题」，避免刚答对就跳题看不到解析
  const pool = state.quizOnlyWrong
    ? fullPool.filter((x) => store.wrong[x.key] || (state.quizPick !== null && x.key === state.quizKey))
    : fullPool;
  const accTxt = store.total ? `${((store.right / store.total) * 100).toFixed(1)}%（${store.right}/${store.total}）` : "尚未作答";
  const barHtml = `<div class="quiz-bar">
    <span>题库 <b>${pool.length}</b> 题 · 累计正确率 <b>${accTxt}</b> · 错题 <b>${wrongInPool.length}</b></span>
    <span class="quiz-bar-actions">
      <button type="button" class="chip${state.quizShuffle ? " is-active" : ""}" data-quiz-shuffle="1">${state.quizShuffle ? "随机出题" : "按痛度排序"}</button>
      <button type="button" class="chip${state.quizOnlyWrong ? " is-active" : ""}" data-quiz-wrong-only="1">只练错题 (${wrongInPool.length})</button>
      <button type="button" class="chip" data-quiz-reset="1">重置记录</button>
    </span>
  </div>`;

  if (!pool.length) {
    host.innerHTML =
      barHtml +
      `<div class="empty">${
        state.quizOnlyWrong
          ? store.total > 0
            ? "当前筛选下的错题已全部攻克！点击上方「只练错题」可切回全部题库。"
            : "当前筛选下暂无错题，点上方按钮切回全部题库。"
          : "当前类型下没有可练习的题目"
      }</div>`;
    if (hint) hint.textContent = "盲测练习 · 0 题";
    if (note) note.textContent = "点击手牌或动作按钮作答 · 支持键盘 ← / → 切题";
    return;
  }

  const idx = ((state.quizIdx % pool.length) + pool.length) % pool.length;
  state.quizIdx = idx;
  const { d, g, key } = pool[idx];
  const answered = state.quizPick !== null && state.quizKey === key;
  const expNorm = quizNormAction(d.expected);
  const pickNorm = answered ? quizNormAction(state.quizPick) : "";
  const isOk = answered && pickNorm === expNorm;
  const kLbl = KIND_LABEL[d.kind] || "";
  const kBadge = kLbl ? `<span class="dec-kind">${kLbl}</span>` : "";

  // 渲染手牌 + 右侧副露牌姿：未作答时门清手牌可点击、副露仅展示不可点；作答后标红绿框
  const meldsHtml = renderMeldsHtml(d.fuuros);
  const closedHtml = answered
    ? renderTiles(d.tehai, state.quizPick, d.expected, { quizMode: true, pickIdx: state.quizTileIdx })
    : `<div class="tile-row">${String(d.tehai || "")
        .trim()
        .split(/\s+/)
        .filter(Boolean)
        .map((code, tIdx) => `<button type="button" class="tile-btn" data-quiz-pick="打 ${code}" data-quiz-tidx="${tIdx}" data-quiz-key="${key}" data-quiz-exp="${expNorm}">${renderTileSpan(code, ["is-clickable"])}</button>`)
        .join("")}</div>`;
  const tilesHtml = meldsHtml ? `<div class="hand-line">${closedHtml}${meldsHtml}</div>` : closedHtml;

  // 若推荐、实战或 Top 3 候选包含非打牌动作（立直 / 碰 / 吃 / 过 / 和了等），补充对应动作按钮
  const nonDiscard = [];
  const candActs = parseCandidates(d.candidates).map((c) => c.act);
  for (const act of [d.expected, d.actual, ...candActs]) {
    const norm = quizNormAction(act);
    if (norm && !norm.startsWith("打 ") && !nonDiscard.includes(norm)) nonDiscard.push(norm);
  }
  if (nonDiscard.length === 1 && !nonDiscard.includes("过")) nonDiscard.push("过");
  if ((d.kyoku + d.junme) % 2 === 1) nonDiscard.reverse();

  const extraBtns =
    !answered && nonDiscard.length
      ? `<div class="quiz-actions">${nonDiscard
          .map(
            (act) =>
              `<button type="button" class="quiz-act-btn" data-quiz-pick="${act}" data-quiz-key="${key}" data-quiz-exp="${expNorm}">${formatActionText(act)}</button>`
          )
          .join("")}</div>`
      : "";

  const verdictHtml = answered
    ? `${renderCandidatesBar(d, state.quizPick)}
      <div class="quiz-verdict ${isOk ? "is-ok" : "is-err"}">
        <b>${isOk ? "✓ 命中 Mortal 推荐" : "✗ 与推荐不同"}</b>
        <span>你的选择：${formatActionText(state.quizPick)} · 实战：${formatActionText(d.actual)} · 推荐：<b>${formatActionText(d.expected)}</b>${
          d.qLoss != null ? ` · Q 损 −${Number(d.qLoss).toFixed(3)}` : ""
        }${d.confidence != null ? ` · 把握 ${fmt.pct(d.confidence * 100, 1)}` : ""}</span>
      </div>
      <div class="quiz-foot">
        <span class="dim">${fmt.date(g.startTime)} · ${roomName(g)} · ${g.rank}位 · <button type="button" class="row-link" data-review="${g.uuid}">看本局复盘</button>${
          g.reportUrl ? ` · <a href="${g.reportUrl}" target="_blank" rel="noreferrer">完整报告</a>` : ""
        }</span>
        <span class="quiz-foot-actions">
          <button type="button" class="ghost-btn" data-quiz-prev="1" title="快捷键：←">← 上一题</button>
          <button type="button" class="quiz-next" data-quiz-next="1" title="快捷键：空格 / 回车 / →">下一题 →</button>
        </span>
      </div>`
    : `<div class="quiz-foot">
        <span class="quiz-prompt">请点击上方手牌${nonDiscard.length ? "或下方动作按钮" : ""}选择你的打法</span>
        <span class="quiz-foot-actions">
          <button type="button" class="ghost-btn" data-quiz-prev="1" title="快捷键：←">← 上一题</button>
          <button type="button" class="ghost-btn" data-quiz-skip="1">跳过 →</button>
        </span>
      </div>`;

  host.innerHTML =
    barHtml +
    `<div class="decision-row quiz-card">
      <div class="dec-head">
        <b>第 ${idx + 1} / ${pool.length} 题 · ${kyokuName(d.kyoku, d.honba)} · 第 ${d.junme} 巡</b>
        <span class="dec-badges">${kBadge}<span>向听 ${d.shanten ?? "-"}</span></span>
      </div>
      ${renderContextBar(d)}
      ${tilesHtml}
      ${extraBtns}
      ${verdictHtml}
    </div>`;

  if (hint) hint.textContent = `盲测练习 · 第 ${idx + 1}/${pool.length} 题`;
  if (note) note.textContent = "按 Q 值损失由重到轻出题 · 点击手牌作答，错题自动记入本地";
}

export function renderDecisions(rows) {
  const select = document.getElementById("decisionGame");
  const picker = document.getElementById("reviewPicker");
  const host = document.getElementById("decisionList");
  const hint = document.getElementById("decisionHint");
  const meta = document.getElementById("decisionMeta");
  const note = document.getElementById("decisionNote");
  const modeTabs = document.getElementById("reviewTabs");
  const kindHost = document.getElementById("reviewKindFilter");
  if (!select || !host) return;

  if (modeTabs) {
    modeTabs.querySelectorAll(".sub-tab").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.rmode === state.reviewMode)
    );
  }
  if (kindHost) {
    kindHost.querySelectorAll(".chip").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.rkind === state.reviewKind)
    );
  }

  const withDec = rows.filter((g) => (g.decisions || []).length);
  if (!withDec.length) {
    if (picker) picker.hidden = true;
    select.innerHTML = `<option value="">当前筛选下无逐手数据</option>`;
    host.innerHTML = `<div class="empty">当前筛选下没有可复盘的偏离决策</div>`;
    if (meta) meta.textContent = "";
    if (note) note.textContent = "逐手摘要来自 Mortal 报告 JSON，运行 python -m majoul decisions 可回填，不消耗代解额度。";
    return;
  }

  const kyokuName = (k, h) => {
    const v = k || 0;
    return `${["东", "南", "西", "北"][Math.floor(v / 4)]}${(v % 4) + 1}局${h ? ` · ${h}本场` : ""}`;
  };

  const kindOk = (d) => state.reviewKind === "all" || d.kind === state.reviewKind;

  if (state.reviewMode === "quiz") {
    if (picker) picker.hidden = true;
    renderQuiz(withDec, kindOk, kyokuName, host, hint, note);
    return;
  }

  const cardHtml = (d, game = null) => {
    const kLbl = KIND_LABEL[d.kind] || "";
    const kBadge = kLbl ? `<span class="dec-kind">${kLbl}</span>` : "";
    const qTxt = d.qLoss != null ? `<span class="dec-qloss">Q 损 −${Number(d.qLoss).toFixed(3)}</span>` : "";
    const gMeta = game
      ? `<span class="dim">${fmt.date(game.startTime)} · ${roomName(game)} · ${game.rank}位</span>` +
        (game.reportUrl ? ` · <a href="${game.reportUrl}" target="_blank" rel="noreferrer">报告</a>` : "")
      : "";
    const meldsHtml = renderMeldsHtml(d.fuuros);
    const closedHtml = renderTiles(d.tehai, d.actual, d.expected);
    const handHtml = meldsHtml ? `<div class="hand-line">${closedHtml}${meldsHtml}</div>` : closedHtml;
    const candsHtml = renderCandidatesBar(d);
    return `<div class="decision-row">
      <div class="dec-head">
        <b>${kyokuName(d.kyoku, d.honba)} · 第 ${d.junme} 巡</b>
        <span class="dec-badges">${kBadge}${qTxt}<span>向听 ${d.shanten ?? "-"} · 把握 ${d.confidence === null ? "-" : fmt.pct(d.confidence * 100, 1)}</span></span>
      </div>
      ${gMeta ? `<div class="dec-meta">${gMeta}</div>` : ""}
      ${renderContextBar(d)}
      ${handHtml}
      ${candsHtml}
      ${
        candsHtml
          ? ""
          : `<div class="dec-actions">
              <span class="actual">实际 ${formatActionText(d.actual)}</span>
              <span class="expected">建议 ${formatActionText(d.expected)}</span>
            </div>`
      }
    </div>`;
  };

  if (state.reviewMode === "global") {
    if (picker) picker.hidden = true;
    const pool = [];
    for (const g of withDec) {
      for (const d of g.decisions || []) {
        if (kindOk(d)) pool.push({ d, g });
      }
    }
    pool.sort((a, b) => {
      const qa = a.d.qLoss ?? -1;
      const qb = b.d.qLoss ?? -1;
      if (qb !== qa) return qb - qa;
      return (b.d.confidence || 0) - (a.d.confidence || 0);
    });
    const top = pool.slice(0, 30);
    const shown = state.reviewExpanded ? top : top.slice(0, 10);
    const moreBtn =
      top.length > 10
        ? `<button type="button" class="review-more" data-review-expand="1">${
            state.reviewExpanded ? "收起为前 10 条" : `展开其余 ${top.length - 10} 条（共 Top ${top.length}）`
          }</button>`
        : "";
    host.innerHTML = shown.length
      ? shown.map(({ d, g }) => cardHtml(d, g)).join("") + moreBtn
      : `<div class="empty">当前类型下没有匹配的偏离决策</div>`;
    if (hint) hint.textContent = `跨 ${withDec.length} 局 · Top ${top.length} 恶手`;
    if (note) note.textContent = `每局取前 3 条汇总 · 按 Q 值损失排序`;
    return;
  }

  if (picker) picker.hidden = false;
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

  const allDec = chosen.decisions || [];
  const list = allDec.filter(kindOk);
  if (meta) {
    const countTxt =
      state.reviewKind === "all"
        ? `${list.length} 次偏离`
        : `显示 ${list.length} / 共 ${allDec.length} 次偏离`;
    meta.innerHTML =
      countTxt +
      (chosen.reportUrl ? ` · <a href="${chosen.reportUrl}" target="_blank" rel="noreferrer">查看完整报告</a>` : "");
  }

  host.innerHTML = list.length
    ? list.map((d) => cardHtml(d)).join("")
    : `<div class="empty">本局该类型下无偏离决策</div>`;

  if (hint) hint.textContent = `当前筛选下 ${withDec.length} 局有逐手摘要`;
  if (note) note.textContent = `每局最多 3 条 · 按 Q 值损失排序`;
}

/* ------------------------------ 视图调度 ------------------------------ */

/* ------------------------------ 段位分走势 ------------------------------ */

// 段位这一页固定吃全量，不跟筛选条走：段位分是连续累积的历史，截中间一段会造出
// 「从这个分数开始」的假起点，段起点与升段线也会跟着错位。筛选器只服务于
// 总览 / 趋势 / 对局 / 复盘 / 诊断这几页。

/* ------------------------ 段位三张卡（四麻三麻共用） ------------------------ */

// 安定段位卡。四麻与三麻共用同一段 DOM，只有「几位率」这一格按玩法取不同下标
// ——两边各写一份的后果是字段名、顺序、字号慢慢走形，两张页面并排看就对不上。
function stableCardHtml(stable, { seat, latestDan }) {
  const rates = stable.rates || [];
  const idx = seat === "三位" ? 2 : 3;
  const sub = stable.saturated
    ? "按当前顺位率一直打，已超出段位表上限"
    : stable.belowFloor
      ? "按当前顺位率，这个房间的每一级都在掉分"
      : "长期稳定到的段位";
  const ladder = (stable.ladder || [])
    .map((x) => `${x.label} ${x.expected > 0 ? "+" : ""}${x.expected}`)
    .join(" · ");
  return `
    <div class="stable-main">
      <div class="stable-value">${stable.label}</div>
      <div class="stable-sub">${sub}</div>
    </div>
    <div class="stable-grid">
      <div><span>样本</span><b>${stable.games} 局</b></div>
      <div><span>${seat}率</span><b>${((rates[idx] ?? 0) * 100).toFixed(1)}%</b></div>
      ${stable.saturated ? `<div><span>漂移</span><b>+${stable.drift} pt/局</b></div>` : ""}
      ${stable.gamesToKonten ? `<div><span>到魂天</span><b>约 ${stable.gamesToKonten} 局</b></div>` : ""}
      <div><span>范围末段位</span><b>${latestDan || "-"}</b></div>
    </div>
    <div class="stable-comp">各段期望：${ladder}</div>
  `;
}

// 样本不够时的空态。房间由段位决定却局数不足，要说清「不是算不出，是还没打到」，
// 否则会被读成功能坏了。
function stableMissing({ have, room, variant, latestDan, fellBack, picked }) {
  const label = roomLabel(room, variant);
  if (fellBack) {
    const pickedLabel = roomLabel(picked, variant);
    return {
      title: `${pickedLabel}低于当前段位 ${latestDan || "-"} 的主场（${label}），无法用该房间推算`,
      note: `请切回「全部」或 ${label} 查看安定段位。`,
    };
  }
  return {
    title: `当前筛选只有 ${have} 局${label}对局，不足 ${SMALL_SAMPLE} 局`,
    note: `逐级搜索至少要 ${SMALL_SAMPLE} 局同房间对局，否则每一级的期望都由一两局决定。`,
  };
}

export function renderStableLevel(rows, opts = {}) {
  // 四麻三麻共用同一张卡：段位表、罚分、房间规则都从数据集 constants 取。
  // rows 是**筛选后**的对局——这张卡就是要有「换个时间范围换一个结论」的能力，
  // 与上方固定吃全量的走势图分工不同。
  const ids = { host: "stableCard", note: "stableNote", ...(opts.ids || {}) };
  const variant = opts.variant || "4p";
  const seat = opts.seat || "四位";
  const host = document.getElementById(ids.host);
  const note = document.getElementById(ids.note);
  if (!host) return;

  // 段位定得出房间就用它；定不出时退到这批对局里局数最多的房间。
  // 跨房间仍沿用同一组顺位率，不加折减，所以结果是上界，不是预测。
  const tally = new Map();
  for (const g of rows) tally.set(g.room, (tally.get(g.room) || 0) + 1);
  const byCount =
    [...tally.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || state.dataset?.rankPoints?.mainRoom;

  // 房间最终由段位决定：豪/圣只能打玉之间，杰只能打金之间。只看局数会在
  // 「补抓了几局玉之间、段位已升到豪1」之后，拿金之间那批局去算豪1——
  // 金之间根本打不到豪1，结果会冒出「魂+」这种不可能的值。
  // 起点段位取**全量**最近一局的段位，不是筛选后那一局的：牌谱屋的 estimateStableLevel
  // 也从账号当前 level 出发。跟着筛选取会让「筛金之间 → 起点变杰3 → 金之间一路升到魂天」
  // 这种不存在的结论出来（金之间根本打不到魂天）。
  const latestRow = [...(state.games?.length ? state.games : rows)]
    .filter((g) => g.dan)
    .sort((a, b) => (a.startTime < b.startTime ? 1 : -1))[0];
  const c = state.dataset?.rankPoints?.constants;
  const major = latestRow && c?.danMajor ? c.danMajor[latestRow.dan.slice(0, 2)] : null;
  const needRoom = major && c?.levelRoom ? c.levelRoom[major] : null;
  // 房间合法性按 LEVEL_FLOOR 判，且不允许选低于主场的房间（圣可打玉/王座，豪不能拿金之间算魂天）
  const picked = state.filters.room;
  const pickedBase = picked ? picked.replace(/ East$/, "") : "";
  const pickedFloor = pickedBase && c?.levelFloor ? c.levelFloor[pickedBase] : null;
  const needFloor = needRoom && c?.levelFloor ? c.levelFloor[needRoom]?.[0] ?? 0 : 0;
  const pickedLegal = Boolean(
    picked && pickedFloor && major && pickedFloor[0] <= major && pickedFloor[0] >= needFloor
  );
  const fellBack = Boolean(picked && !pickedLegal && needRoom && roomLabel(picked, variant) !== roomLabel(needRoom, variant));
  const room = (pickedLegal ? picked : needRoom) || byCount;
  const stable = searchStableLevel(rows, room, variant);
  const latestDan = latestRow ? danLabel(latestRow.dan) : "-";
  const name = roomLabel(room, variant);

  if (!stable || stable.insufficient) {
    const have = stable?.games ?? 0;
    const reason = !rows.length ? "empty" : (stable?.reason || "room");
    if (reason !== "few") {
      const title = {
        empty: "当前筛选条件下没有对局",
        room: `「${name}」没有可用的段位表`,
        noFourth: `${have} 局${name}里没有${seat}局，期望值无解`,
      }[reason];
      host.innerHTML = `<div class="empty">${title}</div>`;
      if (note) {
        note.textContent = {
          empty: "放宽时间或房间筛选后再看。",
          room: "这个段位在牌谱屋的段位表里没有对应房间，无法逐级试算。",
          noFourth: `${seat}率为 0 时期望 pt 不随段位变化，搜索找不到零点。`,
        }[reason];
      }
      return;
    }
    const m = stableMissing({ have, room, variant, latestDan, fellBack, picked });
    host.innerHTML = `<div class="empty">${m.title}</div>`;
    if (note) note.textContent = m.note;
    return;
  }

  host.innerHTML = stableCardHtml(stable, { seat, latestDan });
  if (note) {
    note.textContent =
      `${stable.games} 局 ${name} · 末段位 ${latestDan}` +
      ` · 逐级搜索，顺位率沿用实测、未扣对手变强`;
  }
}

// 段位刻度卡。四麻与三麻共用：三麻传后端算好并对齐过末端的 segments，
// 不在这里重算——重算会丢掉末端对齐，刻度与走势又分叉。
export function renderCurrentSegment(rows, opts = {}) {
  const ids = { host: "segScale", hint: "currentSegHint", note: "lastSegmentNote", ...(opts.ids || {}) };
  const variant = opts.variant || "4p";
  const host = document.getElementById(ids.host);
  const hint = document.getElementById(ids.hint);
  const note = document.getElementById(ids.note);
  if (!host) return;
  const segs = opts.segments || computeSegments(rows);
  if (!segs.length) {
    // 筛空了和「这批对局没有段位列」是两件事：后者要补抓，前者只要放宽
    host.innerHTML = rows.length
      ? `<div class="empty">这些对局没有段位列。重新运行 python -m majoul crawl 可补抓。</div>`
      : `<div class="empty">这批数据里没有对局</div>`;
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
  const winDelta = Math.round(seg.endPoint - seg.startPoint); // 本段起始至今的涨跌

  // 横向标尺：起点在 50%（因为起始分=满点一半），当前位置按满点比例铺
  const pct = Math.max(0, Math.min(100, (cur / full) * 100));
  const startPct = (start / full) * 100;
  // 段内可能跨房间（三麻豪1 段就有金南 2 局 + 玉南 37 局）：
  // 只写主房间会把局数说多，所以跨房间时直接写「跨房间」
  const entries = Object.entries(seg.rooms || {}).sort((a, b) => b[1] - a[1]);
  const roomName = entries.length > 1 ? "跨房间" : roomLabel(entries[0]?.[0], variant);

  const isDemoteRisk = toDrop > 0 && start > 0 && cur < start * 0.6;
  const warnBadge = isDemoteRisk
    ? `<span class="seg-warn-badge">距掉段仅 ${fmt.int(toDrop)} pt · 注意保段</span>`
    : "";

  host.innerHTML = `
    <div class="seg-head">
      <div class="seg-dan">${seg.label}</div>
      <div class="seg-room">${roomName} · ${seg.games} 局</div>
      ${warnBadge}
    </div>
    <div class="seg-current${isDemoteRisk ? " is-warn" : ""}">${fmt.int(cur)} <small>段内分</small></div>
    <div class="seg-track">
      <div class="seg-fill${isDemoteRisk ? " is-warn" : ""}" style="width:${pct}%"></div>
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
  if (hint) hint.textContent = "最后一段 · 按连续段位合并";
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

export function threeDefaultRoom(data) {
  const rooms = data?.rooms || {};
  const games = data?.games || [];
  if (games.length) {
    const ordered = games.toSorted((a, b) => (a.startTime < b.startTime ? 1 : a.startTime > b.startTime ? -1 : 0));
    const south = ordered.find((g) => rooms[g.room] && !String(g.room).endsWith(" East"));
    if (south) return south.room;
    const any = ordered.find((g) => rooms[g.room]);
    if (any) return any.room;
  }
  return data?.defaultRoom || Object.keys(rooms)[0] || "";
}

export function threeRoomOf(data, room) {
  if (!room) return threeAll(data);
  return data?.rooms?.[room] || data?.rooms?.[threeDefaultRoom(data)] || null;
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

  const SUM_KEYS = new Set(["W立直", "役满", "放铳至立直", "放铳至副露"]);
  const MAX_KEYS = new Set(["最大累计番数"]);
  const keys = new Set(rooms.flatMap((r) => Object.keys(r.extended || {})));
  const extended = {};
  for (const k of keys) {
    if (SUM_KEYS.has(k)) {
      const vals = rooms.map((r) => r.extended?.[k]).filter((v) => v != null);
      extended[k] = vals.length ? vals.reduce((a, b) => a + b, 0) : null;
    } else if (MAX_KEYS.has(k)) {
      const vals = rooms.map((r) => r.extended?.[k]).filter((v) => v != null);
      extended[k] = vals.length ? Math.max(...vals) : null;
    } else {
      extended[k] = weighted((x) => x.extended?.[k] ?? null);
    }
  }
  const negativeRate = weighted((r) => r.negativeRate ?? null);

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

  const latest = games.toSorted((a, b) => (a.startTime < b.startTime ? 1 : a.startTime > b.startTime ? -1 : 0))[0];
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
    negativeRate,
    level: cur?.level || {},
    maxLevel: top?.maxLevel || {},
    extended,
    stable: null,
    isAll: true,
    roomCount: rooms.length,
    fromGames: games.length > 0,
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
            ["放铳率", threePct(e["放铳率"]), "", "neg", "放铳局 ÷ 对局数。三家时放铳代价比四麻更重。"],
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
      foot: t.isAll
        ? `${t.roomCount} 房间合计 · ${t.fromGames ? "逐局清单" : "聚合加权"}`
        : `${t.roomLabel} · 牌谱屋收录`,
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
  renderThreeBaseline(data, room);
}

export function renderThreeBaseline(data, room) {
  const card = document.getElementById("threeBaselineCard");
  const tbody = document.getElementById("threeBaselineBody");
  const hint = document.getElementById("threeBaselineHint");
  const note = document.getElementById("threeBaselineNote");
  const selectEl = document.getElementById("threeBaselineTarget");
  const colHead = document.getElementById("threeBaselineColHead");
  if (!card || !tbody) return;

  const bl = data?.baseline;
  const pickRoom = room || threeDefaultRoom(data);
  const baseRoomKey = pickRoom.replace(/ East$/, "");
  const t = data?.rooms?.[pickRoom] || data?.rooms?.[baseRoomKey] || null;
  const lvlId = t?.level?.id;
  let danCode = "";
  if (lvlId) {
    const major = Math.floor((lvlId % 10000) / 100);
    const minor = lvlId % 100;
    const prefix = { 1: "Nv", 2: "Ad", 3: "Ex", 4: "Ms", 5: "St", 6: "Cl" }[major];
    if (prefix) danCode = `${prefix}${minor}`;
  }
  const roomObj = bl?.rooms?.[baseRoomKey];
  if (!t || !roomObj || !danCode || !roomObj[danCode] || pickRoom.endsWith(" East")) {
    card.hidden = true;
    return;
  }
  const ownLabel = t.level?.label || baselineRankLabel(danCode);
  const activeDan = syncBaselineSelect(selectEl, colHead, roomObj, danCode, ownLabel, "threeBaselineTarget");
  const b = roomObj[activeDan];
  if (!b) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  const rates = t.rankRates || [];
  const e = t.extended || {};
  const comparable = (t.count || 0) >= 20;
  const pct = (v) => (v == null ? "-" : `${(v * 100).toFixed(1)}%`);
  const defs = [
    ["平均顺位", t.avgRank, b.avgRank, "lower", 3],
    ["一位率", rates[0], b.firstRate, "higher", 1],
    ["三位率", rates[2], b.thirdRate, "lower", 1],
    ["被飞率", t.negativeRate, b.bustingRate, "lower", 1],
    ["和了率", e["和牌率"], b.winRate, "higher", 1],
    ["放铳率", e["放铳率"], b.dealInRate, "lower", 1],
    ["副露率", e["副露率"], b.callRate, "none", 1],
    ["立直率", e["立直率"], b.riichiRate, "none", 1],
    ["自摸率", e["自摸率"], b.tsumoRate, "higher", 1],
    ["流局率", e["流局率"], b.exhaustiveRate, "none", 1],
  ];
  tbody.innerHTML = defs
    .map(([label, a, z, dir, digits]) => {
      if (a == null || z == null) return `<tr><td>${label}</td><td>-</td><td>-</td><td>-</td></tr>`;
      const diff = a - z;
      const isRank = digits === 3;
      let cls = "flat";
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
  const roomLbl = t.roomLabel || baseRoomKey;
  if (hint) {
    hint.textContent = activeDan !== danCode
      ? `${roomLbl} · 本人 ${ownLabel} vs ${baselineRankLabel(activeDan)}`
      : `${roomLbl} · ${ownLabel}`;
  }
  if (note) {
    note.textContent =
      `本人 ${t.count || 0} 局 · 基准 ${fmt.int(b.matches || 0)} 局` +
      `（${(bl.fetchedAt || "").slice(0, 10)} 抓取）` +
      (!comparable ? " · 样本少，差值不可比" : "");
  }
}

export function renderThreeRank(data, room, segments = [], rows = []) {
  // 刻度与走势同源：台阶用全量 segments（末点已对齐），不吃筛选
  renderCurrentSegment(rows, {
    segments,
    variant: "3p",
    ids: { host: "threeSegScale", hint: "threeSegHint", note: "threeSegNote" },
  });
  // 安定段位吃筛选后的对局，与四麻共用同一张卡、同一条逐级搜索。
  // 三麻的罚分扣三位、基准 35000、房间加算都在 constants 里，这里不另写一套。
  renderStableLevel(rows, {
    variant: "3p",
    seat: "三位",
    ids: { host: "threeStableCard", note: "threeStableNote" },
  });
}

