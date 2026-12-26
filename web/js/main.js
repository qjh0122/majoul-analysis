/**
 * 入口：筛选器绑定、视图切换、首次加载。
 *
 * 这里只做编排，具体渲染都在 charts.js / views.js。
 */

import { DATA_URL, SMALL_SAMPLE, applyFilters, charts, computeSegments, computeStats, fmt, ratingDropped, roomName, state, timeLabel } from "./core.js";
import { renderEffTrend, renderJunmeChart, renderMonthlyVolume, renderMrHist, renderRankChart, renderRankPoints, renderRankTrend, renderRankTrendNote, renderRatingBins, renderRatingHist, renderRoomChart, renderSkillTrend, renderThreeRankChart, renderTrend } from "./charts.js";
import { initTips, loadQuizStore, quizNormAction, renderBaseline, renderCurrentSegment, renderDecisions, renderDivergence, renderStats, renderKpis, renderProcessOutcome, renderRecent, renderSeatStats, renderSelfcheck, renderSkillProfile, renderStableLevel, renderStyleStrip, renderTable, renderThree, renderThreeBaseline, renderThreeRank, saveQuizStore, threeDefaultRoom, threeRoomOf } from "./views.js";

// 三麻的逐局反推与牌谱屋聚合会差几百分（个别局的顺位/点数读取有偏差，逐局累积），
// 后端生成数据集时按房间把残差摊到末段各局，使末点精确等于聚合值。前端按筛选
// 重算阶梯后要做同一件事，否则「当前段位刻度」会比牌谱屋高出一截。
function alignTail(segments, target) {
  if (!segments.length || target == null) return 0;
  const last = segments[segments.length - 1];
  const drift = target - last.endPoint;
  const n = last.points.length - 1;
  if (!drift || n <= 0) return 0;
  const step = drift / n;
  last.points = last.points.map((p, i) => (i === 0 ? p : p + step * i));
  last.endPoint = target;
  return drift;
}

export function renderAll() {
  const rows = applyFilters();
  // 三麻没有逐局记录（牌谱屋的 records 接口要验证码），所有按局统计的卡片都不成立，
  // 只渲染聚合总览，其余视图在导航里就不出现
  if (state.variant === "3p") {
    const emptyBanner = document.getElementById("emptyFilterBanner");
    if (emptyBanner) emptyBanner.hidden = true;
    syncMobileFilterBtn();
    // 三麻的逐局清单现在有了（crawl 从姊妹站点抓），所以走势与四麻走同一条路。
    // 段位页不看筛选（与四麻同一口径）：段位分是连续累积的历史，只截一段会画出
    // 「从某个分数突然开始」的假曲线。总览仍按房间筛选——那里的牌效率是聚合值。
    const room = state.filters.room;
    const rows = applyFilters();
    const allRows = applyFilters({ all: true });
    const segments = computeSegments(allRows);
    const all = threeRoomOf(state.dataset, room);
    // 末点对齐到牌谱屋的聚合值：「全部」时取最近一局所在房间的（段位分是账号唯一
    // 一套，最后一局在哪个房间，那个房间的聚合值就是当前分）
    const lastRoom = allRows.length
      ? allRows.toSorted((a, b) => (a.startTime < b.startTime ? 1 : -1))[0].room
      : null;
    alignTail(
      segments,
      state.dataset?.rooms?.[lastRoom || state.dataset?.defaultRoom]?.level?.score
    );
    // 页头徽标是四麻的口径（已分析/剔除），三麻不适用；留着上一份数据集的数字
    // 会让人以为三麻也有那么多局，所以这里改写成本数据集的口径
    const played = state.dataset?.stats?.played ?? 0;
    const total = state.dataset?.stats?.total ?? 0;
    const badge = document.getElementById("sampleBadge");
    const badgeGames = rows.length;
    if (badge) {
      // 没有逐局清单的三麻数据集（例如别人的）只能按聚合报，不能写「样本 0 局」
      badge.innerHTML = played
        ? `样本 <b>${badgeGames}</b> 局 · 逐局清单 <b>${played}</b> 局`
        : `样本 <b>${total}</b> 局 · 聚合统计`;
    }
    renderThree(state.dataset, room);
    // segments 是全量阶梯（走势），rows 是筛选后的对局（安定段位）——两者分工与四麻一致
    renderThreeRank(state.dataset, room, segments, rows);
    renderThreeRankChart(state.dataset, room, all);
    // 传对齐后的 segments 而不是 rows：renderRankPoints 拿到 rows 会自己再算一遍，
    // 把末点对齐覆盖掉，刻度与曲线末端又会分叉
    renderRankPoints([], {
      segments,
      ids: { chart: "threeRankPoints", hint: "threeRankHint", note: "threeRankNote" },
      emptyNote: played
        ? "这批数据里没有可画的对局。"
        : "还没有三麻逐局清单：先跑 python -m majoul crawl --modes 22,24，再跑 majoul three。",
    });
    return;
  }
  // 段位页：走势图与刻度固定吃全量（截一段会画出假起点），安定段位吃筛选后的样本
  // ——牌谱屋也是这个分工。徽标跟着安定卡走，因为它是这一页唯一响应筛选的数。
  const allRows = state.view === "rank" ? applyFilters({ all: true }) : null;
  const s = computeStats(rows);
  const dropped = ratingDropped();

  const emptyBanner = document.getElementById("emptyFilterBanner");
  if (emptyBanner) {
    emptyBanner.hidden = !(state.variant !== "3p" && state.games.length > 0 && rows.length === 0);
  }
  syncMobileFilterBtn();

  document.getElementById("sampleBadge").innerHTML =
    `样本 <b>${s.n}</b> 局 · 已分析 <b>${s.analyzedCount}</b> 局` +
    (s.analyzedCount < s.n ? ` · ${s.n - s.analyzedCount} 局仅有元数据` : "") +
    (dropped ? ` · 已按 Rating ≥ ${state.filters.ratingMin} 剔除 <b>${dropped}</b> 局` : "") +
    // 1 局也能算出「一位率 0%」这种数，不给提示会被当成结论
    (s.n > 0 && s.n < SMALL_SAMPLE ? ` · <b>样本少，比例波动大</b>` : "");

  renderKpis(rows);
  if (state.view === "overview") {
    renderStyleStrip(rows);
    renderStats(rows);
    renderRecent(rows);
    renderBaseline(rows);
    renderRankChart(rows);
    const rankTrend = renderRankTrend(rows);
    renderRankTrendNote(rows, rankTrend);
  }
  if (state.view === "games") {
    renderTable(rows);
  }
  if (state.view === "trend") {
    renderTrend(rows);
    renderEffTrend(rows);
    renderMonthlyVolume(rows);
    renderMrHist(rows);
    renderRoomChart(rows);
  }
  if (state.view === "rank") {
    renderRankPoints(allRows);
    renderStableLevel(rows);
    renderCurrentSegment(allRows);
  }
  if (state.view === "review") {
    renderDecisions(rows);
  }
  if (state.view === "diag") {
    renderProcessOutcome(rows);
    renderRatingBins(rows);
    renderSelfcheck(state.dataset?.insights, rows);
    renderRatingHist(rows);
    renderJunmeChart(rows);
    renderDivergence(rows);
    renderSkillProfile(rows);
    if (state.skillTab === "trend") renderSkillTrend(rows);
    renderSeatStats(rows);
  }
}

