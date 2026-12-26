/**
 * 所有 ECharts 图表。
 *
 * 每个 render* 都是「拿筛选后的 rows，画一张图」，
 * 不读取除 state.rooms 之外的全局状态。
 */

import { analyzedOnly, charts, computeSegments, computeStats, danLabel, danToLevel, fmt, mean, median, normCdf, quantile, rollingMean, roomLabel, roomName, spearman, state, stdev } from "./core.js";

// 两个 #rrggbb 之间线性插值，用来按段位高低取连续的色阶
function mixColor(from, to, t) {
  const ch = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  const a = ch(from);
  const b = ch(to);
  const v = a.map((x, i) => Math.round(x + (b[i] - x) * Math.max(0, Math.min(1, t))));
  return `rgb(${v.join(",")})`;
}

export const baseGrid = { left: 46, right: 16, top: 24, bottom: 30 };

export const isDarkTheme = () => {
  const meta = document.querySelector('meta[name="color-scheme"]')?.content;
  if (meta === "dark") return true;
  if (meta === "light") return false;
  if (document.documentElement.dataset.theme === "dark") return true;
  if (document.documentElement.dataset.theme === "light") return false;
  return Boolean(window.matchMedia?.("(prefers-color-scheme: dark)").matches);
};

export function chartColors() {
  return isDarkTheme()
    ? {
        dark: true,
        axisLine: "#343c3a",
        axisLabel: "#8c918a",
        axisSub: "#6f756e",
        splitLine: "#252b29",
        legend: "#b2b5ae",
        refLine: "#4b5451",
        accent: "#4db396",
        accentMuted: "#3d7a69",
        accentArea: "rgba(77,179,150,.18)",
        accentRaw: "rgba(77,179,150,.32)",
        red: "#e26d64",
        amber: "#dbb05c",
        amberRaw: "rgba(219,176,92,.32)",
        third3p: "#d4ae3b",
        rank2: "#4d8a78",
        rank3: "#7c7460",
        segStartLine: "#5e8777",
        segStartText: "#80ad9b",
        segFrom: "#9e855c",
        segTo: "#4ca688",
        junmePeak: "#e07a64",
        junmeBar: "#5a8f7b",
        junmeLine: "#788a83",
        skillHeqie: "#4db396",
        skillFuro: "#5ea4cf",
        skillRiichi: "#dbb05c",
        skillDefense: "#e07a64",
        markerFill: "#1c201f",
        labelBg: "rgba(28,32,31,.88)",
        tooltipBg: "#222726",
        tooltipBorder: "#3d4643",
        tooltipText: "#e7e8e4",
      }
    : {
        dark: false,
        axisLine: "#e4e3de",
        axisLabel: "#8a8880",
        axisSub: "#b3b1a9",
        splitLine: "#f1f0ec",
        legend: "#5f5e5a",
        refLine: "#c9c6bc",
        accent: "#1f6f5c",
        accentMuted: "#8fae9f",
        accentArea: "rgba(31,111,92,.16)",
        accentRaw: "rgba(31,111,92,.3)",
        red: "#b3372f",
        amber: "#9a6b16",
        amberRaw: "rgba(154,107,22,.28)",
        third3p: "#c9a227",
        rank2: "#7aa695",
        rank3: "#cbbd9e",
        segStartLine: "#6f8f80",
        segStartText: "#4f6f62",
        segFrom: "#b79a6b",
        segTo: "#4a8569",
        junmePeak: "#c2614b",
        junmeBar: "#8aa88f",
        junmeLine: "#839287",
        skillHeqie: "#2d6a4f",
        skillFuro: "#3d7ea6",
        skillRiichi: "#b68b38",
        skillDefense: "#c2614b",
        markerFill: "#fff",
        labelBg: "rgba(255,255,255,.86)",
        tooltipBg: "#ffffff",
        tooltipBorder: "#d3d1c7",
        tooltipText: "#26251f",
      };
}

function getAxisStyle(c = chartColors()) {
  return {
    axisLine: { lineStyle: { color: c.axisLine } },
    axisTick: { show: false },
    axisLabel: { color: c.axisLabel, fontSize: 11 },
    splitLine: { lineStyle: { color: c.splitLine } },
  };
}

const isNarrowChart = () => window.innerWidth <= 720;
const isCoarsePointer = () => Boolean(window.matchMedia?.("(pointer: coarse)").matches);

function tooltipTheme(c = chartColors()) {
  const base = { confine: true };
  return c.dark
    ? { ...base, backgroundColor: c.tooltipBg, borderColor: c.tooltipBorder, textStyle: { color: c.tooltipText } }
    : base;
}

export const axisStyle = getAxisStyle();

export function ensureChart(id) {
  const el = document.getElementById(id);
  if (!el) return null;
  if (!charts[id]) charts[id] = echarts.init(el, null, { renderer: "canvas" });
  return charts[id];
}

/* ------------------------------ 图 1：顺位分布 ------------------------------ */

export function renderRankChart(rows) {
  const chart = ensureChart("chartRank");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);
  const s = computeStats(rows);
  const labels = ["一位", "二位", "三位", "四位"];
  const rates = s.counts.map((cnt) => (s.counts.reduce((a, b) => a + b, 0) ? (cnt / s.counts.reduce((a, b) => a + b, 0)) * 100 : 0));

  const totalRanked = s.counts.reduce((a, b) => a + b, 0);
  const rankHint = document.getElementById("rankHint");
  if (rankHint) {
    rankHint.textContent =
      `分母 ${totalRanked} 局 · 基准线 25%` + (totalRanked && totalRanked < 20 ? " · 样本少，比例波动大" : "");
  }
  if (!totalRanked) {
    chart.clear();
    chart.setOption({
      title: {
        text: "当前筛选条件下没有对局",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    return;
  }

  // 各顺位平均终局点（基准 25000 + scoreDelta）
  const avgScores = [1, 2, 3, 4].map((rk) => {
    const pts = rows.filter((g) => g.rank === rk && g.scoreDelta != null).map((g) => 25000 + g.scoreDelta);
    return pts.length ? Math.round(mean(pts)) : null;
  });

  chart.setOption(
    {
      grid: { ...baseGrid, top: 34, bottom: 26 },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const item = ps[0];
          const i = item.dataIndex;
          const avg = avgScores[i];
          return `${labels[i]}：<b>${item.value.toFixed(1)}%</b>（${s.counts[i]} 局）` +
            (avg != null ? `<br/>平均终局点 <b>${fmt.int(avg)}</b>` : "");
        },
      },
      xAxis: { type: "category", data: labels, ...ax, splitLine: { show: false } },
      yAxis: { type: "value", ...ax, axisLabel: { ...ax.axisLabel, formatter: "{value}%" } },
      series: [
        {
          type: "bar",
          z: 3,
          data: rates.map((v, i) => ({
            value: v,
            avg: avgScores[i],
            itemStyle: { color: v >= 25 ? c.accent : c.accentMuted },
          })),
          barWidth: "46%",
          label: {
            show: true,
            position: "top",
            formatter: ({ value, data }) =>
              data.avg != null ? `${value.toFixed(1)}%\n${(data.avg / 1000).toFixed(1)}k` : `${value.toFixed(1)}%`,
            lineHeight: 14,
            fontSize: 11,
            color: c.legend,
            backgroundColor: c.labelBg,
            padding: [1, 3],
            borderRadius: 3,
          },
        },
        {
          type: "line",
          data: [],
          silent: true,
          z: 1,
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { color: c.red, type: "dashed", width: 1 },
            label: {
              formatter: "25% 基准",
              fontSize: 10,
              color: c.red,
              position: "insideEndTop",
              backgroundColor: c.labelBg,
              padding: [1, 4],
              borderRadius: 3,
            },
            data: [{ yAxis: 25 }],
          },
        },
      ],
    },
    true
  );
}

/* ---------------------- 图 1b：三麻顺位分布（三档） ---------------------- */

