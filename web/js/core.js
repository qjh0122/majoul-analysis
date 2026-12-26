/**
 * 全局状态、筛选口径与统计函数。
 *
 * 这一层不碰 DOM，也不碰图表：改口径只需要看这一个文件。
 */

export const DATA_URL = "data/dataset.json";

export const state = {
  dataset: null,
  datasetFile: "data/dataset.json",
  // 4p / 3p：三麻与四麻段位体系互相独立，切换的是整套数据集，不是筛选条件
  variant: "4p",
  games: [],
  rooms: {},
  view: "overview",
  statTab: "base",  // 总览「数值指标」卡的子页签：base / riichi / states / furo
  threeTab: "base", // 三麻牌效率卡的子页签，与四麻同骨架但不是同一批指标
  // room 单选（牌谱屋的房间筛选也是单选）；time 用一个预设 + 自定起止
  filters: {
    room: "",
    time: { preset: "all", from: "", to: "" },
    rank: "",
    onlyAnalyzed: false,
    ratingMin: "",
  },
  sort: { key: "startTime", asc: false },
  window: 20,
  search: "",
  decisionUuid: "",
  reviewMode: "global", // global（全局恶手榜） / game（按对局） / quiz（盲测练习）
  reviewKind: "all",    // all / heqie / furo / riichi / defense
  reviewExpanded: false, // 全局恶手榜默认展示前 10 条，点按钮展开至 Top 30
  quizIdx: 0,
  quizOnlyWrong: false,
  quizShuffle: false,
  quizSeed: 1,
  quizPick: null,
  quizKey: null,
  quizTileIdx: null,
  skillTab: "profile",  // profile（四维画像） / trend（50 局滑动一致率走势）
  divergeGoodExpanded: false,
  divergeBadExpanded: false,
  baselineTarget: "",
  threeBaselineTarget: "",
};

export const charts = {};

/* ------------------------------ 时间筛选 ------------------------------ */

// 时间基准是「打开页面的今天」，与牌谱屋一致：本月就是当前自然月，
// 哪怕最近一局是上个月，也不会把上个月的数据冒充成「本月」。
// 数据里万一出现未来时间（时区或导入错误），退回到最新一局，避免窗口整个落空。
export function timeAnchor() {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const iso = state.games[0]?.startTime;
  if (!iso) return today;
  const last = new Date(`${iso.slice(0, 10)}T00:00:00`);
  return last > today ? last : today;
}

const pad2 = (n) => String(n).padStart(2, "0");
const isoDay = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
const DAY_MS = 864e5;

const TIME_LABELS = {
  all: "全部",
  w4: "最近 4 周",
  w13: "最近 13 周",
  w26: "最近 26 周",
  w52: "最近 52 周",
  m: "本月",
  pm: "上月",
  y: "今年",
  py: "去年",
  n100: "最近 100 场",
  n200: "最近 200 场",
  n300: "最近 300 场",
  n500: "最近 500 场",
  n1000: "最近 1000 场",
  n2000: "最近 2000 场",
  n3000: "最近 3000 场",
  n5000: "最近 5000 场",
};

// 预设 → { from, to, count }。from / to 是 YYYY-MM-DD，count 是「最近 N 场」。
export function timeBounds(time = state.filters.time) {
  const { preset, from, to } = time;
  if (preset === "all") return { from: "", to: "", count: 0 };
  if (preset === "custom") return { from: from || "", to: to || "", count: 0 };

  const anchor = timeAnchor();
  if (!anchor) return { from: "", to: "", count: 0 };

  if (/^n\d+$/.test(preset)) {
    return { from: "", to: "", count: Number(preset.slice(1)) };
  }
  if (/^w\d+$/.test(preset)) {
    const weeks = Number(preset.slice(1));
    // 含锚点当天：4 周 = 28 天，不是 29 天
    return { from: isoDay(new Date(anchor.getTime() - (weeks * 7 - 1) * DAY_MS)), to: isoDay(anchor), count: 0 };
  }
  if (preset === "m") {
    return {
      from: isoDay(new Date(anchor.getFullYear(), anchor.getMonth(), 1)),
      to: isoDay(new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0)),
      count: 0,
    };
  }
  if (preset === "pm") {
    return {
      from: isoDay(new Date(anchor.getFullYear(), anchor.getMonth() - 1, 1)),
      to: isoDay(new Date(anchor.getFullYear(), anchor.getMonth(), 0)),
      count: 0,
    };
  }
  if (preset === "y") {
    return { from: `${anchor.getFullYear()}-01-01`, to: `${anchor.getFullYear()}-12-31`, count: 0 };
  }
  if (preset === "py") {
    const y = anchor.getFullYear() - 1;
    return { from: `${y}-01-01`, to: `${y}-12-31`, count: 0 };
  }
  return { from: "", to: "", count: 0 };
}