// 三麻的视图 id 与四麻不同名：overview → view-three、rank → view-three-rank。
// 其余四个视图没有对应容器，applyNavForVariant 会把按钮藏掉。
const THREE_VIEWS = { overview: "three", rank: "three-rank" };

export function switchView(view, { push = false } = {}) {
  if (state.variant === "3p" && !(view in THREE_VIEWS)) view = "overview";
  state.view = view;
  const target = state.variant === "3p" ? THREE_VIEWS[view] || "three" : view;
  document.querySelectorAll(".nav-item").forEach((b) => {
    const active = b.dataset.view === view;
    b.classList.toggle("is-active", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("is-active", v.id === `view-${target}`));
  syncFilterControls();
  if (push) writeHash(true);
}

let hashSyncLock = false;
let hashListenerBound = false;
let roomChartEventBound = false;

function buildHash() {
  const p = new URLSearchParams();
  if (state.view && state.view !== "overview") p.set("view", state.view);
  if (state.filters.room) p.set("room", state.filters.room);
  const t = state.filters.time;
  if (t.preset && t.preset !== "all") p.set("tp", t.preset);
  if (t.preset === "custom" && t.from) p.set("from", t.from);
  if (t.preset === "custom" && t.to) p.set("to", t.to);
  if (state.filters.rank) p.set("rank", state.filters.rank);
  if (state.filters.ratingMin) p.set("rmin", state.filters.ratingMin);
  if (state.filters.onlyAnalyzed) p.set("oa", "1");
  if (state.view === "review") {
    if (state.reviewMode && state.reviewMode !== "global") p.set("rmode", state.reviewMode);
    if (state.reviewKind && state.reviewKind !== "all") p.set("rkind", state.reviewKind);
    if (state.reviewMode === "game" && state.decisionUuid) p.set("uuid", state.decisionUuid);
  }
  const s = p.toString();
  return s ? `#${s}` : "";
}

function writeHash(push = false) {
  if (hashSyncLock) return;
  const next = buildHash();
  if (location.hash === next) return;
  try {
    const url = `${location.pathname}${location.search}${next}`;
    if (push) history.pushState(null, "", url);
    else history.replaceState(null, "", url);
  } catch {
    // 某些严格沙盒下 history API 受限时忽略
  }
}

function applyHash() {
  const raw = location.hash.replace(/^#/, "");
  const p = new URLSearchParams(raw);
  const validViews = state.variant === "3p" ? ["overview", "rank"] : ["overview", "trend", "rank", "games", "review", "diag"];
  const v = p.get("view");
  const nextView = validViews.includes(v) ? v : "overview";

  const f = state.filters;
  f.room = p.get("room") || "";
  const tp = p.get("tp") || "all";
  f.time = { preset: tp, from: tp === "custom" ? p.get("from") || "" : "", to: tp === "custom" ? p.get("to") || "" : "" };
  f.rank = p.get("rank") || "";
  f.ratingMin = p.get("rmin") || "";
  f.onlyAnalyzed = p.get("oa") === "1";

  const rmode = p.get("rmode");
  state.reviewMode = ["global", "game", "quiz"].includes(rmode) ? rmode : "global";
  const rkind = p.get("rkind");
  state.reviewKind = ["all", "heqie", "furo", "riichi", "defense"].includes(rkind) ? rkind : "all";
  state.decisionUuid = p.get("uuid") || "";

  const rankEl = document.getElementById("rankFilter");
  const ratingEl = document.getElementById("ratingFilter");
  const onlyEl = document.getElementById("onlyAnalyzed");
  if (rankEl) rankEl.value = f.rank;
  if (ratingEl) ratingEl.value = f.ratingMin;
  if (onlyEl) onlyEl.checked = f.onlyAnalyzed;
  syncFilterChips();

  hashSyncLock = true;
  switchView(nextView);
  hashSyncLock = false;
}

function activeFilterCount() {
  const f = state.filters;
  let n = 0;
  if (f.room) n += 1;
  if (f.time.preset !== "all") n += 1;
  if (f.rank) n += 1;
  if (f.ratingMin) n += 1;
  if (f.onlyAnalyzed) n += 1;
  return n;
}

function syncMobileFilterBtn() {
  const btn = document.getElementById("mobileFilterToggle");
  if (!btn) return;
  const n = activeFilterCount();
  btn.textContent = n ? `筛选 (${n})` : "筛选";
  btn.classList.toggle("is-active", n > 0);
}

// 筛选条按「视图 × 玩法」决定显示哪些控件。
// 关键一条：段位页的走势图固定吃全量（截一段会画出假起点），但安定段位要看筛选后的
// 样本——牌谱屋也是这个分工。所以段位页的筛选条必须留着，只是不喂给走势图。
// 三麻总览是各房间聚合值，时间/位次/Rating 对它无效，只留房间；段位页才放开时间。
function syncFilterControls() {
  const three = state.variant === "3p";
  const rankView = state.view === "rank";
  const show = { time: !three || rankView, rank: !three, rating: !three, only: !three };
  const set = (id, on) => {
    const el = document.getElementById(id);
    if (el) el.style.display = on ? "" : "none";
  };
  set("timeFilter", show.time);
  set("rankFilter", show.rank);
  set("ratingFilter", show.rating);
  const onlyWrap = document.getElementById("onlyAnalyzed")?.closest(".switch");
  if (onlyWrap) onlyWrap.style.display = show.only ? "" : "none";
  const filters = document.getElementById("filters");
  if (filters) filters.style.display = "";
}

// 三麻没有逐局记录，趋势 / 对局 / 复盘 / 诊断都无从计算。导航直接裁掉，
// 而不是留一个点进去只看到空态的入口；能算的两块（总览、段位）照常保留。
function applyNavForVariant() {
  const three = state.variant === "3p";
  const allowed = ["overview", "rank"];
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.hidden = three && !allowed.includes(b.dataset.view);
  });
  // 控件显隐交给 syncFilterControls（它还要看当前是哪个视图）。
  const keep = three && !allowed.includes(state.view) ? "overview" : state.view;
  switchView(keep);
}

export function refreshCharts() {
  Object.values(charts).forEach((c) => c.resize());
}

/* ------------------------------ 筛选器初始化 ------------------------------ */

// chips 的内容随数据集变化（房间、月份都不一样），但事件只绑一次：监听挂在容器上，
// 重建 innerHTML 不会丢监听。切换数据集时只重建 chips，不重复绑事件——
// 否则每切一次就多一层监听，一次点击会触发多次重渲染。
let roomHost = null;
let timeMenuBound = false;
let drawerEscBound = false;
let quizKeyBound = false;

function clearQuizAnswer() {
  state.quizPick = null;
  state.quizKey = null;
  state.quizTileIdx = null;
}

function advanceQuizNext() {
  const removed = state.quizOnlyWrong && state.quizKey && !loadQuizStore().wrong[state.quizKey];
  if (!removed) state.quizIdx += 1;
  clearQuizAnswer();
  renderDecisions(applyFilters());
}

// 数据集只抓了南场（SAPK 模式 9/12/16），所以房间标签统一带「南」。
// 将来把东场（8/11/15）也抓进来时，这里要改成按每局的 mode 取标签，
// 并把 room 从「房间」升级成「房间 × 场数」两个维度。
const ROOM_SHORT = {
  Gold: "金",
  Jade: "玉",
  Throne: "王座",
  Silver: "银",
  "Gold East": "金东",
  "Jade East": "玉东",
  "Throne East": "王座东",
};
// 东场标签本身已带「东」，不再拼「南」
const roomChipLabel = (room) => {
  const short = ROOM_SHORT[room] || state.rooms[room] || room;
  return room.endsWith("East") ? short : `${short}南`;
};

function rebuildFilterChips() {
  const order = ["Throne", "Throne East", "Jade", "Jade East", "Gold", "Gold East", "Silver"];
  const three = state.variant === "3p";
  // 三麻没有逐局记录，房间只能从聚合的 rooms 键里取，按局数多的排前面；
  // 四麻从对局里数，按段位高低排
  const rooms = three
    ? Object.keys(state.dataset?.rooms || {}).sort(
        (a, b) =>
          (state.dataset.rooms[b]?.count || 0) - (state.dataset.rooms[a]?.count || 0)
      )
    : [...new Set(state.games.map((g) => g.room))].sort(
        (a, b) => order.indexOf(a) - order.indexOf(b)
      );

  roomHost = document.getElementById("roomFilter");
  if (!roomHost) return;
  const label = (r) =>
    three ? (state.dataset?.rooms?.[r]?.roomLabel || r) : roomChipLabel(r);
  // 三麻也留「全部」：逐局清单能算合计数，段位走势本身就是跨房间一条线；
  // 只有牌效率那几项是各房间的聚合值，合计时按局数加权并在脚注说明。
  const allChip = `<button class="chip${state.filters.room ? "" : " is-active"}" data-room="">全部</button>`;
  roomHost.innerHTML =
    allChip +
    rooms
      .map(
        (r) =>
          `<button class="chip${state.filters.room === r ? " is-active" : ""}" data-room="${r}">${label(r)}</button>`
      )
      .join("");

  roomHost.onclick = (e) => {
    const btn = e.target.closest(".chip");
    if (!btn) return;
    const room = btn.dataset.room;
    // 房间是单选：牌谱屋的房间筛选也只有一项生效，多选会让段位基准、安定段位
    // 这些「必须单一房间才有意义」的卡无从取值。再点一次当前房间等于取消。
    state.filters.room = !room || state.filters.room === room ? "" : room;
    syncFilterChips();
    writeHash(false);
    renderAll();
  };

  syncFilterChips();
}

/* ------------------------------ 时间筛选菜单 ------------------------------ */

// 选项与牌谱屋一致：全部 / 自定起止 / 近 4·13·26·52 周 / 本月·上月·今年·去年 / 最近 100–5000 场。
// 预设是单选；自定起止可以只填一端。菜单本身是自来状态，不依赖 state 重绘。
function initTimeMenu() {
  const trigger = document.getElementById("timeTrigger");
  const menu = document.getElementById("timeMenu");
  const dates = document.getElementById("timeDates");
  if (!trigger || !menu) return;

  const hasPopover = Object.hasOwn(HTMLElement.prototype, "popover");
  const hasAnchor = Boolean(window.CSS?.supports?.("position-anchor", "--time-trigger"));

  const positionFallback = () => {
    if (window.innerWidth <= 720) {
      menu.style.position = "";
      menu.style.top = "";
      menu.style.left = "";
      return;
    }
    if (!hasPopover || hasAnchor) return;
    const r = trigger.getBoundingClientRect();
    const mw = menu.offsetWidth || 440;
    const mh = menu.offsetHeight || 280;
    const left = Math.max(8, Math.min(r.left, window.innerWidth - mw - 8));
    const top = r.bottom + 6 + mh > window.innerHeight - 8 ? Math.max(8, r.top - mh - 6) : r.bottom + 6;
    menu.style.position = "fixed";
    menu.style.top = `${Math.round(top)}px`;
    menu.style.left = `${Math.round(left)}px`;
  };

  const close = () => {
    if (hasPopover) {
      if (menu.matches(":popover-open")) menu.hidePopover();
    } else {
      menu.classList.remove("is-open");
    }
    trigger.setAttribute("aria-expanded", "false");
  };
  const open = () => {
    if (hasPopover) {
      if (!menu.matches(":popover-open")) menu.showPopover();
    } else {
      menu.classList.add("is-open");
    }
    trigger.setAttribute("aria-expanded", "true");
  };

  if (hasPopover) {
    if (!timeMenuBound) {
      menu.addEventListener("toggle", (e) => {
        const isOpen = e.newState === "open";
        trigger.setAttribute("aria-expanded", isOpen ? "true" : "false");
        if (isOpen) positionFallback();
      });
    }
  } else {
    trigger.onclick = (e) => {
      e.stopPropagation();
      if (menu.classList.contains("is-open")) close();
      else open();
    };
  }

  menu.onclick = (e) => {
    const btn = e.target.closest(".fm-item");
    if (!btn) return;
    const f = state.filters.time;

    if (btn.dataset.custom) {
      f.preset = "custom";
      if (dates) dates.hidden = false;
      const input = document.getElementById(btn.dataset.custom === "from" ? "dateFrom" : "dateTo");
      input?.focus();
      syncTimeFilter();
      renderAll();
      return;
    }

    f.preset = btn.dataset.preset;
    if (f.preset === "all") {
      f.from = "";
      f.to = "";
    }
    syncTimeFilter();
    close();
    writeHash(false);
    renderAll();
  };

  on("dateFrom", "change", (e) => {
    state.filters.time.from = e.target.value;
    state.filters.time.preset = "custom";
    syncTimeFilter();
    writeHash(false);
    renderAll();
  });
  on("dateTo", "change", (e) => {
    state.filters.time.to = e.target.value;
    state.filters.time.preset = "custom";
    syncTimeFilter();
    writeHash(false);
    renderAll();
  });
  on("dateClear", "click", () => {
    state.filters.time = { preset: "all", from: "", to: "" };
    syncTimeFilter();
    writeHash(false);
    renderAll();
  });

  // document 级的关闭只绑一次，否则每切一次数据集就多一层
  if (!timeMenuBound) {
    timeMenuBound = true;
    if (!hasPopover) {
      document.addEventListener("click", (e) => {
        const host = document.getElementById("timeFilter");
        const m = document.getElementById("timeMenu");
        const t = document.getElementById("timeTrigger");
        if (!host || !m || !m.classList.contains("is-open") || host.contains(e.target)) return;
        m.classList.remove("is-open");
        t?.setAttribute("aria-expanded", "false");
      });
      document.addEventListener("keydown", (e) => {
        if (e.key !== "Escape") return;
        const m = document.getElementById("timeMenu");
        if (!m || !m.classList.contains("is-open")) return;
        m.classList.remove("is-open");
        document.getElementById("timeTrigger")?.setAttribute("aria-expanded", "false");
      });
    }
  }
}

export function syncTimeFilter() {
  const f = state.filters.time;
  const label = document.getElementById("timeLabel");
  const menu = document.getElementById("timeMenu");
  const dates = document.getElementById("timeDates");
  if (label) label.textContent = timeLabel(f);
  if (menu) {
    menu.querySelectorAll("[data-preset]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.preset === f.preset)
    );
    menu.querySelectorAll("[data-custom]").forEach((b) => {
      const on =
        f.preset === "custom" && (b.dataset.custom === "from" ? Boolean(f.from) : Boolean(f.to));
      b.classList.toggle("is-active", on);
    });
  }
  if (dates) dates.hidden = f.preset !== "custom";
  const from = document.getElementById("dateFrom");
  const to = document.getElementById("dateTo");
  if (from && from.value !== (f.from || "")) from.value = f.from || "";
  if (to && to.value !== (f.to || "")) to.value = f.to || "";
}

// 把 chips 的选中态与 state.filters 对齐，用于「重置」和切换数据集之后
export function syncFilterChips() {
  roomHost?.querySelectorAll(".chip").forEach((c) => {
    const on = c.dataset.room === "" ? !state.filters.room : state.filters.room === c.dataset.room;
    c.classList.toggle("is-active", on);
  });
  syncTimeFilter();
}

// HTML 与 JS 是分开缓存的：浏览器完全可能留着上一版 index.html、却取到新版脚本。
// 上一版若没有某个节点，`getElementById(...).onclick = ...` 会抛 TypeError，
// 整个 initFilters 中断 → 页面退化成「数据集加载失败」，看起来像数据坏了。
// 所有绑定都走这里：缺节点只跳过并留一条 console 提示，不让单点失败带走整页。
function on(id, type, handler) {
  const el = document.getElementById(id);
  if (!el) {
    console.warn(`[majoul] 页面缺少 #${id}，跳过 ${type} 绑定——大概率是 index.html 还是旧缓存`);
    return null;
  }
  el[`on${type}`] = handler;
  return el;
}

export function initFilters() {
  rebuildFilterChips();
  initTimeMenu();

  on("rankFilter", "change", (e) => {
    state.filters.rank = e.target.value;
    writeHash(false);
    renderAll();
  });

  on("onlyAnalyzed", "change", (e) => {
    state.filters.onlyAnalyzed = e.target.checked;
    writeHash(false);
    renderAll();
  });

  on("ratingFilter", "change", (e) => {
    state.filters.ratingMin = e.target.value;
    writeHash(false);
    renderAll();
  });

  on("resetBtn", "click", () => resetFilters());
  on("emptyFilterBanner", "click", (e) => {
    if (e.target.closest("[data-reset-filters]")) resetFilters();
  });
  on("mobileFilterToggle", "click", () => {
    const f = document.getElementById("filters");
    const btn = document.getElementById("mobileFilterToggle");
    if (!f || !btn) return;
    const open = f.classList.toggle("is-open");
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  });

  on("windowSelect", "change", (e) => {
    state.window = Number(e.target.value);
    renderAll();
  });

  on("searchInput", "input", (e) => {
    state.search = e.target.value;
    renderTable(applyFilters());
  });

  const sortTableByButton = (btn) => {
    const th = btn?.closest("th.sortable");
    if (!th) return;
    const key = th.dataset.sort;
    if (state.sort.key === key) state.sort.asc = !state.sort.asc;
    else state.sort = { key, asc: key === "startTime" ? true : false };
    renderTable(applyFilters());
    const status = document.getElementById("tableSortStatus");
    if (status) {
      const dir = state.sort.asc ? "升序" : "降序";
      status.textContent = `已按${btn.textContent.trim()}${dir}排列`;
    }
  };
  const gamesTable = document.getElementById("gamesTable");
  if (gamesTable && !gamesTable.dataset.sortBound) {
    gamesTable.dataset.sortBound = "1";
    if ("commandForElement" in HTMLButtonElement.prototype) {
      gamesTable.addEventListener("command", (e) => {
        if (e.command === "--sort") sortTableByButton(e.source);
      });
    } else {
      gamesTable.querySelectorAll('thead button[command="--sort"]').forEach((btn) => {
        btn.addEventListener("click", () => sortTableByButton(btn));
      });
    }
  }

  ["nav", "mobileNav"].forEach((id) =>
    on(id, "click", (e) => {
      const btn = e.target.closest(".nav-item");
      if (!btn) return;
      const nextView = btn.dataset.view;
      const isMobile = id === "mobileNav" || window.innerWidth <= 860 || window.matchMedia?.("(pointer: coarse)").matches;
      const run = () => {
        switchView(nextView, { push: true });
        renderAll();
        refreshCharts();
        if (isMobile && window.scrollY > 40) window.scrollTo({ top: 0, behavior: "instant" });
      };
      const allowMotion = !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      if (!isMobile && nextView !== state.view && allowMotion && typeof document.startViewTransition === "function") {
        document.startViewTransition(run);
      } else {
        run();
      }
    })
  );

  // 对局表 / 最近对局 / 诊断背离列表的「复盘」与展开：统一委托。
  ["gamesTable", "recentList", "divergeGoodList", "divergeBadList"].forEach((id) =>
    on(id, "click", (e) => {
      const exp = e.target.closest("[data-diverge-expand]");
      if (exp) {
        if (exp.dataset.divergeExpand === "good") state.divergeGoodExpanded = !state.divergeGoodExpanded;
        else state.divergeBadExpanded = !state.divergeBadExpanded;
        renderDivergence(applyFilters());
        return;
      }
      const btn = e.target.closest("[data-review]");
      if (!btn) return;
      state.reviewMode = "game";
      state.reviewKind = "all";
      state.reviewExpanded = false;
      state.decisionUuid = btn.dataset.review;
      switchView("review", { push: true });
      renderAll();
      refreshCharts();
      window.scrollTo({ top: 0, behavior: "smooth" });
    })
  );

  on("statTabs", "click", (e) => {
    const btn = e.target.closest(".sub-tab");
    if (!btn) return;
    state.statTab = btn.dataset.tab;
    renderStats(applyFilters());
  });

  on("baselineTarget", "change", (e) => {
    state.baselineTarget = e.target.value;
    renderBaseline(applyFilters());
  });

  on("threeBaselineTarget", "change", (e) => {
    state.threeBaselineTarget = e.target.value;
    renderThreeBaseline(state.dataset, state.filters.room);
  });

  on("threeTabs", "click", (e) => {
    const btn = e.target.closest(".sub-tab");
    if (!btn) return;
    state.threeTab = btn.dataset.tab;
    renderThree(state.dataset, state.filters.room);
  });

  on("decisionGame", "change", (e) => {
    state.decisionUuid = e.target.value;
    writeHash(false);
    renderDecisions(applyFilters());
  });

  on("reviewTabs", "click", (e) => {
    const btn = e.target.closest("[data-rmode]");
    if (!btn) return;
    state.reviewMode = btn.dataset.rmode;
    state.reviewExpanded = false;
    clearQuizAnswer();
    writeHash(false);
    renderDecisions(applyFilters());
  });

  on("reviewKindFilter", "click", (e) => {
    const btn = e.target.closest("[data-rkind]");
    if (!btn) return;
    state.reviewKind = btn.dataset.rkind;
    state.reviewExpanded = false;
    state.quizIdx = 0;
    clearQuizAnswer();
    writeHash(false);
    renderDecisions(applyFilters());
  });

  on("decisionList", "click", (e) => {
    const revBtn = e.target.closest("[data-review]");
    if (revBtn) {
      state.reviewMode = "game";
      state.reviewKind = "all";
      state.reviewExpanded = false;
      state.decisionUuid = revBtn.dataset.review;
      clearQuizAnswer();
      writeHash(true);
      renderDecisions(applyFilters());
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    const expandBtn = e.target.closest("[data-review-expand]");
    if (expandBtn) {
      state.reviewExpanded = !state.reviewExpanded;
      renderDecisions(applyFilters());
      return;
    }
    const pickBtn = e.target.closest("[data-quiz-pick]");
    if (pickBtn) {
      const pick = pickBtn.dataset.quizPick;
      const key = pickBtn.dataset.quizKey;
      const exp = pickBtn.dataset.quizExp;
      state.quizPick = pick;
      state.quizKey = key;
      state.quizTileIdx = pickBtn.dataset.quizTidx != null ? Number(pickBtn.dataset.quizTidx) : null;
      const store = loadQuizStore();
      store.total += 1;
      if (quizNormAction(pick) === exp) {
        store.right += 1;
        delete store.wrong[key];
      } else {
        store.wrong[key] = true;
      }
      saveQuizStore(store);
      renderDecisions(applyFilters());
      return;
    }
    if (e.target.closest("[data-quiz-next]")) {
      advanceQuizNext();
      return;
    }
    if (e.target.closest("[data-quiz-prev]")) {
      state.quizIdx -= 1;
      clearQuizAnswer();
      renderDecisions(applyFilters());
      return;
    }
    if (e.target.closest("[data-quiz-skip]")) {
      state.quizIdx += 1;
      clearQuizAnswer();
      renderDecisions(applyFilters());
      return;
    }
    if (e.target.closest("[data-quiz-shuffle]")) {
      state.quizShuffle = !state.quizShuffle;
      if (state.quizShuffle) state.quizSeed = (Date.now() & 0xffffff) || 1;
      state.quizIdx = 0;
      clearQuizAnswer();
      renderDecisions(applyFilters());
      return;
    }
    if (e.target.closest("[data-quiz-wrong-only]")) {
      state.quizOnlyWrong = !state.quizOnlyWrong;
      state.quizIdx = 0;
      clearQuizAnswer();
      renderDecisions(applyFilters());
      return;
    }
    if (e.target.closest("[data-quiz-reset]")) {
      saveQuizStore({ wrong: {}, right: 0, total: 0 });
      state.quizOnlyWrong = false;
      state.quizIdx = 0;
      clearQuizAnswer();
      renderDecisions(applyFilters());
    }
  });

  on("skillTabs", "click", (e) => {
    const btn = e.target.closest("[data-stab]");
    if (!btn) return;
    state.skillTab = btn.dataset.stab;
    const rows = applyFilters();
    renderSkillProfile(rows);
    if (state.skillTab === "trend") {
      renderSkillTrend(rows);
      refreshCharts();
    }
  });

  // 四维画像卡片 & 总览短板按钮：一键直达复盘页全局恶手榜对应分类
  ["skillStats", "styleStrip"].forEach((id) =>
    on(id, "click", (e) => {
      if (e.target.closest(".tip-mark")) return;
      const hit = e.target.closest("[data-skill-jump]");
      if (!hit) return;
      state.reviewMode = "global";
      state.reviewKind = hit.dataset.skillJump || "all";
      state.reviewExpanded = false;
      switchView("review", { push: true });
      renderAll();
      refreshCharts();
      window.scrollTo({ top: 0, behavior: "smooth" });
    })
  );

  const drawer = document.getElementById("drawer");
  const openDrawer = () => {
    if (!drawer || drawer.open) return;
    if (typeof drawer.showModal === "function") drawer.showModal();
    else drawer.setAttribute("open", "");
  };
  const closeDrawer = () => {
    if (!drawer || !drawer.open) return;
    if (typeof drawer.close === "function") drawer.close();
    else drawer.removeAttribute("open");
  };
  if (!("commandForElement" in HTMLButtonElement.prototype)) {
    ["methodBtn", "methodBtnMobile"].forEach((id) => on(id, "click", openDrawer));
    on("drawerClose", "click", closeDrawer);
  }
  if (drawer && !("closedBy" in HTMLDialogElement.prototype) && !drawer.dataset.lightDismissBound) {
    drawer.dataset.lightDismissBound = "1";
    drawer.addEventListener("click", (e) => {
      if (e.target !== drawer) return;
      const rect = drawer.getBoundingClientRect();
      const inside =
        rect.top <= e.clientY &&
        e.clientY <= rect.top + rect.height &&
        rect.left <= e.clientX &&
        e.clientX <= rect.left + rect.width;
      if (!inside) closeDrawer();
    });
  }

  applyThemeState();
  ["themeBtn", "themeBtnMobile"].forEach((id) => on(id, "click", toggleTheme));
  if (!drawerEscBound) {
    drawerEscBound = true;
    window.addEventListener("storage", (e) => {
      if (e.key !== THEME_KEY) return;
      applyThemeState();
      if (state.dataset) {
        renderAll();
        refreshCharts();
      }
    });
    window.matchMedia?.("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (getStoredTheme()) return;
      applyThemeState();
      if (state.dataset) {
        renderAll();
        refreshCharts();
      }
    });
  }
  if (!quizKeyBound) {
    quizKeyBound = true;
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      if (state.variant !== "4p" || state.view !== "review" || state.reviewMode !== "quiz") return;
      if (drawer?.open) return;
      const tag = document.activeElement?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        state.quizIdx -= 1;
        clearQuizAnswer();
        renderDecisions(applyFilters());
        return;
      }
      if (state.quizPick === null) return;
      if (e.key === " " || e.key === "Enter" || e.key === "ArrowRight") {
        e.preventDefault();
        advanceQuizNext();
      }
    });
  }
  if (!hashListenerBound) {
    hashListenerBound = true;
    window.addEventListener("hashchange", () => {
      if (!state.dataset) return;
      applyHash();
      renderAll();
      refreshCharts();
    });
  }
  if (!roomChartEventBound) {
    roomChartEventBound = true;
    window.addEventListener("majoul:filter-room", (e) => {
      const room = e.detail?.room;
      if (!room) return;
      state.filters.room = state.filters.room === room ? "" : room;
      syncFilterChips();
      writeHash(false);
      renderAll();
    });
  }

  let resizeTimer = 0;
  window.onresize = () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(refreshCharts, 120);
  };
}