// 与四麻那张同一套视觉，只是少一档、基准线换成 33.3%。三麻没有逐局记录，
// 数据直接来自牌谱屋的 rank_rates。
export function renderThreeRankChart(data, room, preset) {
  const chart = ensureChart("chartThreeRank");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);
  // preset 是「全部」时的合计对象（由 views 的 threeRoomOf 合成），没有就按房间取
  const t = preset || data?.rooms?.[room] || data?.rooms?.[data?.defaultRoom];
  const rates = t?.rankRates || [];
  if (!t || rates.length < 3) {
    chart.clear();
    chart.setOption({
      title: {
        text: "这个房间没有顺位数据",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    return;
  }

  // 三麻各顺位平均终局点：单房间直接读牌谱屋 rankAvgScore；「全部」优先按逐局清单 35000 基准算
  let avgScores = t.rankAvgScore?.length >= 3 ? t.rankAvgScore.map((v) => (v != null ? Math.round(v) : null)) : [null, null, null];
  if (t.isAll && data?.games?.length) {
    avgScores = [1, 2, 3].map((rk) => {
      const pts = data.games.filter((g) => g.rank === rk && g.scoreDelta != null).map((g) => 35000 + g.scoreDelta);
      return pts.length ? Math.round(mean(pts)) : null;
    });
  }

  chart.setOption(
    {
      grid: { ...baseGrid, top: 34, bottom: 26 },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const item = ps[0];
          const i = item.dataIndex;
          const avg = avgScores[i];
          return `${item.name}：<b>${item.value.toFixed(1)}%</b>` +
            (avg != null ? `<br/>平均终局点 <b>${fmt.int(avg)}</b>` : "");
        },
      },
      xAxis: { type: "category", data: ["一位", "二位", "三位"], ...ax, splitLine: { show: false } },
      yAxis: { type: "value", ...ax, axisLabel: { ...ax.axisLabel, formatter: "{value}%" } },
      series: [
        {
          type: "bar",
          data: rates.map((v, i) => ({
            value: v * 100,
            avg: avgScores[i],
            itemStyle: { color: i === 0 ? c.accent : i === 2 ? c.third3p : c.accentMuted },
          })),
          barWidth: "40%",
          label: {
            show: true,
            position: "top",
            formatter: ({ value, data }) =>
              data.avg != null ? `${value.toFixed(1)}%\n${(data.avg / 1000).toFixed(1)}k` : `${value.toFixed(1)}%`,
            lineHeight: 14,
            fontSize: 11,
            color: c.legend,
          },
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { color: c.red, type: "dashed", width: 1 },
            label: { formatter: "33.3% 基准", fontSize: 10, color: c.red, position: "insideEndTop" },
            data: [{ yAxis: 100 / 3 }],
          },
        },
      ],
    },
    true
  );
}

/* ------------------------- 图 2：滚动平均顺位 ------------------------- */

// 窗口长度：20 局。少于这个数不足以谈「近期水平」，多于则对最近的状态反应太慢

export const RANK_WINDOW = 20;
// 连续 30 天以上没打对局时断开折线：中间那段没有观测，连起来会被读成「持续走平」

export const GAP_MS = 30 * 864e5;

export function renderRankTrend(rows) {
  const chart = ensureChart("chartRankTrend");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);

  const asc = rows.toReversed().filter((g) => g.rank >= 1 && g.rank <= 4);
  if (asc.length < RANK_WINDOW) {
    chart.clear();
    chart.setOption({
      title: {
        text: !rows.length ? "当前筛选条件下没有对局" : `样本不足（${asc.length} 局，至少需要 ${RANK_WINDOW} 局）`,
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    return;
  }

  // 滚动窗口按局数推进，横轴也用局序：用时间轴的话，密集期会被压成一团，
  // 而稀疏期的几个点反而占掉大半宽度，等于把两种口径混在一起。
  const points = [];
  let prevT = null;
  for (let i = RANK_WINDOW - 1; i < asc.length; i += 1) {
    const window = asc.slice(i - RANK_WINDOW + 1, i + 1).map((g) => g.rank);
    const avg = mean(window);
    const sd = stdev(window) || 0;
    const half = 1.96 * (sd / Math.sqrt(RANK_WINDOW));
    const t = new Date(asc[i].startTime).getTime();
    points.push({
      i: i + 1,
      t,
      from: asc[i - RANK_WINDOW + 1].startTime,
      date: asc[i].startTime,
      mean: +avg.toFixed(3),
      lo: +Math.max(1, avg - half).toFixed(3),
      hi: +Math.min(4, avg + half).toFixed(3),
      brk: prevT !== null && t - prevT > GAP_MS,
    });
    prevT = t;
  }

  // 断点处插入 gap 槽位，横轴、折线、置信带与 tooltip 全部按 slots 对齐，
  // 避免只往系列里塞 null 导致断档之后坐标左移、尾部被截断
  const slots = [];
  points.forEach((p) => {
    if (p.brk) slots.push({ gap: true, date: "" });
    slots.push(p);
  });

  const line = slots.map((s) => (s.gap ? null : s.mean));
  const bandLo = slots.map((s) => (s.gap ? null : s.lo));
  const bandHi = slots.map((s) => (s.gap ? null : +(s.hi - s.lo).toFixed(3)));
  const cats = slots.map((s) => s.date);
  const total = asc.length;
  const tickStep = Math.max(1, Math.ceil(slots.length / 6));

  // 刻度按局序等距取点，标签写该局的月份；同一月份重复出现时留空，避免出现两个「25-03」
  const tickLabels = [];
  let lastMonth = "";
  slots.forEach((p, i) => {
    if (p.gap || i % tickStep !== 0) {
      tickLabels.push("");
      return;
    }
    const month = p.date.slice(2, 7);
    if (month === lastMonth) {
      tickLabels.push("");
      return;
    }
    lastMonth = month;
    tickLabels.push(month);
  });
  // 末位强制标一次：否则右侧稀疏期完全没有刻度，看不出数据打到了什么时候
  const tail = slots.length - 1;
  if (tail >= 0 && !slots[tail].gap) {
    const tailMonth = slots[tail].date.slice(2, 7);
    if (tickLabels[tail] === "" && tailMonth !== lastMonth) tickLabels[tail] = tailMonth;
  }

  const last = points[points.length - 1];

  chart.setOption(
    {
      grid: { ...baseGrid, left: 44, right: 16, bottom: 40 },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const p = slots[ps[0].dataIndex];
          if (!p || p.gap) return "";
          return [
            `第 ${p.i} 局 · ${p.date.slice(0, 10)}`,
            `近 ${RANK_WINDOW} 局均位 <b>${p.mean.toFixed(2)}</b>`,
            `95% 区间 ${p.lo.toFixed(2)} – ${p.hi.toFixed(2)}`,
          ].join("<br/>");
        },
      },
      xAxis: {
        type: "category",
        data: cats,
        boundaryGap: false,
        ...ax,
        splitLine: { show: false },
        axisLabel: {
          ...ax.axisLabel,
          interval: (i) => tickLabels[i] !== "",
          formatter: (v, i) => tickLabels[i] || "",
        },
      },
      yAxis: {
        type: "value",
        min: 1,
        max: 4,
        interval: 1,
        ...ax,
        axisLabel: { ...ax.axisLabel, formatter: (v) => `${v}位` },
      },
      series: [
        {
          name: "置信下界",
          type: "line",
          data: bandLo,
          stack: "ci",
          symbol: "none",
          silent: true,
          connectNulls: false,
          lineStyle: { opacity: 0 },
          areaStyle: { opacity: 0 },
          tooltip: { show: false },
        },
        {
          name: "95% 置信带",
          type: "line",
          data: bandHi,
          stack: "ci",
          symbol: "none",
          silent: true,
          connectNulls: false,
          lineStyle: { opacity: 0 },
          areaStyle: { color: c.accentArea },
          tooltip: { show: false },
        },
        {
          name: "均位",
          type: "line",
          data: line,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { width: 1.8, color: c.accent },
          itemStyle: { color: c.accent },
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { color: c.refLine, type: "dashed", width: 1 },
            label: {
              formatter: "2.5 随机基准",
              fontSize: 10,
              color: c.axisLabel,
              position: "insideEndTop",
              backgroundColor: c.labelBg,
              padding: [1, 4],
              borderRadius: 3,
            },
            data: [{ yAxis: 2.5 }],
          },
        },
      ],
    },
    true
  );

  return { last, points, total };
}

// 说明两件容易误读的事：断点是什么、整段水平与 2.5 的关系

export function renderRankTrendNote(rows, result) {
  const el = document.getElementById("rankTrendNote");
  if (!el) return;

  if (!result || !result.points.length) {
    el.textContent = "";
    return;
  }

  const gaps = result.points.filter((p) => p.brk).length;
  const windowMonths = Math.round(
    (result.last.t - new Date(result.last.from).getTime()) / (30 * 864e5)
  );

  // 图注只留随筛选变化的数字；「置信带含义 / 横轴口径」写进标题的 ? 里
  const parts = [
    `近 ${RANK_WINDOW} 局 ${result.last.mean.toFixed(2)}`,
    `95% ${result.last.lo.toFixed(2)}–${result.last.hi.toFixed(2)}`,
  ];
  if (windowMonths >= 6) parts.push(`跨 ${windowMonths} 个月`);
  if (gaps > 0) parts.push(`${gaps} 处断档`);
  el.textContent = parts.join(" · ");
}

/* ------------------------------ 图 3：趋势 ------------------------------ */

// 趋势类图表共用横轴刻度：跨度 ≤ 60 天用 MM-DD，更长用 YY-MM；按目标数抽稀且相邻重复标签留空
function buildTimeTicks(slots, xData, firstIso, lastIso, maxTicks) {
  const firstT = firstIso ? new Date(firstIso).getTime() : 0;
  const lastT = lastIso ? new Date(lastIso).getTime() : 0;
  const shortSpan = lastT - firstT <= 60 * 864e5;
  const fmtTick = (v) => (v ? (shortSpan ? v.slice(5, 10) : v.slice(2, 7)) : "");
  const step = Math.max(1, Math.ceil(slots.length / maxTicks));
  const labels = [];
  let lastLbl = "";
  slots.forEach((s, i) => {
    if (s.gap || i % step !== 0) {
      labels.push("");
      return;
    }
    const lbl = fmtTick(xData[i]);
    if (!lbl || lbl === lastLbl) {
      labels.push("");
      return;
    }
    lastLbl = lbl;
    labels.push(lbl);
  });
  const tailIdx = slots.length - 1;
  if (tailIdx >= 0 && !slots[tailIdx].gap) {
    const tailLbl = fmtTick(xData[tailIdx]);
    if (labels[tailIdx] === "" && tailLbl && tailLbl !== lastLbl) labels[tailIdx] = tailLbl;
  }
  return labels;
}