export function timeLabel(time = state.filters.time) {
  if (time.preset !== "custom") return TIME_LABELS[time.preset] || "全部";
  if (time.from && time.to) return `${time.from} → ${time.to}`;
  if (time.from) return `${time.from} 起`;
  if (time.to) return `截至 ${time.to}`;
  return "自定时间";
}

/* ------------------------------ 工具函数 ------------------------------ */

export const fmt = {
  int: (v) => (v === null || v === undefined ? "-" : v.toLocaleString("zh-CN")),
  num: (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? "-" : v.toFixed(d)),
  pct: (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "-" : `${v.toFixed(d)}%`),
  date: (iso) => (iso ? iso.slice(2, 16).replace("T", " ") : "-"),
  day: (iso) => (iso ? iso.slice(2, 10) : "-"),
  signed: (v) => (v === null || v === undefined ? "-" : `${v > 0 ? "+" : ""}${v.toLocaleString("zh-CN")}`),
};

export const mean = (arr) => (arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : null);

export const median = (arr) => {
  if (!arr.length) return null;
  const s = arr.toSorted((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

export const stdev = (arr) => {
  if (arr.length < 2) return null;
  const m = mean(arr);
  return Math.sqrt(arr.reduce((a, b) => a + (b - m) ** 2, 0) / (arr.length - 1));
};

export const quantile = (arr, q) => {
  if (!arr.length) return null;
  const s = arr.toSorted((a, b) => a - b);
  const pos = (s.length - 1) * q;
  const lo = Math.floor(pos);
  const hi = Math.ceil(pos);
  return lo === hi ? s[lo] : s[lo] + (s[hi] - s[lo]) * (pos - lo);
};

// 房间中文名由后端给一张表：逐局重复存一份标签既费字节，也会和 dataset.py 的映射走散

export const roomName = (g) => state.rooms[g.room] || g.room || "未知";

// 段位代码 → 牌谱屋的 level 数值（豪1=1 … 豪3=3、圣1=4 … 圣3=6）。
// 安定段位的 result 用的是同一套刻度，比较两者才能判断「高于/低于当前段位」。

export const DAN_LEVEL_BASE = { Cl: -6, Ex: -3, Ms: 0, St: 3 };

export const danToLevel = (dan) => {
  if (!dan || dan.length < 3) return null;
  const base = DAN_LEVEL_BASE[dan.slice(0, 2)];
  const minor = Number(dan[2]);
  if (base === undefined || !minor) return null;
  return base + minor;
};


/* ------------------------------ 数据筛选 ------------------------------ */

export function applyFilters(opts = {}) {
  // 段位页不看筛选：段位分是连续累积的历史，只截中间一段会画出「从某个分数突然
  // 开始」的假曲线，段起点与升段线也会跟着错位。要看全量就显式要全量。
  if (opts.all) return state.games;
  const f = state.filters;

  // 房间先于时间：牌谱屋的「最近 100 场」是在当前房间/规则下数的。
  // 反过来先取全局最近 100 场再按房间裁，玉南筛出来就不是 100 场了。
  let rows = f.room ? state.games.filter((g) => g.room === f.room) : state.games;

  // 范围条件再于属性条件：「最近 100 场」定义的是取样范围，不是质量条件。
  // 反过来先筛 rating 再取前 100，样本会一直停在 100，看不出有多少局被剔掉。
  const bounds = timeBounds(f.time);
  if (bounds.count) {
    rows = rows.slice(0, bounds.count);
  } else if (bounds.from || bounds.to) {
    rows = rows.filter((g) => {
      const day = (g.startTime || "").slice(0, 10);
      if (bounds.from && day < bounds.from) return false;
      if (bounds.to && day > bounds.to) return false;
      return true;
    });
  }

  if (f.rank) rows = rows.filter((g) => String(g.rank) === f.rank);
  if (f.onlyAnalyzed) rows = rows.filter((g) => g.rating !== null);

  // Rating 下限：剔除异常低分局，避免少数极端值拉低均值。
  // 它同时会剔掉未评分的局，所以调用方要把被剔除的局数显式告诉用户。
  if (!opts.skipRating && f.ratingMin !== "") {
    const lo = Number(f.ratingMin);
    rows = rows.filter((g) => g.rating !== null && g.rating >= lo);
  }

  return rows;
}

// 被 Rating 下限剔除的局数，用于在样本徽标上标出来（否则分母悄悄变小）

export function ratingDropped() {
  const lo = state.filters.ratingMin;
  if (lo === "") return 0;
  return applyFilters({ skipRating: true }).filter((g) => g.rating !== null && g.rating < Number(lo)).length;
}

export function analyzedOnly(rows) {
  return rows.filter((g) => g.rating !== null);
}

/* ------------------------------ 统计口径 ------------------------------ */

export function computeStats(rows) {
  const n = rows.length;
  const ranks = rows.map((g) => g.rank).filter((r) => r >= 1 && r <= 4);
  const analyzed = analyzedOnly(rows);
  const ratings = analyzed.map((g) => g.rating);
  const mrs = analyzed.map((g) => g.matchRate).filter((v) => v !== null);

  const sumMatches = analyzed.reduce((a, g) => a + (g.matches || 0), 0);
  const sumTotal = analyzed.reduce((a, g) => a + (g.total || 0), 0);

  const counts = [1, 2, 3, 4].map((r) => ranks.filter((x) => x === r).length);

  return {
    n,
    analyzedCount: analyzed.length,
    avgRank: mean(ranks),
    firstRate: ranks.length ? (counts[0] / ranks.length) * 100 : null,
    secondRate: ranks.length ? (counts[1] / ranks.length) * 100 : null,
    fourthRate: ranks.length ? (counts[3] / ranks.length) * 100 : null,
    counts,
    medianRating: median(ratings),
    meanRating: mean(ratings),
    weightedMr: sumTotal ? (sumMatches / sumTotal) * 100 : null,
    simpleMr: mean(mrs),
    ratingSd: stdev(ratings),
  };
}

/* ------------------------------ 渲染：KPI ------------------------------ */

export function rollingMean(values, win) {
  return values.map((_, i) => {
    const from = Math.max(0, i - win + 1);
    const slice = values.slice(from, i + 1);
    return mean(slice);
  });
}

export function spearman(xs, ys) {
  const rank = (arr) => {
    const pairs = arr.map((v, i) => [v, i]).sort((a, b) => a[0] - b[0]);
    const r = new Array(arr.length);
    let i = 0;
    while (i < pairs.length) {
      let j = i;
      while (j + 1 < pairs.length && pairs[j + 1][0] === pairs[i][0]) j += 1;
      const avg = (i + j) / 2 + 1;
      for (let k = i; k <= j; k += 1) r[pairs[k][1]] = avg;
      i = j + 1;
    }
    return r;
  };
  const rx = rank(xs);
  const ry = rank(ys);
  const mx = mean(rx);
  const my = mean(ry);
  let num = 0;
  let dx = 0;
  let dy = 0;
  for (let i = 0; i < xs.length; i += 1) {
    num += (rx[i] - mx) * (ry[i] - my);
    dx += (rx[i] - mx) ** 2;
    dy += (ry[i] - my) ** 2;
  }
  return dx && dy ? num / Math.sqrt(dx * dy) : 0;
}

export const normCdf = (z) => {
  const erf = (x) => {
    const s = Math.sign(x);
    const ax = Math.abs(x);
    const t = 1 / (1 + 0.3275911 * ax);
    const y =
      1 -
      ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) *
        t *
        Math.exp(-ax * ax);
    return s * y;
  };
  return 0.5 * (1 + erf(z / Math.SQRT2));
};

export function effTotals(rows) {
  const withStats = rows.filter((g) => g.kyoku > 0);
  const sum = (key) => withStats.reduce((a, g) => a + (g[key] || 0), 0);
  return {
    games: withStats.length,
    kyoku: sum("kyoku"),
    agari: sum("agari"),
    houjuu: sum("houjuu"),
    tsumo: sum("tsumo"),
    reach: sum("reach"),
    furo: sum("furo"),
    furoHands: sum("furoHands"),
    ryukyoku: sum("ryukyoku"),
    winPts: sum("winPts"),
    dealPts: sum("dealPts"),
    scorePts: sum("scoreDelta"),
    // A 档细分：指标都存分子，比率在这里按统一分母算，避免各处各除各的
    // 旧数据集尚未重跑 reports 时缺 houjuuHands，退回 houjuu 兜底
    houjuuHands: withStats.reduce((a, g) => a + (g.houjuuHands ?? g.houjuu ?? 0), 0),
    reachAgari: sum("reachAgari"),
    reachHoujuu: sum("reachHoujuu"),
    reachDeclareHoujuu: sum("reachDeclareHoujuu"),
    reachRyukyoku: sum("reachRyukyoku"),
    reachFirst: sum("reachFirst"),
    reachChase: sum("reachChase"),
    reachChased: sum("reachChased"),
    reachIncome: sum("reachIncome"),
    reachExpense: sum("reachExpense"),
    reachJunme: sum("reachJunmeSum"),
    agariJunme: sum("agariJunmeSum"),
    agariReach: sum("agariReach"),
    agariFuro: sum("agariFuro"),
    houjuuReach: sum("houjuuReach"),
    houjuuFuro: sum("houjuuFuro"),
    houjuuToReach: sum("houjuuToReach"),
    houjuuToFuro: sum("houjuuToFuro"),
    furoAgari: sum("furoAgari"),
    furoHoujuu: sum("furoHoujuu"),
    furoRyukyoku: sum("furoRyukyoku"),
    bombed: sum("bombed"),
    bombedPts: sum("bombedPts"),
    uraWin: sum("uraWin"),
    uraHit: sum("uraHit"),
    maxHonba: withStats.reduce((m, g) => Math.max(m, g.maxHonba || 0), 0),
    // 亲/子拆分仅对含 oyaKyokus 的对局统计，避免未回填老局污染子家分母
    ...(() => {
      const oyaRows = withStats.filter((g) => (g.oyaKyokus || 0) > 0);
      const oSum = (k) => oyaRows.reduce((a, g) => a + (g[k] || 0), 0);
      const oyaKyokus = oSum("oyaKyokus");
      const oyaAgari = oSum("oyaAgari");
      const oyaHoujuu = oSum("oyaHoujuu");
      const oyaWinPts = oSum("oyaWinPts");
      const oyaDealPts = oSum("oyaDealPts");
      const totalK = oSum("kyoku");
      const totalA = oSum("agari");
      const totalH = oyaRows.reduce((a, g) => a + (g.houjuuHands ?? g.houjuu ?? 0), 0);
      const totalW = oSum("winPts");
      const totalD = oSum("dealPts");
      return {
        oyaGames: oyaRows.length,
        oyaKyokus,
        oyaAgari,
        oyaHoujuu,
        oyaWinPts,
        oyaDealPts,
        koKyokus: Math.max(0, totalK - oyaKyokus),
        koAgari: Math.max(0, totalA - oyaAgari),
        koHoujuu: Math.max(0, totalH - oyaHoujuu),
        koWinPts: Math.max(0, totalW - oyaWinPts),
        koDealPts: Math.max(0, totalD - oyaDealPts),
      };
    })(),
  };
}

/* ------------------------------ 段位重算 ------------------------------ */

// 段位页的三块内容默认按全部对局算，但筛选器是贯通所有视图的——
// 改成按筛选重算之后，「最近三个月在圣1 涨了多少」「筛玉之间时的安定段位」
// 才有答案。公式常量由后端随 dataset 下发，避免前端另抄一份表。

const rankConstants = () => state.dataset?.rankPoints?.constants || null;

export function danLabel(dan) {
  const c = rankConstants();
  if (!c || !dan || dan.length < 3) return dan || "未知";
  const major = c.danMajor[dan.slice(0, 2)];
  const minor = Number(dan[2]);
  return major ? `${c.levelNames[major - 1]}${minor}` : dan;
}

// 单局段位点。与 rankpts.delta_point 同口径：先加顺位/房间加成，再向上取整，
// 四位额外扣该小段的罚分。
export function deltaPoint(room, rank, scoreDelta, { penalty = 0 } = {}) {
  const c = rankConstants();
  if (!c || !c.modeDelta[room] || rank < 1 || rank > 4 || scoreDelta == null) return 0;
  const value = scoreDelta / 1000 + c.rankDelta[rank - 1] + c.modeDelta[room][rank - 1];
  return Math.ceil(value) - (rank === 4 ? penalty : 0);
}

// 按筛选后的对局重画段位轨迹。
// 刻意不重新累加 pt：窗口可能从某一段的中间开始，累加会把起点算成段起始分，
// 图上就出现一段不存在的爬升。直接取每局打完时的段内分（danScore），
// 首点的「局前分」= 首局 danScore − 该局 pt，因此从任何窗口切入都是连续的。
export function computeSegments(rows) {
  const ordered = rows
    .filter((g) => g.dan && g.danScore != null && g.pt != null && g.startTime)
    .sort((a, b) => (a.startTime < b.startTime ? -1 : a.startTime > b.startTime ? 1 : 0));

  const out = [];
  let cur = null;
  for (const g of ordered) {
    if (!cur || cur.dan !== g.dan) {
      cur = {
        dan: g.dan,
        label: danLabel(g.dan),
        // startPoint 是「窗口内这一局的局前分」，segStart 才是这个段位的固定起始分
        startPoint: g.danScore - g.pt,
        segStart: g.danStart,
        maxPoint: g.danMax,
        dropPoint: 0,
        points: [g.danScore - g.pt],
        dates: [g.startTime.slice(0, 10)],
        rooms: {},
        games: 0,
        endPoint: g.danScore,
      };
      out.push(cur);
    }
    cur.points.push(g.danScore);
    cur.dates.push(g.startTime.slice(0, 10));
    cur.rooms[g.room] = (cur.rooms[g.room] || 0) + 1;
    cur.games += 1;
    cur.endPoint = g.danScore;
  }
  return out;
}

// 安定段位（牌谱屋 estimateStableLevel2 口径），按筛选后的对局重算。
// 只认玉/王座：其余房间的罚分表不同，牌谱屋会换算法，这里宁可返回 null。
export const STABLE_MIN_GAMES = 100;
// 低于这个局数，比例类指标（一位率、和了率…）一个对局就能改变几个百分点，
// 页头会挂一句提示；四象限、滚动均位也各自用这个门槛。
export const SMALL_SAMPLE = 20;

// 房间中文名。四麻三麻各一套：三麻都带「三」前缀，东场单独标出来。
// 之前每个卡片各写一份字面量，改一处漏一处，这里统一。
const ROOM_CN = {
  Gold: "金之间",
  Jade: "玉之间",
  Throne: "王座间",
  "Gold East": "金之间（东）",
  "Jade East": "玉之间（东）",
  "Throne East": "王座间（东）",
};
const ROOM_CN_3P = {
  Gold: "三金南",
  Jade: "三玉南",
  Throne: "三王座南",
  "Gold East": "三金东",
  "Jade East": "三玉东",
  "Throne East": "三王座东",
};

export function roomLabel(room, variant = "4p") {
  if (!room) return "";
  return (variant === "3p" ? ROOM_CN_3P : ROOM_CN)[room] || room;
}

export function computeStableLevel(rows, room) {
  const c = rankConstants();
  // 非玉/王座没有对应的罚分表，直接判「不适用」，不能落到「样本不足」上
  if (!c || (room !== "Jade" && room !== "Throne")) return { insufficient: true, reason: "room", room, games: 0 };

  const scoped = rows.filter(
    (g) => g.room === room && g.rank >= 1 && g.rank <= 4 && g.scoreDelta != null
  );
  const n = scoped.length;
  if (n < STABLE_MIN_GAMES) return { insufficient: true, reason: "few", games: n, room };

  const counts = [1, 2, 3, 4].map((r) => scoped.filter((g) => g.rank === r).length);
  const rates = counts.map((k) => k / n);
  // 四位率为 0 时闭式解会除以 0：样本够多也可能走到这里
  if (!rates[3]) return { insufficient: true, reason: "noFourth", games: n, room };

  const avgs = counts.map((k, i) => {
    const subset = scoped.filter((g) => g.rank === i + 1);
    return k ? mean(subset.map((g) => 25000 + g.scoreDelta)) : BASE_POINT_JS;
  });
  const components = avgs.map((avg, i) => deltaPoint(room, i + 1, avg - BASE_POINT_JS));
  const expected = rates.reduce((acc, rate, i) => acc + rate * components[i], 0);
  const level = expected / (rates[3] * 15) - 10;

  return {
    room,
    games: n,
    level,
    label: level >= 4 ? `圣${(level - 3).toFixed(2)}` : `豪${level.toFixed(2)}`,
    expectedPoint: Math.round(expected * 1000) / 1000,
    components,
    fourthRate: Math.round(rates[3] * 10000) / 100,
    insufficient: false,
  };
}

function danPartsJS(dan) {
  const c = rankConstants();
  if (!c || !dan || dan.length < 3) return null;
  const major = c.danMajor[dan.slice(0, 2)];
  const minor = parseInt(dan[2], 10);
  return major && minor >= 1 && minor <= 3 ? [major, minor] : null;
}

// 逐级搜索版安定段位。闭式解 expected/(四位率×15)−10 把「段位→罚分」当成一条
// 等斜率直线，只在豪/圣这一段近似成立；算出超过圣3 会给出「圣127」这种不存在的
// 段位。这里沿当前段位→魂天逐级试算，每级用该级自己的罚分与主场房间，
// 魂天换 KONTEN_DELTA 固定表。期望由正转负的那一级就是答案；一路为正到魂天
// 则返回「魂+」并给到魂天的局数。
//
// 四麻与三麻共用这一份：差别只在常量表（基准点、顺位档数、罚分），
// 所以入口收的是聚合值而不是逐局——三麻本来就没有逐局记录。
export function searchStableAgg({ rates, deltas, startMajor, startMinor, score, room, games }) {
  const c = rankConstants();
  if (!c || !c.levelRoom || !c.penalty || !c.maxPoints || !rates || !rates.length) {
    return { insufficient: true, reason: "room", room, games: games || 0 };
  }
  const seats = rates.length;
  const n = games || 0;
  // 罚分扣在最后一位上：四麻是四位，三麻是三位。三麻没有「四位率」，
  // 所以这里不写死 4，而是看这一套表有几档。
  if (!rates[seats - 1]) return { insufficient: true, reason: "noFourth", games: n, room };

  const roomOf = (major) => c.levelRoom[major] || room;
  const maxPointOf = (major, minor) =>
    major >= 6 ? c.kontenMaxPoints || 2000 : c.maxPoints[(major - 1) * 3 + minor - 1];
  const expectAt = (major, minor) => {
    const here = roomOf(major);
    if (major >= 6) {
      const d = c.kontenDelta && c.kontenDelta[here];
      return d ? rates.reduce((acc, r, i) => acc + r * d[i], 0) : null;
    }
    const penalty = c.penalty[(major - 1) * 3 + minor - 1];
    return rates.reduce((acc, r, i) => {
      const base =
        Math.ceil(deltas[i] / 1000 + c.rankDelta[i]) + ((c.modeDelta[here] || [])[i] || 0);
      return acc + r * (base - (i === seats - 1 ? penalty : 0));
    }, 0);
  };

  const labelOf = (major, minor) =>
    major >= 6 ? "魂天" : `${c.levelNames[major - 1]}${minor}`;

  const first = expectAt(startMajor, startMinor);
  if (first == null) return { insufficient: true, reason: "room", room, games: n };

  const ladder = [
    { label: labelOf(startMajor, startMinor), room: roomOf(startMajor), expected: Math.round(first * 100) / 100 },
  ];
  let crossing = null;
  const downward = first <= 0;

  if (!downward) {
    let major = startMajor;
    let minor = startMinor;
    while (major < 6) {
      if (minor >= 3) {
        major += 1;
        minor = 1;
      } else {
        minor += 1;
      }
      const value = expectAt(major, minor);
      if (value == null) break;
      ladder.push({
        label: labelOf(major, minor),
        room: roomOf(major),
        expected: Math.round(value * 100) / 100,
      });
      const prev = ladder[ladder.length - 2];
      if (prev.expected > 0 && value <= 0) {
        crossing = { from: prev.label, frac: prev.expected / (prev.expected - value) };
        break;
      }
    }
  } else {
    // 当前段位为负 → 向下走，到该房间下限为止。不跨房间：
    // 「你会掉到杰之间」不是玩家会做的事，牌谱屋也只在单一 mode 内搜。
    const floor = (c.levelFloor && c.levelFloor[roomOf(startMajor)]) || [3, 1];
    let major = startMajor;
    let minor = startMinor;
    for (let guard = 0; guard < 20; guard += 1) {
      if (major === floor[0] && minor === floor[1]) break;
      if (minor <= 1) {
        major -= 1;
        minor = 3;
      } else {
        minor -= 1;
      }
      if (major < 3) break;
      const value = expectAt(major, minor);
      if (value == null) break;
      const label = labelOf(major, minor);
      ladder.push({ label, room: roomOf(major), expected: Math.round(value * 100) / 100 });
      if (value > 0) {
        crossing = { from: label, frac: 0, downward: true };
        break;
      }
    }
  }

  const top = ladder[ladder.length - 1];
  const out = {
    room,
    games: n,
    rates,
    lastRate: Math.round(rates[seats - 1] * 10000) / 100,
    ladder,
    insufficient: false,
    saturated: !downward && top.expected > 0,
    belowFloor: downward && !crossing,
  };
  if (seats === 4) out.fourthRate = Math.round(rates[3] * 10000) / 100;

  if (crossing && crossing.downward) {
    out.label = `${crossing.from}（${top.expected >= 0 ? "+" : ""}${top.expected.toFixed(2)}）`;
    return out;
  }
  if (crossing) {
    out.label = `${crossing.from}+${crossing.frac.toFixed(2)}`;
    return out;
  }
  if (out.belowFloor) {
    out.label = `${top.label}-`;
    return out;
  }

  out.label = "魂+";
  out.drift = top.expected;
  if (startMajor && startMinor) {
    let major = startMajor;
    let minor = startMinor;
    let here = score == null ? maxPointOf(major, minor) / 2 : score;
    let total = 0;
    for (let guard = 0; guard < 20 && major < 6; guard += 1) {
      const value = expectAt(major, minor);
      if (!value || value <= 0) {
        total = null;
        break;
      }
      total += Math.ceil(Math.max(0, maxPointOf(major, minor) - here) / value);
      if (minor >= 3) {
        major += 1;
        minor = 1;
      } else {
        minor += 1;
      }
      if (major >= 6) break;
      here = maxPointOf(major, minor) / 2;
    }
    out.gamesToKonten = total;
  }
  return out;
}

// 四麻入口：从逐局聚合成顺位率与各顺位平均点数差，再交给上面的搜索。
export function searchStableLevel(rows, room, variant = "4p") {
  // 顺位率只用主房间的实测数据，跨房间时沿用同一组——不加折减，
  // 所以结果是「按现在这个顺位结构一直打」的上界，图注里要写明。
  // 档数按玩法取：四麻四位扣罚分，三麻三位扣罚分。写死 4 会让三麻永远判「没有四位局」。
  const seats = variant === "3p" ? 3 : 4;
  const scoped = rows.filter(
    (g) => g.rank >= 1 && g.rank <= seats && g.scoreDelta != null && (!room || g.room === room)
  );
  const n = scoped.length;
  if (n < SMALL_SAMPLE) return { insufficient: true, reason: "few", games: n, room };

  const counts = Array.from({ length: seats }, (_, i) => scoped.filter((g) => g.rank === i + 1).length);
  const rates = counts.map((k) => k / n);
  if (!rates[seats - 1]) return { insufficient: true, reason: "noFourth", games: n, room };
  const deltas = counts.map((k, i) =>
    k ? mean(scoped.filter((g) => g.rank === i + 1).map((g) => g.scoreDelta)) : 0
  );

  // 从当前段位出发，不是从杰1：牌谱屋 estimateStableLevel 也从当前 level 开始。
  // 从杰1 起步会把「圣1 用最近 100 场的差数据」算成「杰2」——零点确实在杰段，
  // 但玩家不会去打杰之间，这个结论没有意义。
  const latest = [...scoped]
    .filter((g) => g.dan)
    .sort((a, b) => (a.startTime < b.startTime ? 1 : -1))[0];
  const parts = latest ? danPartsJS(latest.dan) : null;

  return searchStableAgg({
    rates,
    deltas,
    startMajor: parts ? parts[0] : 3,
    startMinor: parts ? parts[1] : 1,
    score: latest ? latest.danScore : null,
    room,
    games: n,
  });
}

const BASE_POINT_JS = 25000;