/* ------------------------------ 数据集装载 ------------------------------ */

// 多份数据集的索引由 `python -m majoul datasets` 生成；没有索引时退回单文件。
const DATASET_KEY = "majoul.dataset";
const VARIANT_KEY = "majoul.variant";
const THEME_KEY = "majoul.theme";
// 上一次的「主数据集」是哪个文件。主号换了（web/data/default.json 改过）时，
// 浏览器里记住的那份要作废，否则改了配置仍一直打开旧主号。
const PRIMARY_KEY = "majoul.primary";

function getStoredTheme() {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return v === "dark" || v === "light" ? v : null;
  } catch {
    return null;
  }
}

function systemTheme() {
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyThemeState() {
  const stored = getStoredTheme();
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.content = stored ?? "light dark";
  const resolved = stored ?? systemTheme();
  document.documentElement.dataset.theme = resolved;
  const themeColor = document.getElementById("themeColorMeta");
  if (themeColor) themeColor.content = resolved === "dark" ? "#141716" : "#f6f6f4";
  syncThemeButtons(resolved === "dark");
}

function syncThemeButtons(dark = document.documentElement.dataset.theme === "dark") {
  const desk = document.getElementById("themeBtn");
  const mob = document.getElementById("themeBtnMobile");
  if (desk) desk.textContent = dark ? "浅色模式" : "深色模式";
  if (mob) mob.textContent = dark ? "浅色" : "深色";
}

function toggleTheme() {
  const stored = getStoredTheme();
  const sys = systemTheme();
  const rendered = stored ?? sys;
  const target = rendered === "dark" ? "light" : "dark";
  try {
    if (target === sys) localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, target);
  } catch {
    // 隐私模式忽略
  }
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.content = target === sys ? "light dark" : target;
  document.documentElement.dataset.theme = target;
  syncThemeButtons(target === "dark");
  renderAll();
  refreshCharts();
}