export function renderTrend(rows) {
  const chart = ensureChart("chartTrend");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);

  const note = document.getElementById("trendNote");
  const asc = analyzedOnly(rows.toReversed());

  if (!asc.length) {
    chart.clear();
    chart.setOption({
      title: {
        text: "当前筛选条件下没有已分析的对局",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (note) note.textContent = "";
    return;
  }

  // 只有 1 局时折线没有第二个点，symbol 又不画，整块图会是空的——
  // 那比直接说「样本不足」更像坏了。
  if (asc.length < 2) {
    chart.clear();
    chart.setOption({
      title: {
        text: !rows.length ? "当前筛选条件下没有对局" : `样本不足（${asc.length} 局，至少需要 2 局才能画趋势）`,
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (note) note.textContent = "";
    return;
  }

  const dates = asc.map((g) => g.startTime || "");
  const ratings = asc.map((g) => g.rating);
  const mrs = asc.map((g) => g.matchRate);
  const win = state.window;

  // 断档切槽：相邻两局间隔超过 30 天就插一个空位，折线在这里断开。
  // 不插槽直接连线，15 个月的空档会被读成「一直没变化」。
  const slots = [];
  let prevT = null;
  let gapCount = 0;
  asc.forEach((g, i) => {
    const t = g.startTime ? new Date(g.startTime).getTime() : null;
    if (prevT !== null && t !== null && t - prevT > GAP_MS) {
      slots.push({ gap: true, date: dates[i - 1] });
      gapCount += 1;
    }
    slots.push({ gap: false, i });
    prevT = t;
  });

  const xData = slots.map((s) => (s.gap ? s.date : dates[s.i]));
  const pick = (arr) => slots.map((s) => (s.gap ? null : arr[s.i]));

  // 跨断档的滑动均值没有观测支撑：断档后前 win−1 局不画，等窗口重新填满
  const maskSmooth = (arr) => {
    let run = 0;
    return slots.map((s) => {
      if (s.gap) {
        run = 0;
        return null;
      }
      run += 1;
      return run < win ? null : arr[s.i];
    });
  };

  // 单轴：Rating 与一致率同处 0–100 量纲，共用一根纵轴即可。
  // 贴合数据区间而不是固定 0–100，否则 75–95 的波动会被压平。
  const pool = [...ratings, ...mrs].filter((v) => v !== null && !Number.isNaN(v));
  const yLo = pool.length ? Math.max(0, Math.floor((Math.min(...pool) - 6) / 5) * 5) : 0;
  const yHi = pool.length ? Math.min(100, Math.ceil((Math.max(...pool) + 6) / 5) * 5) : 100;

  // 局数很少时把点画出来：只连两个点、横轴又铺满整幅，会被读成一段完整走势
  const fewPoints = asc.length <= 12;

  // 原始值始终以淡色细线打底，滑动均值叠在上层：同时看离散度与趋势
  const series = [
    {
      name: "Rating 原始",
      type: "line",
      data: pick(ratings),
      showSymbol: fewPoints,
      symbolSize: fewPoints ? 4 : 0,
      silent: true,
      connectNulls: false,
      z: 1,
      lineStyle: { width: 1, color: c.accentRaw },
      itemStyle: { color: c.accent },
    },
    {
      name: "一致率 原始",
      type: "line",
      data: pick(mrs),
      showSymbol: fewPoints,
      symbolSize: fewPoints ? 4 : 0,
      silent: true,
      connectNulls: false,
      z: 1,
      lineStyle: { width: 1, color: c.amberRaw },
      itemStyle: { color: c.amber },
    },
  ];

  if (win > 1) {
    series.push(
      {
        name: `Rating ${win} 局均值`,
        type: "line",
        data: maskSmooth(rollingMean(ratings, win)),
        smooth: true,
        showSymbol: false,
        connectNulls: false,
        z: 3,
        lineStyle: { width: 2, color: c.accent },
        itemStyle: { color: c.accent },
      },
      {
        name: `一致率 ${win} 局均值`,
        type: "line",
        data: maskSmooth(rollingMean(mrs, win)),
        smooth: true,
        showSymbol: false,
        connectNulls: false,
        z: 3,
        lineStyle: { width: 2, color: c.amber },
        itemStyle: { color: c.amber },
      }
    );
  }

  // 刻度密度按可用宽度取：手机上放 8 个会挤成一条；与下方和铳走势共用同一套格式与去重规则
  const narrow = isNarrowChart();
  const coarse = isCoarsePointer();
  const tickCount = window.innerWidth < 560 ? 4 : 6;
  const tickLabels = buildTimeTicks(slots, xData, dates[0], dates[dates.length - 1], tickCount);
  const hasZoom = slots.length > 40;

  chart.setOption(
    {
      grid: { ...baseGrid, left: narrow ? 38 : 48, right: narrow ? 36 : 54, top: 40, bottom: hasZoom ? (narrow ? 64 : 58) : 42 },
      legend: { type: "scroll", top: 2, left: "center", itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 11, color: c.legend } },
      dataZoom: hasZoom
        ? [
            { type: "inside", disabled: coarse, zoomOnMouseWheel: "ctrl", moveOnMouseMove: !coarse, moveOnMouseWheel: false },
            {
              type: "slider",
              height: narrow || coarse ? 22 : 14,
              bottom: 6,
              handleSize: narrow || coarse ? "125%" : "100%",
              borderColor: c.axisLine,
              fillerColor: c.accentArea,
              dataBackground: { lineStyle: { color: c.axisLine }, areaStyle: { color: c.splitLine } },
              selectedDataBackground: { lineStyle: { color: c.accent }, areaStyle: { color: c.accentArea } },
              handleStyle: { color: c.accent, borderColor: c.accent },
              textStyle: { color: c.axisLabel, fontSize: 10 },
              showDetail: false,
            },
          ]
        : [],
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const slot = slots[ps[0]?.dataIndex];
          if (!slot) return "";
          if (slot.gap) {
            return `<b>${slot.date.slice(0, 10)}</b><br/>之后有 30 天以上没打，折线在此断开`;
          }
          const lines = [`<b>${(dates[slot.i] || "").slice(0, 16).replace("T", " ")}</b>`];
          ps.forEach((p) => {
            if (p.data === null || p.data === undefined) return;
            lines.push(`${p.marker}${p.seriesName}: ${Number(p.data).toFixed(1)}`);
          });
          return lines.join("<br/>");
        },
      },
      xAxis: {
        type: "category",
        data: xData,
        ...ax,
        splitLine: { show: false },
        axisLabel: {
          ...ax.axisLabel,
          interval: (i) => tickLabels[i] !== "",
          formatter: (v, i) => tickLabels[i] || "",
        },
      },
      yAxis: { type: "value", ...ax, min: yLo, max: yHi },
      series,
    },
    true
  );

  if (note) {
    // 只报数字：样本、窗口、断档。量纲、断档成因、右端压缩这些解释在标题的 ? 里
    const parts = [
      `N=${asc.length}`,
      // 滑动均值要攒满窗口才出第一个点，样本比窗口短时那条线根本不存在，不能照抄说明
      win === 1
        ? "原始值"
        : asc.length >= win
          ? `${win} 局滑动均值`
          : `不足 ${win} 局，仅原始值`,
    ];
    if (gapCount > 0) parts.push(`${gapCount} 处断档`);

    // 局序横轴把长期空档压成一条竖线，必须给出最长空档的长度，否则右侧几个点会被读成「连续走低」
    let worst = 0;
    for (let i = 0; i < slots.length; i += 1) {
      if (!slots[i].gap) continue;
      const nxt = slots.slice(i + 1).find((s) => !s.gap);
      if (!nxt) continue;
      const months = Math.round((new Date(dates[nxt.i]) - new Date(slots[i].date)) / (30.44 * 864e5));
      worst = Math.max(worst, months);
    }
    if (worst) parts.push(`最大空档 ${worst} 个月`);
    note.textContent = parts.join(" · ");
  }
}

/* ------------------------------ 图 3b：月度对局量 ------------------------------ */

/* ------------------------------ 图 3b：和了率与放铳率走势 ------------------------------ */

export function renderEffTrend(rows) {
  const chart = ensureChart("chartEffTrend");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);
  const hint = document.getElementById("effTrendHint");
  const asc = [...rows].filter((g) => g.kyoku > 0).reverse();
  const win = state.window > 1 ? state.window : 20;

  if (asc.length < win) {
    chart.clear();
    chart.setOption({
      title: {
        text: asc.length ? `需至少 ${win} 局牌效率数据（当前 ${asc.length} 局）` : "当前筛选条件下没有牌效率数据",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (hint) hint.textContent = "";
    return;
  }

  const dates = asc.map((g) => g.startTime || "");
  const slots = [];
  let prevT = null;
  asc.forEach((g, i) => {
    const t = g.startTime ? new Date(g.startTime).getTime() : null;
    if (prevT !== null && t !== null && t - prevT > GAP_MS) {
      slots.push({ gap: true, date: dates[i - 1] });
    }
    slots.push({ gap: false, i });
    prevT = t;
  });

  // 按小局加权滑动（Σagari / Σkyoku、ΣhoujuuHands / Σkyoku），断档后重新攒满 win 局再画
  const winSeries = [];
  const dealSeries = [];
  let run = 0;
  for (const s of slots) {
    if (s.gap) {
      run = 0;
      winSeries.push(null);
      dealSeries.push(null);
      continue;
    }
    run += 1;
    if (run < win) {
      winSeries.push(null);
      dealSeries.push(null);
      continue;
    }
    let k = 0;
    let a = 0;
    let h = 0;
    for (let j = s.i - win + 1; j <= s.i; j += 1) {
      k += asc[j].kyoku || 0;
      a += asc[j].agari || 0;
      h += asc[j].houjuuHands ?? asc[j].houjuu ?? 0;
    }
    winSeries.push(k ? +((a / k) * 100).toFixed(1) : null);
    dealSeries.push(k ? +((h / k) * 100).toFixed(1) : null);
  }

  const xData = slots.map((s) => (s.gap ? s.date : dates[s.i]));
  const tickCount = window.innerWidth < 560 ? 4 : 6;
  const tickLabels = buildTimeTicks(slots, xData, asc[0]?.startTime, asc[asc.length - 1]?.startTime, tickCount);

  const lastW = winSeries.findLast((v) => v !== null);
  const lastD = dealSeries.findLast((v) => v !== null);
  if (hint) {
    hint.textContent =
      `近 ${win} 局滑动` + (lastW != null && lastD != null ? ` · 末段 和 ${lastW.toFixed(1)}% / 铳 ${lastD.toFixed(1)}%` : "");
  }

  chart.setOption(
    {
      grid: { left: 46, right: 16, top: 28, bottom: 26 },
      legend: { top: 0, right: 8, itemWidth: 12, itemHeight: 3, textStyle: { fontSize: 11, color: c.legend } },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const valid = ps.filter((p) => p.value != null);
          if (!valid.length) return "";
          const head = valid[0].axisValue ? valid[0].axisValue.slice(0, 10) : "";
          return [head, ...valid.map((p) => `${p.marker}${p.seriesName} <b>${Number(p.value).toFixed(1)}%</b>`)].join("<br/>");
        },
      },
      xAxis: {
        type: "category",
        data: xData,
        ...ax,
        splitLine: { show: false },
        axisLabel: {
          ...ax.axisLabel,
          interval: (i) => tickLabels[i] !== "",
          formatter: (v, i) => tickLabels[i] || "",
        },
      },
      yAxis: {
        type: "value",
        ...ax,
        axisLabel: { ...ax.axisLabel, formatter: "{value}%" },
      },
      series: [
        {
          name: "和了率",
          type: "line",
          data: winSeries,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { width: 2, color: c.accent },
          itemStyle: { color: c.accent },
        },
        {
          name: "放铳率",
          type: "line",
          data: dealSeries,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { width: 2, color: c.red },
          itemStyle: { color: c.red },
        },
      ],
    },
    true
  );
}

// 存在的意义是把「局数在时间上极不均匀」这件事画出来：趋势图按局序等距排列，
// 长期空档在横轴上只剩一条竖线，必须有一张按月铺满的图来对照。

export function renderMonthlyVolume(rows) {
  const chart = ensureChart("chartMonthVolume");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);

  const hint = document.getElementById("monthVolumeHint");
  const asc = rows.toReversed().filter((g) => g.startTime);

  if (!asc.length) {
    chart.clear();
    chart.setOption({
      title: {
        text: "当前筛选条件下没有对局",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (hint) hint.textContent = "";
    return;
  }

  // 按自然月铺满首尾之间的整个区间：没打牌的月份也要占一格，空缺本身就是结论
  const months = [];
  const first = new Date(asc[0].startTime);
  const last = new Date(asc[asc.length - 1].startTime);
  const cursor = new Date(first.getFullYear(), first.getMonth(), 1);
  const end = new Date(last.getFullYear(), last.getMonth(), 1);
  while (cursor <= end) {
    months.push(`${cursor.getFullYear()}-${String(cursor.getMonth() + 1).padStart(2, "0")}`);
    cursor.setMonth(cursor.getMonth() + 1);
  }

  const tally = new Map(months.map((m) => [m, 0]));
  asc.forEach((g) => {
    const key = g.startTime.slice(0, 7);
    if (tally.has(key)) tally.set(key, tally.get(key) + 1);
  });
  const counts = months.map((m) => tally.get(m));
  const empty = counts.filter((c) => c === 0).length;

  // 柱高与留白在图上看得见，小标题里只补「几个月空着」——原先这条占了整行图注
  if (hint) {
    hint.textContent =
      `峰值 ${Math.max(...counts)} 局/月 · ${months.length} 个月` +
      (empty ? ` · ${empty} 个月无对局` : "");
  }

  chart.setOption(
    {
      grid: { ...baseGrid, left: 40, right: 16, top: 16, bottom: 26 },
      tooltip: { ...tooltipTheme(c), trigger: "axis", formatter: (ps) => `${ps[0].axisValue}：${ps[0].data} 局` },
      xAxis: {
        type: "category",
        data: months,
        ...ax,
        splitLine: { show: false },
        axisLabel: {
          ...ax.axisLabel,
          formatter: (v) => v.slice(2),
          interval: (i) => i % 3 === 0 || i === months.length - 1,
        },
      },
      yAxis: { type: "value", ...ax, minInterval: 1 },
      series: [
        {
          type: "bar",
          data: counts,
          barWidth: "58%",
          barMaxWidth: 42,
          itemStyle: { color: c.accentMuted },
        },
      ],
    },
    true
  );
}

/* ------------------------------ 图 4：分布直方图 ------------------------------ */

// 一致率与 Rating 两个直方图共用一套画法：分箱、均值/中位参考线、悬停提示。
// 分开写两遍的话，改了一处忘了另一处——而这两张图正是要放在一起对照的。

// 少于这个数画直方图没意义：一根柱加一条均值线，读起来像「分布就长这样」
const HIST_MIN_SAMPLES = 12;

export function renderHistogram(chartId, hintId, values, { from, to, step, color, unit }) {
  const chart = ensureChart(chartId);
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);
  const barColor = color || c.accentMuted;

  const hint = document.getElementById(hintId);

  if (!values.length) {
    chart.clear();
    chart.setOption({
      title: {
        text: "当前筛选下没有已分析的对局",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (hint) hint.textContent = "";
    return;
  }

  if (values.length < HIST_MIN_SAMPLES) {
    chart.clear();
    chart.setOption({
      title: {
        text: !rows.length ? "当前筛选条件下没有对局" : `样本不足（${values.length} 局，至少需要 ${HIST_MIN_SAMPLES} 局才谈得上分布）`,
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (hint) hint.textContent = "";
    return;
  }

  const bins = [];
  for (let b = from; b < to; b += step) bins.push({ label: `${b}-${b + step}`, from: b, to: b + step, count: 0 });
  values.forEach((v) => {
    const bin = bins.find((x) => v >= x.from && v < x.to) || bins[bins.length - 1];
    bin.count += 1;
  });

  // 均值线 + 中位数线：光看柱形分不出偏斜方向，两条参考线一起给
  const binOf = (v) => (bins.find((x) => v >= x.from && v < x.to) || bins[bins.length - 1]).label;
  const avg = mean(values);
  const med = median(values);

  const markLines = [];
  if (avg !== null && med !== null) {
    const sameBin = binOf(avg) === binOf(med);
    markLines.push({
      xAxis: binOf(avg),
      lineStyle: { color: c.red, type: "dashed", width: 1.2 },
      label: { show: false },
    });
    if (!sameBin) {
      markLines.push({
        xAxis: binOf(med),
        lineStyle: { color: c.accent, type: "dotted", width: 1.2 },
        label: { show: false },
      });
    }
    if (hint) {
      // 两者落在同一箱时只画一条线，图注也必须跟着改口，否则会让人去找一条不存在的点线
      hint.innerHTML = sameBin
        ? `<span style="color:${c.red}">虚线 均值 ${avg.toFixed(1)}${unit} · 中位 ${med.toFixed(1)}${unit}（同处一箱）</span> · ${values.length} 局`
        : `<span style="color:${c.red}">虚线 均值 ${avg.toFixed(1)}${unit}</span> · ` +
          `<span style="color:${c.accent}">点线 中位 ${med.toFixed(1)}${unit}</span> · ${values.length} 局`;
    }
  }

  chart.setOption(
    {
      grid: { ...baseGrid, bottom: 34, top: 24 },
      tooltip: { ...tooltipTheme(c), trigger: "axis", formatter: (ps) => `${ps[0].axisValue}${unit}：${ps[0].data} 局` },
      xAxis: {
        type: "category",
        data: bins.map((b) => b.label),
        ...ax,
        splitLine: { show: false },
        axisLabel: { ...ax.axisLabel, interval: 2 },
      },
      yAxis: { type: "value", ...ax, minInterval: 1 },
      series: [
        {
          type: "bar",
          data: bins.map((b) => b.count),
          barWidth: "70%",
          itemStyle: { color: barColor },
          markLine: { silent: true, symbol: "none", data: markLines },
        },
      ],
    },
    true
  );
}

export function renderMrHist(rows) {
  const mrs = analyzedOnly(rows).map((g) => g.matchRate).filter((v) => v !== null);
  renderHistogram("chartMrHist", "mrHint", mrs, { from: 40, to: 100, step: 5, unit: "%" });
}

export function renderRatingHist(rows) {
  const ratings = analyzedOnly(rows).map((g) => g.rating).filter((v) => v !== null);
  // 箱宽 2 分：rating 的实际跨度只有 35 分左右，用 5 分箱几乎全是空箱，看不出左偏
  const lo = ratings.length ? Math.floor(Math.min(...ratings) / 2) * 2 : 50;
  const hi = ratings.length ? Math.ceil(Math.max(...ratings) / 2) * 2 + 2 : 100;
  renderHistogram("chartRatingHist", "ratingHistHint", ratings, { from: lo, to: hi, step: 2, unit: "" });
}

/* ------------------------------ 图 5：分房间 ------------------------------ */

// 一个房间少于这个局数就不画柱：一根柱代表一个段位，比留空更容易被误读

export const MIN_ROOM_GAMES = 5;

export function renderRoomChart(rows) {
  const chart = ensureChart("chartRoom");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);

  const label = (r) => state.rooms[r] || r;
  const present = [...new Set(rows.map((g) => g.room))];

  if (!present.length) {
    chart.clear();
    chart.setOption({
      title: {
        text: "当前筛选条件下没有对局",
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    const emptyNote = document.getElementById("roomNote");
    if (emptyNote) emptyNote.textContent = "";
    return;
  }
  const totalOf = (r) => rows.filter((g) => g.room === r).length;

  let rooms = present.filter((r) => totalOf(r) >= MIN_ROOM_GAMES);
  let omitted = present.filter((r) => !rooms.includes(r)).map((r) => ({ name: label(r), n: totalOf(r) }));
  // 全都不足 5 局时退回画出全部，否则这张图会是空的；此时也就不存在「未画」的房间
  let fallback = false;
  if (!rooms.length) {
    rooms = present;
    omitted = [];
    fallback = true;
  }

  const avgRank = rooms.map((r) => mean(rows.filter((g) => g.room === r).map((g) => g.rank)));
  const medianRating = rooms.map((r) => median(analyzedOnly(rows.filter((g) => g.room === r)).map((g) => g.rating)));
  const counts = rooms.map((r) => rows.filter((g) => g.room === r).length);

  const host = document.getElementById("chartRoom")?.parentElement;
  let note = document.getElementById("roomNote");
  if (!note && host) {
    note = document.createElement("p");
    note.id = "roomNote";
    note.className = "note";
    host.appendChild(note);
  }
  if (note) {
    // 柱/柱顶的含义在标题的 ? 里，这里只留样本量与「哪些房间没画」
    note.textContent = omitted.length
      ? `${omitted.map((o) => `${o.name} ${o.n} 局`).join(" · ")}未画（少于 ${MIN_ROOM_GAMES} 局）`
      : fallback
        ? `全部房间均少于 ${MIN_ROOM_GAMES} 局，柱高仅供参考`
        : "";
  }

  chart.setOption(
    {
      grid: { ...baseGrid, left: 48, right: 24, top: 34, bottom: 30 },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const i = ps[0].dataIndex;
          const rank = avgRank[i] === null ? "-" : avgRank[i].toFixed(3);
          const rating = medianRating[i] === null ? "未分析" : medianRating[i].toFixed(1);
          return `${label(rooms[i])}（${counts[i]} 局）<br/>平均顺位 ${rank}<br/>Rating 中位数 ${rating}`;
        },
      },
      xAxis: {
        type: "category",
        data: rooms.map((r, i) => `${label(r)}（${counts[i]} 局）`),
        ...ax,
        splitLine: { show: false },
      },
      yAxis: {
        type: "value",
        name: "平均顺位",
        nameTextStyle: { fontSize: 10, color: c.axisLabel },
        min: 1,
        max: 4,
        ...ax,
        axisLabel: { ...ax.axisLabel, formatter: (v) => v.toFixed(1) },
      },
      series: [
        {
          name: "平均顺位",
          type: "bar",
          cursor: "pointer",
          data: avgRank.map((v, i) =>
            v === null ? null : { value: +v.toFixed(3), itemStyle: { color: c.accent, opacity: counts[i] < 5 ? 0.4 : 1 } }
          ),
          barWidth: "34%",
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { color: c.refLine, type: "dashed", width: 1 },
            label: {
              formatter: "基准 2.5",
              fontSize: 10,
              color: c.axisLabel,
              position: "insideEndTop",
              backgroundColor: c.labelBg,
              padding: [1, 4],
              borderRadius: 3,
            },
            data: [{ yAxis: 2.5 }],
          },
          label: {
            show: true,
            position: "top",
            formatter: (p) => {
              const r = avgRank[p.dataIndex];
              const v = medianRating[p.dataIndex];
              if (r === null) return "";
              return v === null ? r.toFixed(2) : `${r.toFixed(2)} · R${v.toFixed(1)}`;
            },
            fontSize: 10,
            color: c.axisLabel,
            backgroundColor: c.labelBg,
            padding: [1, 3],
            borderRadius: 3,
          },
        },
      ],
    },
    true
  );

  chart.off("click");
  chart.on("click", (params) => {
    const r = rooms[params?.dataIndex];
    if (r) window.dispatchEvent(new CustomEvent("majoul:filter-room", { detail: { room: r } }));
  });
}

/* ------------------------- 图 7：Rating × 顺位 ------------------------- */

// 秩相关（处理并列），用于替代「按 rating 排序后做 OLS」的做法

export function renderRatingBins(rows) {
  const chart = ensureChart("chartRatingBin");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);
  const note = document.getElementById("ratingBinNote");

  const scored = rows.filter((g) => g.rating !== null && g.rank >= 1 && g.rank <= 4);
  const n = scored.length;

  // 4 个等频箱：12 局时每箱 3 个点，四分位数就是那 3 个值本身，
  // 箱线图会退化成「三个点连成的盒子」，不如不画
  if (n < 20) {
    chart.clear();
    chart.setOption({
      title: {
        text: !rows.length ? "当前筛选条件下没有对局" : `已分析样本不足（${n} 局，至少需要 20 局）`,
        left: "center",
        top: "middle",
        textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
      },
    });
    if (note) note.textContent = "";
    return;
  }

  // 等频分箱：按 rating 排序后按索引切分，保证每局只落在一个箱里
  const k = n >= 60 ? 6 : 4;
  const ordered = scored.toSorted((a, b) => a.rating - b.rating);
  const groups = [];
  for (let i = 0; i < k; i += 1) {
    const from = Math.round((i * n) / k);
    const to = Math.round(((i + 1) * n) / k);
    groups.push(ordered.slice(from, to));
  }

  const labels = [];
  const boxData = [];
  const meanData = [];
  groups.forEach((gs) => {
    const rs = gs.map((g) => g.rating);
    const rk = gs.map((g) => g.rank);
    const lo = Math.min(...rs);
    const hi = Math.max(...rs);
    labels.push(`${lo.toFixed(0)}–${hi.toFixed(0)}\nn=${gs.length}`);
    boxData.push([
      Math.min(...rk),
      quantile(rk, 0.25),
      median(rk),
      quantile(rk, 0.75),
      Math.max(...rk),
    ]);
    meanData.push(+mean(rk).toFixed(3));
  });

  const RANK_COLORS = { 1: c.accent, 2: c.rank2, 3: c.rank3, 4: c.red };
  const rankShare = [1, 2, 3, 4].map((r) =>
    groups.map((gs) => +((gs.filter((g) => g.rank === r).length / gs.length) * 100).toFixed(1))
  );

  const rho = spearman(scored.map((g) => g.rating), scored.map((g) => g.rank));
  const z = rho * Math.sqrt(Math.max(1, n - 1));
  const p = 2 * (1 - normCdf(Math.abs(z)));

  chart.setOption(
    {
      grid: { ...baseGrid, left: 44, right: 20, top: 34, bottom: 44 },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: (ps) => {
          const i = ps[0].dataIndex;
          return [
            `<b>Rating ${labels[i].replace("\n", " · ")}</b>`,
            ...ps.map((x) => `${x.marker}${x.seriesName} ${Number(x.data).toFixed(1)}%`),
            `平均顺位 <b>${meanData[i]}</b>`,
          ].join("<br/>");
        },
      },
      legend: { type: "scroll", top: 0, right: 0, itemWidth: 10, itemHeight: 8, textStyle: { fontSize: 11, color: c.legend } },
      xAxis: {
        type: "category",
        data: labels,
        ...ax,
        splitLine: { show: false },
        axisLabel: { ...ax.axisLabel, fontSize: 10, lineHeight: 13 },
      },
      yAxis: {
        type: "value",
        max: 100,
        ...ax,
        axisLabel: { ...ax.axisLabel, formatter: "{value}%" },
      },
      series: [1, 2, 3, 4].map((r, idx) => ({
        name: `${["一", "二", "三", "四"][idx]}位`,
        type: "bar",
        stack: "rank",
        barWidth: "56%",
        data: rankShare[idx],
        itemStyle: { color: RANK_COLORS[r] },
        emphasis: { focus: "series" },
      })),
    },
    true
  );

  const sig = p < 0.05 ? "显著" : "不显著";
  if (note) {
    // ρ / p / n 三个数就是结论；正态近似、为什么不做回归的解释在标题的 ? 与口径抽屉里
    note.textContent =
      `ρ = ${rho.toFixed(3)} · p = ${p < 0.001 ? "<0.001" : p.toFixed(3)} · n = ${n} · ${sig}`;
  }
}

/* ------------------------------ 自查报告 ------------------------------ */

export function renderRankPoints(rows, opts = {}) {
  const ids = opts.ids || {};
  const chart = ensureChart(ids.chart || "chartRankPoints");
  const hint = document.getElementById(ids.hint || "rankChartHint");
  const note = document.getElementById(ids.note || "rankPointsNote");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);

  // 段位页不吃筛选：段位分是连续历史，只画窗口内的一段会造出「从某个分数开始」的假起点。
  // 三麻走 opts.segments 传入前端对齐过末端的阶梯，两边画法完全一样。
  const segments = opts.segments || computeSegments(rows);

  if (!segments.length) {
    chart.clear();
    chart.setOption({
      title: { text: "没有段位数据", left: "center", top: "middle", textStyle: { fontSize: 13, color: c.axisLabel, fontWeight: 400 } },
    });
    if (hint) hint.textContent = "";
    if (note) {
      note.textContent =
        opts.emptyNote ||
        (rows.length ? "这些对局没有段位列。重新运行 python -m majoul crawl 可补抓。" : "这批数据里没有对局。");
    }
    return;
  }

  // 每段两个关键点必须看得见：窗口起点（空心点）与升段线（红虚线）。
  // 不同段位的起/满分数不一样，只标最后一段会让人误以为所有段共用一条线。
  const series = [];
  const boundaries = [];
  const levels = segments.map((s) => danToLevel(s.dan));
  const known = levels.filter((v) => v !== null && v !== undefined);
  const loLevel = known.length ? Math.min(...known) : 0;
  const hiLevel = known.length ? Math.max(...known) : 1;

  // 同一段位可能出现两次（掉下去再升回来），图例名字必须能区分，否则 ECharts 会把
  // 两个同名 series 合并成一条图例，点一下就同时隐藏两段。
  const CIRC = "①②③④⑤⑥⑦⑧⑨";
  const seenLabel = new Map();
  const names = segments.map((seg) => {
    const k = (seenLabel.get(seg.label) || 0) + 1;
    seenLabel.set(seg.label, k);
    return k === 1 ? seg.label : `${seg.label} ${CIRC[k - 1] || k}`;
  });

  // 掉段：与前一段比等级。跨大段叫「掉段」，同大段内退一星叫「掉小段」。
  // 两种在图上是同一个动作——分数回落到新段起点——不标出来会被读成又升了一段。
  const drops = [];
  let offset = 0;

  segments.forEach((seg, i) => {
    const isCurrent = i === segments.length - 1;
    const level = levels[i];
    // 配色按段位高低，不按第几段：掉段后段位变低，颜色要跟着退回去，
    // 否则「圣1 掉回豪3」会被画成更深的一档，看起来像又往上走了一级
    const color = isCurrent
      ? c.accent
      : level === null
        ? "#8a9b74"
        : mixColor(c.segFrom, c.segTo, hiLevel === loLevel ? 0.5 : (level - loLevel) / (hiLevel - loLevel));
    const x0 = offset;
    const x1 = offset + seg.games;
    // 段位固定起点（600/700/1000/1400）。筛选成片段时首局的局前分可能低于它，
    // 那条线仍按固定起点画，才能和右侧刻度卡的「本段起点」对上。
    const start0 = seg.segStart ?? seg.startPoint;

    // 段与段紧挨着但不相连：上一段末点与下一段起点在同一个 x 上，
    // 各自画各自的点，中间不画竖线——升段是「分数跳到新段起点」，
    // 连起来反而像一局打出来的暴跌。
    const data = [];
    seg.points.forEach((v, j) => data.push([offset + j, v]));
    series.push({
      name: names[i],
      type: "line",
      data,
      showSymbol: seg.games <= 12,
      symbolSize: 4,
      smooth: false,
      connectNulls: false,
      lineStyle: { width: isCurrent ? 2.6 : 1.8, color, opacity: isCurrent ? 1 : 0.72 },
      itemStyle: { color },
      z: isCurrent ? 5 : 3,
    });

    // 起始点：空心菱形标记段首。仅当窗口首局分 ≠ 段固定起点时才在菱形下标数字，
    // 否则与灰虚线上的「起 XXXX」重复，徒增视觉噪音。
    const showDiamondNum = Math.abs(seg.startPoint - start0) >= 1;
    series.push({
      name: `${names[i]} 起点`,
      type: "scatter",
      data: [[x0, seg.startPoint]],
      symbol: "diamond",
      symbolSize: 7,
      itemStyle: { color: c.markerFill, borderColor: color, borderWidth: 1.5 },
      label: {
        show: showDiamondNum,
        formatter: `${Math.round(seg.startPoint)}`,
        position: "bottom",
        distance: 5,
        fontSize: 9,
        color,
        backgroundColor: c.labelBg,
        padding: [1, 2],
      },
      z: 6,
      tooltip: { show: false },
    });

    // 升段线：只画该段 x 区间内的水平虚线，标「满 4000」
    series.push({
      name: `${names[i]} 升段线`,
      type: "line",
      data: [[x0, seg.maxPoint], [x1, seg.maxPoint]],
      showSymbol: false,
      silent: true,
      lineStyle: { color: c.amber, type: "dashed", width: isCurrent ? 1.4 : 1, opacity: isCurrent ? 0.9 : 0.5 },
      z: 2,
      tooltip: { show: false },
    });

    // 起始线：本段的起跑分，横贯该段。与升段线同形不同色——
    // 各段起点不一样（600 / 700 / 1000 / 1400），只靠一个菱形数不容易横向比较
    series.push({
      name: `${names[i]} 起始线`,
      type: "line",
      data: [[x0, start0], [x1, start0]],
      showSymbol: false,
      silent: true,
      lineStyle: { color: c.segStartLine, type: "dashed", width: isCurrent ? 1.2 : 0.9, opacity: isCurrent ? 0.8 : 0.45 },
      z: 2,
      tooltip: { show: false },
    });

    // 两条线的分数：金线上方标「满」，灰线下方标「起」，段名夹在中间
    const midX = x0 + Math.max(0.5, seg.games / 2);
    series.push({
      name: `${names[i]} 分数`,
      type: "scatter",
      data: [
        { value: [midX, seg.maxPoint], name: "满", label: { position: "top", color: c.amber } },
        { value: [midX, start0], name: "起", label: { position: "bottom", color: c.segStartText } },
      ],
      symbol: "circle",
      symbolSize: 1,
      itemStyle: { color: "transparent", borderWidth: 0 },
      silent: true,
      label: {
        show: true,
        formatter: (p) => `${p.data.name} ${Math.round(p.data.value[1])}`,
        distance: 2,
        fontSize: 9,
        backgroundColor: c.labelBg,
        padding: [0, 3],
        borderRadius: 2,
      },
      z: 7,
      tooltip: { show: false },
    });

    // 段位名字直接写在图上：右上角图例有七八条同色系，根本对不上哪条是哪段。
    // 挂在各段自己那条升段线下方，归谁一目了然，图例就可以不要了。
    // symbol 用 1px 透明点而不是 "none"：ECharts 对 "none" 的系列连 label 一起跳过。
    series.push({
      name: `${names[i]} 段位`,
      type: "scatter",
      data: [[x0 + Math.max(0.5, seg.games / 2), seg.maxPoint]],
      symbol: "circle",
      symbolSize: 1,
      itemStyle: { color: "transparent", borderWidth: 0 },
      silent: true,
      label: {
        show: true,
        formatter: names[i],
        position: "bottom",
        distance: 3,
        fontSize: 10,
        fontWeight: 600,
        color,
        backgroundColor: c.labelBg,
        padding: [1, 4],
        borderRadius: 3,
      },
      z: 7,
      tooltip: { show: false },
    });

    if (i > 0 && level !== null && levels[i - 1] !== null && level < levels[i - 1]) {
      const major = Math.floor((level - 1) / 3) !== Math.floor((levels[i - 1] - 1) / 3);
      drops.push({
        // 段间已经没有空隙，三角放进段内半格，避开起点那个菱形
        x: x0 + 0.6,
        y: seg.startPoint,
        text: `${major ? "掉段" : "掉小段"} ${segments[i - 1].label}→${seg.label}`,
      });
    }

    // 段界竖虚线（第一段左侧不画）
    if (i > 0) boundaries.push([{ xAxis: x0 }, { xAxis: x0 }]);
    offset = x1;
  });

  // 掉段标记画在段间的空隙里（x0-1），不与起点菱形争位置；标签朝上，菱形数值朝下
  if (drops.length) {
    series.push({
      name: "掉段",
      type: "scatter",
      data: drops.map((d) => [d.x, d.y]),
      symbol: "triangle",
      symbolRotate: 180,
      symbolSize: 9,
      itemStyle: { color: c.red },
      label: {
        show: true,
        formatter: (p) => drops[p.dataIndex].text,
        position: "top",
        distance: 6,
        fontSize: 10,
        color: c.red,
        backgroundColor: c.labelBg,
        padding: [1, 4],
        borderRadius: 3,
      },
      z: 8,
      tooltip: { show: false },
    });
  }

  // 当前段的末点放大标数值——用主题色避免与掉段红色语义冲突
  const cur = segments[segments.length - 1];
  series.push({
    name: "当前",
    type: "scatter",
    data: [[offset, cur.endPoint]],
    symbolSize: 10,
    itemStyle: { color: c.accent, borderColor: c.markerFill, borderWidth: 1.5 },
    label: { show: true, formatter: `当前 ${Math.round(cur.endPoint)}`, position: "right", distance: 8, fontSize: 11, fontWeight: "bold", color: c.accent, backgroundColor: c.labelBg, padding: [2, 4], borderRadius: 3 },
    z: 10,
    tooltip: { show: false },
  });

  // 底部段注：利用 x 轴下方留白，标出每段的起始月份与局数，不用 hover 也能看出节奏
  const totalGames = Math.max(1, offset);
  const segAreas = [];
  let axPos = 0;
  segments.forEach((seg) => {
    const x0 = axPos;
    const x1 = axPos + seg.games;
    const ratio = seg.games / totalGames;
    const ym = (seg.dates?.[0] || "").slice(2, 7);
    const lbl = ratio >= 0.11 ? `${ym ? `${ym} · ` : ""}${seg.games}局` : ratio >= 0.05 ? `${seg.games}局` : "";
    if (lbl) {
      segAreas.push([
        {
          xAxis: x0,
          name: lbl,
          itemStyle: { color: "transparent" },
          label: { show: true, position: "bottom", distance: 10, fontSize: 10, color: c.axisLabel },
        },
        { xAxis: x1 },
      ]);
    }
    axPos = x1;
  });

  const narrow = isNarrowChart();
  const coarse = isCoarsePointer();
  const hasZoom = offset > 40;

  chart.setOption(
    {
      grid: { ...baseGrid, left: narrow ? 44 : 56, right: narrow ? 24 : 76, top: 24, bottom: hasZoom ? (narrow ? 62 : 54) : 38 },
      legend: { show: false },
      dataZoom: hasZoom
        ? [
            { type: "inside", disabled: coarse, zoomOnMouseWheel: "ctrl", moveOnMouseMove: !coarse, moveOnMouseWheel: false },
            {
              type: "slider",
              height: narrow || coarse ? 22 : 14,
              bottom: 6,
              handleSize: narrow || coarse ? "125%" : "100%",
              borderColor: c.axisLine,
              fillerColor: c.accentArea,
              dataBackground: { lineStyle: { color: c.axisLine }, areaStyle: { color: c.splitLine } },
              selectedDataBackground: { lineStyle: { color: c.accent }, areaStyle: { color: c.accentArea } },
              handleStyle: { color: c.accent, borderColor: c.accent },
              textStyle: { color: c.axisLabel, fontSize: 10 },
              showDetail: false,
            },
          ]
        : [],
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const p = ps.find(
            (x) => x.seriesType === "line" && x.data && x.data[1] != null && !x.seriesName.includes("线")
          );
          if (!p) return "";
          const x = p.data[0];
          let acc = 0, segIdx = 0, seg = segments[0], idx = 0;
          for (let k = 0; k < segments.length; k++) {
            const s = segments[k];
            if (x <= acc + s.games) { seg = s; segIdx = k; idx = x - acc; break; }
            acc += s.games;
          }
          const cur = Math.round(p.data[1]);
          const prev = idx > 0 && seg.points?.[idx - 1] != null ? Math.round(seg.points[idx - 1]) : null;
          const delta = prev !== null ? cur - prev : null;
          const deltaTxt = delta === null ? "" : ` · <b>${delta >= 0 ? "+" : ""}${delta} pt</b>`;
          const room = Object.entries(seg.rooms || {}).sort((a, b) => b[1] - a[1])[0]?.[0];
          const roomName = roomLabel(room, state.variant);
          const next = segments[segIdx + 1];
          const lv = danToLevel(seg.dan);
          const nextLv = next ? danToLevel(next.dan) : null;
          const atEnd = idx >= seg.games;
          // 每段只有最后一局能是升段战／掉段战：段是按 dan 切的，超满点那一局的
          // dan 仍记旧段位，下一局才换。看分数而不只是看段界，才标得准。
          const rose = atEnd && cur >= Math.round(seg.maxPoint);
          const fell = atEnd && next && lv != null && nextLv != null && nextLv < lv;
          const head =
            idx === 0
              ? `段起点 · 段内 ${cur} 点`
              : `第 ${idx} 局${deltaTxt} → 段内 ${cur} 点`;
          const tail = rose
            ? `<b>升段战</b> · 满 ${Math.round(seg.maxPoint)}，此局后升入 ${next ? next.label : "下一段"}`
            : fell
              ? `<b>掉段战</b> · 此局后跌回 ${next.label}`
              : cur >= seg.maxPoint
                ? `满 ${Math.round(seg.maxPoint)} · 已达升段线`
                : `起 ${Math.round(seg.startPoint)} / 满 ${Math.round(seg.maxPoint)} · 距升段 ${Math.round(seg.maxPoint - cur)}`;
          return `<b>${roomName} · ${seg.label}</b><br/>${head}<br/>${tail}<br/>${seg.dates[Math.min(idx, seg.dates.length - 1)] || ""}`;
        },
      },
      xAxis: {
        type: "value",
        min: 0,
        max: offset,
        ...ax,
        splitLine: { show: false },
        axisLabel: { show: false }, axisTick: { show: false }, axisLine: { show: false },
      },
      yAxis: { type: "value", name: "段内分", nameTextStyle: { fontSize: 10, color: c.axisLabel }, ...ax },
      series: [
        // 竖虚线与底部段注挂在第一条可见 series 上
        ...series.slice(0, 1).map((s) => ({
          ...s,
          markLine: boundaries.length
            ? { silent: true, symbol: "none", data: boundaries.map((b) => ({ xAxis: b[0].xAxis })), lineStyle: { color: c.refLine, type: "dashed", width: 1 }, label: { show: false } }
            : undefined,
          markArea: segAreas.length ? { silent: true, data: segAreas } : undefined,
        })),
        ...series.slice(1),
      ],
    },
    true
  );

  if (hint) {
    hint.textContent =
      opts.hintText ||
      (`全部对局 · ${segments.length} 个小段 · 菱形=首局，金虚线=升段线，灰虚线=段起点` +
        (drops.length ? " · ▼=掉段" : ""));
  }
  if (note) {
    // 各段起/满点为何不同、菱形为何是「那一刻的分数」都在标题的 ? 里；这里只留唯一一处会误读的点
    const total = segments.reduce((a, s) => a + s.games, 0);
    // 只有一段时没有「跨段」，这句会让人去找一个不存在的跳变
    note.textContent =
      `${total} 局 · ${segments.length} 段` +
      (drops.length ? ` · ${drops.length} 次掉段` : "") +
      (segments.length > 1 ? " · 段间跳变=分数回到新段起点" : "");
  }
}

/* ------------------------------ 图：偏离集中在第几巡 ------------------------------ */

// 每巡至少要有这么多次决策才画。低于 100 次时，3 次决策的差异就是 3 个百分点，
// 画出来会被当成趋势读
const JUNME_MIN_DECISIONS = 100;
// 四麻南场一局约 18 巡，长局（鸣牌、连庄）会到 20 巡出头，留一点余量
const JUNME_MAX = 24;

export function renderJunmeChart(rows) {
  const chart = ensureChart("chartJunme");
  if (!chart) return;
  const c = chartColors();
  const ax = getAxisStyle(c);
  const hint = document.getElementById("junmeHint");
  const note = document.getElementById("junmeNote");

  // 按巡目汇总分母（决策数）与分子（偏离数）。分母是决策数而不是局数：
  // 早巡每一步都在做选择，晚巡可能整巡只摸切一次，用局数当分母会把
  // 「决策密度」的差异读成「偏离倾向」。
  const buckets = new Map();
  for (const g of rows) {
    for (const [j, d, v] of g.junme || []) {
      if (j < 1 || j > JUNME_MAX) continue;
      const cell = buckets.get(j) || [0, 0];
      cell[0] += d;
      cell[1] += v;
      buckets.set(j, cell);
    }
  }

  const turns = [...buckets.keys()].sort((a, b) => a - b).filter((j) => buckets.get(j)[0] >= JUNME_MIN_DECISIONS);
  const totalD = [...buckets.values()].reduce((a, c) => a + c[0], 0);
  const totalV = [...buckets.values()].reduce((a, c) => a + c[1], 0);

  if (!turns.length) {
    chart.clear();
    // 三种情况要分开说：没有对局、没有逐手数据、有数据但每巡不够画。
    // 混成一句「需要逐手数据」会让人白跑一遍 decisions。
    const state0 = rows.length ? (totalD ? "thin" : "nodata") : "norows";
    const title = {
      norows: "当前筛选条件下没有对局",
      nodata: "当前筛选下没有逐手偏离数据",
      thin: `每巡决策不足 ${JUNME_MIN_DECISIONS} 次（共 ${totalD} 次），暂不成图`,
    }[state0];
    chart.setOption(
      {
        title: {
          text: title,
          left: "center",
          top: "middle",
          textStyle: { fontSize: 12, color: c.axisLabel, fontWeight: 400 },
        },
      },
      true
    );
    if (hint) hint.textContent = state0 === "thin" ? "样本不足" : "";
    if (note) {
      note.textContent =
        state0 === "nodata"
          ? "逐手摘要来自 Mortal 报告：运行 python -m majoul decisions 可回填，不消耗代解额度。"
          : state0 === "thin"
            ? "这张图要求每巡至少 100 次决策才画，低于这个数是几次决策就几个百分点。放宽筛选或看「全部」。"
            : "";
    }
    return;
  }

  const rates = turns.map((j) => (buckets.get(j)[1] / buckets.get(j)[0]) * 100);
  const counts = turns.map((j) => buckets.get(j)[0]);
  const overall = totalD ? (totalV / totalD) * 100 : 0;
  const peakIdx = rates.indexOf(Math.max(...rates));

  chart.setOption(
    {
      grid: { ...baseGrid, left: isNarrowChart() ? 40 : 46, right: isNarrowChart() ? 38 : 50, top: 34, bottom: 28 },
      legend: { type: "scroll", top: 0, left: "center", itemWidth: 12, itemHeight: 8, textStyle: { fontSize: 11, color: c.legend } },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (ps) => {
          const i = ps[0].dataIndex;
          const cell = buckets.get(turns[i]);
          return `第 ${turns[i]} 巡<br/>偏离率 ${rates[i].toFixed(1)}%（${cell[1]} / ${cell[0]} 次决策）`;
        },
      },
      xAxis: {
        type: "category",
        name: "巡",
        nameGap: 6,
        nameTextStyle: { fontSize: 10, color: c.axisLabel },
        data: turns.map((j) => String(j)),
        ...ax,
        axisLabel: { color: c.axisLabel, fontSize: 10, interval: 0 },
      },
      yAxis: [
        { type: "value", name: "偏离率 %", nameTextStyle: { fontSize: 10, color: c.axisLabel }, ...ax },
        {
          type: "value",
          name: "决策数",
          nameTextStyle: { fontSize: 10, color: c.axisLabel },
          ...ax,
          splitLine: { show: false },
          axisLabel: { color: c.axisLabel, fontSize: 10 },
        },
      ],
      series: [
        {
          name: "偏离率",
          type: "bar",
          itemStyle: { color: c.junmeBar },
          data: rates.map((v, i) => ({ value: v, itemStyle: { color: i === peakIdx ? c.junmePeak : c.junmeBar } })),
          barMaxWidth: 26,
          markLine: {
            silent: true,
            symbol: "none",
            data: [{ yAxis: overall }],
            lineStyle: { color: c.refLine, type: "dashed", width: 1 },
            // position: "end" 会把标签推到绘图区右边界外，被裁成「整体 26.」
            label: {
              show: true,
              position: "insideEndTop",
              formatter: `整体 ${overall.toFixed(1)}%`,
              fontSize: 10,
              color: c.axisLabel,
              backgroundColor: c.labelBg,
              padding: [1, 4],
              borderRadius: 3,
            },
          },
        },
        {
          name: "决策数",
          type: "line",
          yAxisIndex: 1,
          data: counts,
          smooth: false,
          symbol: "none",
          itemStyle: { color: c.junmeLine },
          lineStyle: { color: c.junmeLine, width: 1.5, type: "dashed" },
        },
      ],
    },
    true
  );

  if (hint) {
    hint.textContent = `峰值第 ${turns[peakIdx]} 巡 · 整体 ${overall.toFixed(1)}% · 仅显示决策数 ≥ ${JUNME_MIN_DECISIONS} 的巡目`;
  }
  if (note) {
    // 分母为什么用决策数、偏离为什么≠失误，写在标题的 ? 里；图下只留总量
    note.textContent = totalD
      ? `${totalD.toLocaleString("zh-CN")} 次打牌决策 · ${totalV.toLocaleString("zh-CN")} 次偏离 · ${overall.toFixed(1)}%`
      : "";
  }
}

/* ------------------------------ 四维决策走势 ------------------------------ */

const SKILL_TREND_SERIES = [
  { key: "heqie", name: "一般何切", color: "#2d6a4f" },
  { key: "furo", name: "副露判断", color: "#3d7ea6" },
  { key: "riichi", name: "立直判断", color: "#b68b38" },
  { key: "defense", name: "面对立直防守", color: "#c2614b" },
];
const SKILL_TREND_MIN_GAMES = 100;
const SKILL_TREND_WINDOW = 50;
const SKILL_TREND_MIN_DEC = 15;

export function renderSkillTrend(rows) {
  const host = document.getElementById("chartSkillTrend");
  const note = document.getElementById("skillTrendNote");
  if (!host) return;

  const usable = [...rows]
    .filter((g) => g.skills && Object.keys(g.skills).length)
    .sort((a, b) => (a.startTime < b.startTime ? -1 : a.startTime > b.startTime ? 1 : 0));

  if (usable.length < SKILL_TREND_MIN_GAMES) {
    if (charts.chartSkillTrend) {
      charts.chartSkillTrend.dispose();
      delete charts.chartSkillTrend;
    }
    if (!usable.length && rows.length > 0) {
      host.innerHTML = `<div class="empty">暂无四维决策画像（旧版数据集未包含四维统计）</div>`;
      if (note) note.textContent = "仅未过期的近期报告可通过 decisions --refresh 补齐";
    } else {
      host.innerHTML = `<div class="empty">样本不足 ${SKILL_TREND_MIN_GAMES} 局（当前 ${usable.length} 局），暂不出四维走势</div>`;
      if (note) note.textContent = `需要 ≥ ${SKILL_TREND_MIN_GAMES} 局带四维画像的对局`;
    }
    return;
  }

  const dates = [];
  const dataByKey = Object.fromEntries(SKILL_TREND_SERIES.map((s) => [s.key, []]));
  const decByKey = Object.fromEntries(SKILL_TREND_SERIES.map((s) => [s.key, []]));

  for (let i = SKILL_TREND_WINDOW - 1; i < usable.length; i += 1) {
    dates.push((usable[i].startTime || "").slice(0, 10));
    for (const s of SKILL_TREND_SERIES) {
      let dSum = 0;
      let mSum = 0;
      for (let j = i - SKILL_TREND_WINDOW + 1; j <= i; j += 1) {
        const cell = usable[j].skills?.[s.key];
        if (!cell) continue;
        dSum += cell[0] || 0;
        mSum += cell[1] || 0;
      }
      decByKey[s.key].push(dSum);
      dataByKey[s.key].push(dSum >= SKILL_TREND_MIN_DEC ? Number(((mSum / dSum) * 100).toFixed(1)) : null);
    }
  }

  const c = chartColors();
  const seriesColor = {
    heqie: c.skillHeqie,
    furo: c.skillFuro,
    riichi: c.skillRiichi,
    defense: c.skillDefense,
  };
  const slots = dates.map(() => ({ gap: false }));
  const tickLabels = buildTimeTicks(slots, dates, dates[0], dates[dates.length - 1], 7);
  const chart = ensureChart("chartSkillTrend");
  chart.setOption(
    {
      animation: false,
      grid: { left: 46, right: 16, top: 32, bottom: 26 },
      legend: { type: "scroll", top: 0, right: 8, itemWidth: 12, itemHeight: 6, textStyle: { fontSize: 11, color: c.legend } },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        formatter: (items) => {
          const idx = items?.[0]?.dataIndex ?? 0;
          const lines = [`<b>${dates[idx] || ""}</b>（近 ${SKILL_TREND_WINDOW} 局）`];
          for (const it of items || []) {
            const s = SKILL_TREND_SERIES.find((x) => x.name === it.seriesName);
            const d = s ? decByKey[s.key][idx] : 0;
            lines.push(
              it.value == null
                ? `${it.marker}${it.seriesName}：样本不足（${d} 次）`
                : `${it.marker}${it.seriesName}：<b>${it.value.toFixed(1)}%</b>（${d} 次）`
            );
          }
          return lines.join("<br>");
        },
      },
      xAxis: {
        type: "category",
        data: dates,
        axisTick: { show: false },
        axisLine: { lineStyle: { color: c.axisLine } },
        axisLabel: {
          color: c.axisLabel,
          fontSize: 10.5,
          interval: 0,
          formatter: (_, idx) => tickLabels[idx] || "",
        },
      },
      yAxis: {
        type: "value",
        scale: true,
        axisLabel: { color: c.axisLabel, fontSize: 10.5, formatter: "{value}%" },
        splitLine: { lineStyle: { color: c.splitLine } },
      },
      series: SKILL_TREND_SERIES.map((s) => ({
        name: s.name,
        type: "line",
        data: dataByKey[s.key],
        smooth: false,
        symbol: "none",
        connectNulls: false,
        lineStyle: { color: seriesColor[s.key] || s.color, width: 2 },
        itemStyle: { color: seriesColor[s.key] || s.color },
      })),
    },
    true
  );

  if (note) {
    note.textContent = `N=${usable.length} · ${SKILL_TREND_WINDOW} 局滑动加权一致率 · 单窗 < ${SKILL_TREND_MIN_DEC} 次留空`;
  }
}