async function fetchIndex() {
  try {
    const res = await fetch("data/index.json", { cache: "no-store" });
    if (!res.ok) return [];
    const body = await res.json();
    return Array.isArray(body.datasets) ? body.datasets.filter((d) => d && d.file) : [];
  } catch {
    return [];
  }
}

// 把一份 dataset 灌进 state 并刷新页头。切换数据集与单文件内联都走这里，
// 免得两条路径各维护一份「哪几个字段要赋值」的代码。
export function applyDataset(data) {
  state.dataset = data;
  state.games = data.games || [];
  state.rooms = data.rooms || {};
  state.variant = data.variant || "4p";
  state.decisionUuid = "";
  state.reviewKind = "all";
  state.reviewExpanded = false;
  state.divergeGoodExpanded = false;
  state.divergeBadExpanded = false;
  state.quizIdx = 0;
  state.quizOnlyWrong = false;
  state.baselineTarget = "";
  state.threeBaselineTarget = "";
  clearQuizAnswer();

  const three = state.variant === "3p";
  const mainThree = three ? (data.rooms?.[threeDefaultRoom(data)] || {}) : null;

  let mainRoom = "";
  if (three) {
    mainRoom = mainThree.roomLabel || "";
  } else {
    const tally = new Map();
    state.games.forEach((g) => tally.set(g.room, (tally.get(g.room) || 0) + 1));
    const top = [...tally.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
    mainRoom = top ? roomName({ room: top }) : "";
  }

  // 侧栏只有 168px 放文字：房间用简称（玉 / 金 / 王座），长昵称仍然会省略号
  document.getElementById("brandSub").textContent = three
    ? `${data.player?.name || "未知"} · ${mainRoom}`
    : `${data.player?.name || "未知"} · 主战${mainRoom.replace("之间", "")}`;
  document.getElementById("sideAnalyzed").textContent = three
    ? "-"
    : `${data.stats?.analyzed ?? 0} / ${data.stats?.total ?? 0}`;
  document.getElementById("sideLast").textContent = data.stats?.lastGame ? fmt.day(data.stats.lastGame) : "-";
  // 用段位视图的同一份中文标签，避免侧栏显示 St1、段位页显示圣1
  const latestDan = three
    ? mainThree.level?.label
    : (data.rankPoints?.latestDanLabel || state.games.find((g) => g.dan)?.dan);
  document.getElementById("sideDan").textContent = latestDan || "-";
  document.getElementById("sideModel").textContent = three ? "-" : (data.model || "-");
  const mobBrand = document.getElementById("mobileBrand");
  if (mobBrand) {
    const lastDay = data.stats?.lastGame ? fmt.day(data.stats.lastGame) : "";
    mobBrand.textContent = [data.player?.name || "对局分析台", latestDan, lastDay ? `截至 ${lastDay}` : ""]
      .filter(Boolean)
      .join(" · ");
  }

  applyNavForVariant();
}

export function resetFilters({ rerender = true } = {}) {
  state.filters = {
    // 两个版本都默认「全部」：三麻合计数由逐局清单算，分房间再看才有意义的是安定段位
    room: "",
    time: { preset: "all", from: "", to: "" },
    rank: "",
    onlyAnalyzed: false,
    ratingMin: "",
  };
  state.search = "";
  state.baselineTarget = "";
  state.threeBaselineTarget = "";
  clearQuizAnswer();
  document.getElementById("rankFilter").value = "";
  document.getElementById("ratingFilter").value = "";
  document.getElementById("onlyAnalyzed").checked = false;
  document.getElementById("searchInput").value = "";
  syncFilterChips();
  writeHash(false);
  if (rerender) renderAll();
}

// 四麻 / 三麻切换：只有索引里存在三麻数据集时才出现（同步桌面侧栏与手机工具栏）
function renderVariantSwitch(list) {
  const hosts = [
    document.getElementById("variantSwitch"),
    document.getElementById("variantSwitchMobile"),
  ].filter(Boolean);
  if (!hosts.length) return;
  const has3p = list.some((d) => (d.variant || "4p") === "3p");
  hosts.forEach((host) => {
    host.hidden = !has3p;
    if (!has3p) return;
    host.querySelectorAll(".vs-item").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.variant === state.variant);
      btn.onclick = () => {
        if (btn.dataset.variant === state.variant) return;
        const pool = list.filter((d) => (d.variant || "4p") === btn.dataset.variant);
        const target = pool.find((d) => d.primary) || pool[0];
        if (!target) return;
        loadDataset(target.file, list).catch((err) => {
          document.getElementById("kpiGrid").innerHTML = `<div class="card">切换失败：${err.message}</div>`;
        });
      };
    });
  });
}

// 只有一份数据集时整个切换器隐藏——单数据集是常态，不该因为「支持多份」
// 就在页面上多一个只能选一项的下拉框。
function renderDatasetPicker(list) {
  const host = document.getElementById("datasetPicker");
  // 桌面在侧栏、手机在工具栏：侧栏在窄屏是 display:none，只留一个入口等于手机上换不了人
  const selects = [document.getElementById("datasetSelect"), document.getElementById("datasetSelectMobile")].filter(Boolean);
  if (!host || !selects.length) return;
  // 下拉只列当前这一类的数据集：四麻和三麻的局数、段位不能放在同一个列表里比
  const mine = list.filter((d) => (d.variant || "4p") === state.variant);
  if (mine.length < 2) {
    host.hidden = true;
    selects.forEach((s) => {
      s.hidden = true;
    });
    return;
  }
  host.hidden = false;
  // 主数据集排第一项：索引按最近对局排序，朋友刚打完就会排到你前面，
  // 下拉里第一眼看到的是别人而不是自己
  const ordered = mine.toSorted((a, b) => (b.primary ? 1 : 0) - (a.primary ? 1 : 0));
  const options = ordered
    .map((d) => `<option value="${d.file}">${d.name || d.file} · ${d.games} 局</option>`)
    .join("");
  selects.forEach((select) => {
    select.innerHTML = options;
    select.value = state.datasetFile;
    select.hidden = false;
    select.onchange = () => {
      loadDataset(select.value, list).catch((err) => {
        document.getElementById("kpiGrid").innerHTML = `<div class="card">切换数据集失败：${err.message}</div>`;
      });
    };
  });
}

export async function loadDataset(file, list = []) {
  initTips();  // 事件委托只绑一次，之后 innerHTML 重建的视图自动生效
  const res = await fetch(file, { cache: "no-store" });
  if (!res.ok) throw new Error(`${file} 加载失败（HTTP ${res.status}）`);
  state.datasetFile = file;
  applyDataset(await res.json());
  try {
    localStorage.setItem(DATASET_KEY, file);
    localStorage.setItem(VARIANT_KEY, state.variant);
  } catch {
    // 隐私模式下 localStorage 会抛错，记不住选择不影响使用
  }
  renderVariantSwitch(list);
  renderDatasetPicker(list);
  resetFilters({ rerender: false });
  initFilters();
  if (location.hash) applyHash();
  renderAll();
  refreshCharts();
}

/* ------------------------------ 启动 ------------------------------ */

// 页面版本校验。index.html 与 js/*.js 各自缓存，发布后可能出现「旧骨架 + 新脚本」：
// 新脚本要绑的节点旧骨架里没有，表现就是整页一句「数据集加载失败」。
// 缺关键节点时带 ?v= 时间戳重载一次（绕过 HTML 缓存），并用 sessionStorage 防循环。
const SKEW_KEY = "majoul.skewReload";
const REQUIRED_NODES = ["statTabs", "statPanels", "threeTabs", "threeRankPoints", "gamesTable", "mobileNav", "skillTabs", "skillTrendWrap", "threeBaselineCard", "styleStrip", "variantSwitchMobile", "methodBtnMobile", "baselineTarget", "threeBaselineTarget", "themeBtn", "themeBtnMobile"];

function pageIsStale() {
  return REQUIRED_NODES.some((id) => !document.getElementById(id));
}

function reloadForStalePage() {
  let tried = false;
  try {
    tried = sessionStorage.getItem(SKEW_KEY) === "1";
  } catch {
    // 隐私模式不让写 sessionStorage；宁可这次不重载，也不要循环刷新
    return false;
  }
  if (tried) return false;
  try {
    sessionStorage.setItem(SKEW_KEY, "1");
  } catch {
    return false;
  }
  const url = new URL(location.href);
  url.searchParams.set("v", String(Date.now()));
  console.warn("[majoul] 页面骨架比脚本旧，带版本参数重载一次");
  location.replace(url.toString());
  return true;
}

export async function boot() {
  // 重载后页面仍是旧的，说明缓存绕不过去：继续渲染能渲染的部分，并在页头留一句提示
  if (pageIsStale()) {
    if (reloadForStalePage()) return;
    try {
      sessionStorage.removeItem(SKEW_KEY);
    } catch {
      // 忽略
    }
  }

  try {
    initTips();
    // report.html 把数据集内联进页面，此时没有可切换的第二份
    if (window.__DATASET__) {
      applyDataset(window.__DATASET__);
      initFilters();
      if (location.hash) applyHash();
      renderAll();
      return;
    }

    const list = await fetchIndex();
    let file = DATA_URL;
    if (list.length) {
      let saved = null;
      let savedVariant = "4p";
      try {
        saved = localStorage.getItem(DATASET_KEY);
        savedVariant = localStorage.getItem(VARIANT_KEY) || "4p";
      } catch {
        // 忽略：没有记忆就回到第一份
      }
      // 只在记忆的那一类里找；该类不存在时退回全部
      const pool = list.filter((d) => (d.variant || "4p") === savedVariant);
      const candidates = pool.length ? pool : list;
      const primary = candidates.find((d) => d.primary);
      // 主号换过就把上次记住的那份作废：主数据集从 A 改成 B 之后，
      // localStorage 里还留着 A，改配置的人反而看不到自己刚设的默认
      let lastPrimary = null;
      try {
        lastPrimary = localStorage.getItem(PRIMARY_KEY);
        if (primary && lastPrimary && lastPrimary !== primary.file) saved = null;
        if (primary) localStorage.setItem(PRIMARY_KEY, primary.file);
      } catch {
        // 忽略：隐私模式下 localStorage 可能不可写，退回按 primary 选
      }
      // 没有记忆时回主数据集（default.json 指定的那份），而不是索引里排第一的那份：
      // 索引按「最近还在打」排序，朋友昨天打了两局就会把你的页面顶掉
      file =
        candidates.find((d) => d.file === saved)?.file ||
        primary?.file ||
        candidates[0].file;
    }
    await loadDataset(file, list);
    if (pageIsStale()) {
      document
        .getElementById("sampleBadge")
        ?.insertAdjacentHTML("beforeend", " · <b>页面为旧版本，按 Ctrl+F5 刷新</b>");
    }
  } catch (err) {
    document.getElementById("kpiGrid").innerHTML = `<div class="card">数据集加载失败：${err.message}。刚更新过页面的话先按 <b>Ctrl+F5</b> 强制刷新；仍然失败再确认 <code>web/data/dataset.json</code> 存在，并通过本地服务器打开页面。</div>`;
  }
}

boot();
