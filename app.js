/* ===========================================================
   指数基金 · 份额追踪看板 — app.js
   =========================================================== */

(() => {
  "use strict";

  // ---------------- 常量 ----------------

  const LS_KEY = "etf-dashboard-watchlist-v1";
  const DEFAULT_WATCHLIST = ["510300", "510500", "159915", "512480", "512690"];
  const STALE_TRADING_DAYS = 3;
  const DELETE_CONFIRM_TIMEOUT = 2600;

  const COLORS = {
    up: "#22D3EE",
    down: "#F87171",
    amber: "#FBBF24",
    broad: "#60A5FA",
    industry: "#FB923C",
    purple: "#A78BFA",
    textSub: "#8B92A0",
    text: "#E6E9EF",
    border: "rgba(255,255,255,.08)",
  };

  // ---------------- 全局状态 ----------------

  const state = {
    fundsMeta: [],          // data/funds-meta.json
    fundsMetaByCode: {},     // code -> meta
    latestByCode: {},        // code -> latest entry
    watchlist: [],           // array of codes
    filter: "all",           // all | broad | industry
    selectedCode: null,
    dragCode: null,          // 正在拖拽排序的基金代码
    historyCache: {},        // code -> history array (cached once fetched)
    range: "60",             // 30 | 60 | 120 | all
    chartMain: null,
    chartSub: null,
    dataAsOfDate: null,
  };

  // ---------------- 工具函数 ----------------

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.from((root || document).querySelectorAll(sel)); }

  function fmtPrice(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return Number(v).toFixed(3);
  }

  function fmtPct(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    const sign = v > 0 ? "+" : "";
    return `${sign}${Number(v).toFixed(2)}%`;
  }

  function fmtShare(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return `${Number(v).toFixed(2)} 亿份`;
  }

  function fmtShareDelta(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    const sign = v > 0 ? "+" : "";
    return `${sign}${Number(v).toFixed(2)} 亿份`;
  }

  // 规模 = 价格(元/份) × 份额(亿份) → 亿元
  function fmtScale(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    return `${Number(v).toFixed(2)} 亿元`;
  }

  function fmtScaleDelta(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "--";
    const sign = v > 0 ? "+" : "";
    return `${sign}${Number(v).toFixed(2)} 亿元`;
  }

  function pctClass(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "neutral-color";
    return v > 0 ? "up-color" : v < 0 ? "down-color" : "neutral-color";
  }

  function catLabel(cat) { return cat === "broad" ? "宽基" : "行业"; }

  function loadWatchlist() {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length >= 0) return parsed;
      return null;
    } catch (e) {
      console.warn("读取 localStorage 自选列表失败", e);
      return null;
    }
  }

  function saveWatchlist(list) {
    try {
      localStorage.setItem(LS_KEY, JSON.stringify(list));
    } catch (e) {
      console.warn("写入 localStorage 自选列表失败", e);
    }
  }

  // 计算距今交易日差（粗略：按自然日 * 5/7 近似，用于陈旧判断）
  function tradingDaysSince(dateStr) {
    if (!dateStr) return Infinity;
    const d = new Date(dateStr + "T00:00:00");
    const now = new Date();
    const diffMs = now - d;
    const diffDays = diffMs / (1000 * 60 * 60 * 24);
    return diffDays * (5 / 7);
  }

  // ---------------- 数据加载 ----------------

  async function fetchJSON(path) {
    const res = await fetch(path, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status} for ${path}`);
    return res.json();
  }

  async function init() {
    setSyncBadge("loading");
    try {
      const [meta, latest] = await Promise.all([
        fetchJSON("./data/funds-meta.json"),
        fetchJSON("./data/latest.json"),
      ]);

      state.fundsMeta = Array.isArray(meta) ? meta : [];
      state.fundsMetaByCode = {};
      state.fundsMeta.forEach((m) => { state.fundsMetaByCode[m.code] = m; });

      state.latestByCode = {};
      const latestArr = Array.isArray(latest) ? latest : Object.values(latest || {});
      latestArr.forEach((l) => { state.latestByCode[l.code] = l; });

      // 数据截至日期：取 latest 中最大的 date
      let maxDate = null;
      latestArr.forEach((l) => {
        if (l.date && (!maxDate || l.date > maxDate)) maxDate = l.date;
      });
      state.dataAsOfDate = maxDate;

      const stored = loadWatchlist();
      state.watchlist = stored !== null ? stored : DEFAULT_WATCHLIST.slice();
      // 过滤掉基金池中不存在的代码，避免脏数据
      state.watchlist = state.watchlist.filter((c) => state.fundsMetaByCode[c]);

      updateHeaderStatus();
      renderOverviewCards();
      renderFundList();

      if (state.watchlist.length > 0 && !state.selectedCode) {
        selectFund(state.watchlist[0]);
      } else if (state.watchlist.length === 0) {
        renderDetailEmpty();
      }
    } catch (e) {
      console.error("初始数据加载失败", e);
      setSyncBadge("error");
    }
  }

  function updateHeaderStatus() {
    const asOfEl = $("#asOfDate");
    if (state.dataAsOfDate) {
      asOfEl.textContent = `数据截至 ${state.dataAsOfDate}`;
    } else {
      asOfEl.textContent = "数据截至 --";
    }

    if (!state.dataAsOfDate) {
      setSyncBadge("error");
      return;
    }
    const daysOld = tradingDaysSince(state.dataAsOfDate);
    if (daysOld > STALE_TRADING_DAYS) {
      setSyncBadge("stale");
    } else {
      setSyncBadge("ok");
    }
  }

  function setSyncBadge(stateName) {
    const badge = $("#syncBadge");
    badge.dataset.state = stateName;
    const label = badge.querySelector(".label");
    const map = {
      loading: "加载中",
      ok: "数据已更新",
      stale: "数据可能未更新",
      error: "加载失败",
    };
    label.textContent = map[stateName] || "未知";
    badge.title = stateName === "stale" ? "数据可能未更新" : "";
  }

  // ---------------- 概览卡片 ----------------

  function renderOverviewCards() {
    const watchedMeta = state.watchlist.map((c) => state.fundsMetaByCode[c]).filter(Boolean);
    const broadCount = watchedMeta.filter((m) => m.cat === "broad").length;
    const industryCount = watchedMeta.filter((m) => m.cat === "industry").length;

    $("#cardTotalMain").textContent = watchedMeta.length;
    $("#cardTotalSub").textContent = `宽基 ${broadCount} / 行业 ${industryCount}`;

    let broadUp = 0, broadDown = 0, industryUp = 0, industryDown = 0;
    let shareNetBroad = 0, shareNetIndustry = 0;
    let anomalyBroad = 0, anomalyIndustry = 0;

    watchedMeta.forEach((m) => {
      const latest = state.latestByCode[m.code];
      if (!latest) return;
      const isBroad = m.cat === "broad";
      if (latest.chg_pct !== null && latest.chg_pct !== undefined) {
        if (latest.chg_pct > 0) { isBroad ? broadUp++ : industryUp++; }
        else if (latest.chg_pct < 0) { isBroad ? broadDown++ : industryDown++; }
      }
      if (latest.share_delta !== null && latest.share_delta !== undefined) {
        if (isBroad) shareNetBroad += latest.share_delta; else shareNetIndustry += latest.share_delta;
      }
      if (latest.share_chg_pct !== null && latest.share_chg_pct !== undefined) {
        if (Math.abs(latest.share_chg_pct) >= 1.5) { isBroad ? anomalyBroad++ : anomalyIndustry++; }
      }
    });

    const totalUp = broadUp + industryUp;
    const totalDown = broadDown + industryDown;
    $("#cardChgMain").innerHTML = `<span class="up-color">↑${totalUp}</span> <span class="down-color">↓${totalDown}</span>`;
    const subRows = $("#cardChgSub");
    subRows.innerHTML = `
      <div class="sub-row"><span class="tag broad">宽基</span><span class="up">↑${broadUp}</span><span class="down">↓${broadDown}</span></div>
      <div class="sub-row"><span class="tag industry">行业</span><span class="up">↑${industryUp}</span><span class="down">↓${industryDown}</span></div>
    `;

    const totalShareNet = shareNetBroad + shareNetIndustry;
    const shareNetMain = $("#cardShareNetMain");
    shareNetMain.textContent = fmtShareDelta(totalShareNet);
    shareNetMain.className = "card-main " + pctClass(totalShareNet);
    $("#cardShareNetSub").textContent = `宽基 ${fmtShareDelta(shareNetBroad)} / 行业 ${fmtShareDelta(shareNetIndustry)}`;

    const totalAnomaly = anomalyBroad + anomalyIndustry;
    $("#cardAnomalyMain").textContent = totalAnomaly;
    $("#cardAnomalyMain").style.color = totalAnomaly > 0 ? COLORS.amber : "";
    $("#cardAnomalySub").textContent = `宽基 ${anomalyBroad} / 行业 ${anomalyIndustry}`;
  }

  // ---------------- 基金列表 ----------------

  function getFilteredWatchlistMeta() {
    let list = state.watchlist.map((c) => state.fundsMetaByCode[c]).filter(Boolean);
    if (state.filter !== "all") {
      list = list.filter((m) => m.cat === state.filter);
    }
    return list;
  }

  function renderFundList() {
    const allMeta = state.watchlist.map((c) => state.fundsMetaByCode[c]).filter(Boolean);
    $("#countAll").textContent = allMeta.length;
    $("#countBroad").textContent = allMeta.filter((m) => m.cat === "broad").length;
    $("#countIndustry").textContent = allMeta.filter((m) => m.cat === "industry").length;

    const listEl = $("#fundList");
    listEl.innerHTML = "";

    const filtered = getFilteredWatchlistMeta();

    if (filtered.length === 0) {
      listEl.innerHTML = `<div class="fund-list-empty">自选列表为空，点击"＋添加基金"开始添加</div>`;
      return;
    }

    const groups = [
      { key: "broad", label: "宽基指数" },
      { key: "industry", label: "行业指数" },
    ];

    groups.forEach((g) => {
      const items = filtered.filter((m) => m.cat === g.key);
      if (items.length === 0) return;

      const header = document.createElement("div");
      header.className = `fund-group-header ${g.key}`;
      header.innerHTML = `<span class="bar"></span><span>${g.label}（${items.length}）</span>`;
      listEl.appendChild(header);

      items.forEach((m) => listEl.appendChild(renderFundRow(m)));
    });
  }

  function renderFundRow(meta) {
    const row = document.createElement("div");
    row.className = "fund-row";
    row.dataset.code = meta.code;
    row.tabIndex = 0;
    row.draggable = true;
    row.title = "拖拽可调整顺序（Alt+↑/↓ 也可移动）";
    if (meta.code === state.selectedCode) row.classList.add("selected");

    const latest = state.latestByCode[meta.code];
    const price = latest ? fmtPrice(latest.price) : "--";
    const chg = latest ? fmtPct(latest.chg_pct) : "--";
    const shareChg = latest ? fmtPct(latest.share_chg_pct) : "--";
    const chgCls = latest ? pctClass(latest.chg_pct) : "neutral-color";
    const shareChgCls = latest ? pctClass(latest.share_chg_pct) : "neutral-color";

    row.innerHTML = `
      <div class="cat-bar ${meta.cat}"></div>
      <div class="fund-info">
        <div class="fund-name" title="${meta.name}">${meta.name}</div>
        <div class="fund-code">${meta.code}</div>
      </div>
      <div class="fund-price mono">${price}</div>
      <div class="fund-chg mono ${chgCls}">${chg}</div>
      <canvas class="sparkline" width="60" height="28"></canvas>
      <button class="delete-btn" aria-label="删除">×</button>
    `;

    row.addEventListener("click", (e) => {
      if (e.target.closest(".delete-btn")) return;
      selectFund(meta.code);
    });
    row.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectFund(meta.code); return; }
      // Alt + ↑/↓：在当前分类内移动，作为拖拽的键盘替代方案
      if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
        e.preventDefault();
        moveFundByOffset(meta.code, e.key === "ArrowUp" ? -1 : 1);
      }
    });

    row.addEventListener("dragstart", (e) => {
      // 从删除按钮上起拖时忽略，避免误触
      if (e.target.closest(".delete-btn")) { e.preventDefault(); return; }
      state.dragCode = meta.code;
      row.classList.add("dragging");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        // Firefox 需要 setData 才能开始拖拽
        try { e.dataTransfer.setData("text/plain", meta.code); } catch (_) { /* ignore */ }
      }
    });
    row.addEventListener("dragend", () => {
      state.dragCode = null;
      row.classList.remove("dragging");
      clearDropMarkers();
    });

    const delBtn = row.querySelector(".delete-btn");
    let confirmTimer = null;
    delBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (delBtn.classList.contains("confirm")) {
        clearTimeout(confirmTimer);
        removeFromWatchlist(meta.code);
      } else {
        delBtn.classList.add("confirm");
        delBtn.textContent = "确认删除";
        confirmTimer = setTimeout(() => {
          delBtn.classList.remove("confirm");
          delBtn.textContent = "×";
        }, DELETE_CONFIRM_TIMEOUT);
      }
    });

    // sparkline: lazy draw after inserted (needs history data — draw from cache if present else fetch small slice)
    drawSparklineForRow(row, meta.code);

    return row;
  }

  // ---------------- 拖拽排序 ----------------

  function clearDropMarkers() {
    $all("#fundList .fund-row").forEach((el) => el.classList.remove("drop-before", "drop-after"));
  }

  function markDropTarget(row, before) {
    clearDropMarkers();
    row.classList.add(before ? "drop-before" : "drop-after");
  }

  function focusFundRow(code) {
    const row = $(`#fundList .fund-row[data-code="${code}"]`);
    if (row) row.focus({ preventScroll: true });
  }

  /**
   * 把 fromCode 移动到 toCode 之前/之后（同分类内）。
   * 只调整 state.watchlist 中该分类元素的相对位置，其他分类元素保持原有槽位。
   */
  function moveFund(fromCode, toCode, before) {
    clearDropMarkers();
    if (!fromCode || !toCode || fromCode === toCode) return false;
    const fromMeta = state.fundsMetaByCode[fromCode];
    const toMeta = state.fundsMetaByCode[toCode];
    // 宽基/行业分组是固定的，只允许同分类内排序
    if (!fromMeta || !toMeta || fromMeta.cat !== toMeta.cat) return false;

    const list = state.watchlist.slice();
    const fromIdx = list.indexOf(fromCode);
    if (fromIdx < 0) return false;
    list.splice(fromIdx, 1);
    const toIdx = list.indexOf(toCode);
    if (toIdx < 0) return false;
    list.splice(toIdx + (before ? 0 : 1), 0, fromCode);

    state.watchlist = list;
    saveWatchlist(list);
    renderFundList();
    focusFundRow(fromCode);
    return true;
  }

  // 键盘操作：Alt + ↑/↓ 在当前分类内上移/下移一位
  function moveFundByOffset(code, offset) {
    const visible = getFilteredWatchlistMeta().map((m) => m.code);
    const meta = state.fundsMetaByCode[code];
    if (!meta) return;
    const sameCat = visible.filter((c) => state.fundsMetaByCode[c].cat === meta.cat);
    const idx = sameCat.indexOf(code);
    if (idx < 0) return;
    const target = sameCat[idx + offset];
    if (!target) return;
    moveFund(code, target, offset < 0);
  }

  function setupDragSort() {
    const listEl = $("#fundList");
    if (!listEl) return;

    listEl.addEventListener("dragover", (e) => {
      if (!state.dragCode) return;
      const row = e.target.closest(".fund-row");
      if (!row) return;
      const fromMeta = state.fundsMetaByCode[state.dragCode];
      const toMeta = state.fundsMetaByCode[row.dataset.code];
      if (!fromMeta || !toMeta || fromMeta.cat !== toMeta.cat) return;
      e.preventDefault(); // 只有 preventDefault 才会触发 drop
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      const rect = row.getBoundingClientRect();
      markDropTarget(row, e.clientY < rect.top + rect.height / 2);
    });

    listEl.addEventListener("dragleave", (e) => {
      if (!listEl.contains(e.relatedTarget)) clearDropMarkers();
    });

    listEl.addEventListener("drop", (e) => {
      const row = e.target.closest(".fund-row");
      if (!row || !state.dragCode) return;
      e.preventDefault();
      const rect = row.getBoundingClientRect();
      const before = e.clientY < rect.top + rect.height / 2;
      const fromCode = state.dragCode;
      state.dragCode = null;
      moveFund(fromCode, row.dataset.code, before);
    });
  }

  async function drawSparklineForRow(row, code) {
    const canvas = row.querySelector(".sparkline");
    if (!canvas) return;
    let history = state.historyCache[code];
    if (!history) {
      try {
        history = await fetchJSON(`./data/history/${code}.json`);
        state.historyCache[code] = history;
      } catch (e) {
        return; // leave sparkline blank on failure
      }
    }
    const recent = history.slice(-20).map((r) => r.price).filter((v) => v !== null && v !== undefined);
    if (recent.length < 2) return;

    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const min = Math.min(...recent);
    const max = Math.max(...recent);
    const range = max - min || 1;
    const up = recent[recent.length - 1] >= recent[0];

    ctx.beginPath();
    ctx.strokeStyle = up ? COLORS.up : COLORS.down;
    ctx.lineWidth = 1.5;
    recent.forEach((v, i) => {
      const x = (i / (recent.length - 1)) * (w - 2) + 1;
      const y = h - 1 - ((v - min) / range) * (h - 2);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  }

  function removeFromWatchlist(code) {
    state.watchlist = state.watchlist.filter((c) => c !== code);
    saveWatchlist(state.watchlist);

    if (state.selectedCode === code) {
      const sameCategory = state.watchlist.find((c) => {
        const m = state.fundsMetaByCode[c];
        const removedCat = state.fundsMetaByCode[code] ? state.fundsMetaByCode[code].cat : null;
        return m && m.cat === removedCat;
      });
      if (sameCategory) {
        selectFund(sameCategory);
      } else if (state.watchlist.length > 0) {
        selectFund(state.watchlist[0]);
      } else {
        state.selectedCode = null;
        renderDetailEmpty();
      }
    }

    renderOverviewCards();
    renderFundList();
  }

  function addToWatchlist(codes) {
    const toAdd = codes.filter((c) => !state.watchlist.includes(c));
    if (toAdd.length === 0) return;

    state.watchlist = state.watchlist.concat(toAdd);
    saveWatchlist(state.watchlist);

    // 当前筛选会隐藏新加的基金时切回「全部」，避免"加了却看不见"
    const firstMeta = state.fundsMetaByCode[toAdd[0]];
    if (state.filter !== "all" && firstMeta && firstMeta.cat !== state.filter) {
      applyFilter("all");
    }

    renderOverviewCards();
    renderFundList();
    selectFund(toAdd[0]);
    ensureFundRowVisible(toAdd[0]);
  }

  function ensureFundRowVisible(code) {
    const row = $(`#fundList .fund-row[data-code="${code}"]`);
    if (row && typeof row.scrollIntoView === "function") {
      row.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }

  // ---------------- 筛选栏 ----------------

  function setupFilterBar() {
    $all(".filter-btn", $("#filterBar")).forEach((btn) => {
      btn.addEventListener("click", () => applyFilter(btn.dataset.filter));
    });
  }

  // 切换筛选并同步按钮状态（供筛选栏和"添加后自动切换"复用）
  function applyFilter(filter) {
    state.filter = filter;
    $all(".filter-btn", $("#filterBar")).forEach((b) => {
      const active = b.dataset.filter === filter;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    renderFundList();
  }

  // ---------------- 详情面板 ----------------

  function renderDetailEmpty() {
    $("#detailEmpty").style.display = "flex";
    $("#detailContent").style.display = "none";
  }

  async function selectFund(code) {
    state.selectedCode = code;
    renderFundList();

    const meta = state.fundsMetaByCode[code];
    if (!meta) { renderDetailEmpty(); return; }

    $("#detailEmpty").style.display = "none";
    $("#detailContent").style.display = "block";
    $("#detailError").style.display = "none";

    const latest = state.latestByCode[code];
    $("#detailName").textContent = meta.name;
    $("#detailCode").textContent = meta.code;
    const catTag = $("#detailCatTag");
    catTag.textContent = catLabel(meta.cat);
    catTag.className = `cat-tag ${meta.cat}`;
    $("#detailIndex").textContent = `跟踪指数：${meta.index}`;
    $("#detailPrice").textContent = latest ? fmtPrice(latest.price) : "--";
    const chgEl = $("#detailChg");
    chgEl.textContent = latest ? fmtPct(latest.chg_pct) : "--";
    chgEl.className = "chg " + (latest ? pctClass(latest.chg_pct) : "neutral-color");

    setChartSkeleton(true);

    try {
      let history = state.historyCache[code];
      if (!history) {
        history = await fetchJSON(`./data/history/${code}.json`);
        state.historyCache[code] = history;
      }
      renderDetailCharts(meta, history);
      setChartSkeleton(false);
    } catch (e) {
      console.error(`加载 ${code} 历史数据失败`, e);
      setChartSkeleton(false);
      $("#detailError").style.display = "block";
      $("#detailRetryBtn").onclick = () => {
        delete state.historyCache[code];
        selectFund(code);
      };
    }
  }

  function setChartSkeleton(active) {
    $("#chartSkeleton").classList.toggle("active", active);
  }

  function setupRangeSelector() {
    $all(".range-btn", $("#rangeSelector")).forEach((btn) => {
      if (btn.dataset.range === state.range) btn.classList.add("active");
      btn.addEventListener("click", () => {
        state.range = btn.dataset.range;
        $all(".range-btn", $("#rangeSelector")).forEach((b) => b.classList.toggle("active", b === btn));
        if (state.selectedCode) {
          const history = state.historyCache[state.selectedCode];
          const meta = state.fundsMetaByCode[state.selectedCode];
          if (history && meta) renderDetailCharts(meta, history);
        }
      });
    });
  }

  function sliceByRange(history) {
    if (state.range === "all") return history;
    const n = parseInt(state.range, 10);
    return history.slice(-n);
  }

  function renderDetailCharts(meta, history) {
    const data = sliceByRange(history);

    const dates = data.map((r) => r.date);
    const prices = data.map((r) => r.price);
    const shares = data.map((r) => (r.share === null || r.share === undefined ? null : r.share));

    // 份额净变动（当日 - 前一日），与 data 对齐（第一个点为 null，因为没有前一日）
    const shareDeltas = data.map((r, i) => {
      if (i === 0) return null;
      const prevShare = data[i - 1].share;
      if (r.share === null || r.share === undefined || prevShare === null || prevShare === undefined) return null;
      return +(r.share - prevShare).toFixed(4);
    });
    const shareDeltaPcts = data.map((r, i) => {
      if (i === 0) return null;
      const prevShare = data[i - 1].share;
      if (r.share === null || r.share === undefined || prevShare === null || prevShare === undefined || prevShare === 0) return null;
      return +(((r.share - prevShare) / prevShare) * 100).toFixed(2);
    });

    // 规模（亿元）：价格 × 份额，及规模较前一日的变动
    const scales = data.map((r) => {
      if (r.price === null || r.price === undefined || r.share === null || r.share === undefined) return null;
      return +(r.price * r.share).toFixed(4);
    });
    const scaleDeltas = scales.map((v, i) => {
      if (i === 0 || v === null || scales[i - 1] === null) return null;
      return +(v - scales[i - 1]).toFixed(4);
    });

    renderMainChart(dates, prices, shares, scales, shareDeltas, shareDeltaPcts);
    renderSubChart(dates, shareDeltas, scales, scaleDeltas);
    renderMetrics(meta, data, shareDeltas);
  }

  function renderMainChart(dates, prices, shares, scales, shareDeltas, shareDeltaPcts) {
    if (!state.chartMain) {
      state.chartMain = echarts.init($("#chartMain"), null, { renderer: "canvas" });
    }
    const chart = state.chartMain;

    const option = {
      backgroundColor: "transparent",
      grid: { left: 54, right: 54, top: 30, bottom: 30 },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#151820",
        borderColor: COLORS.border,
        textStyle: { color: COLORS.text, fontFamily: "JetBrains Mono, monospace", fontSize: 12 },
        formatter: (params) => {
          if (!params || params.length === 0) return "";
          const idx = params[0].dataIndex;
          const date = dates[idx];
          const price = prices[idx];
          const share = shares[idx];
          const delta = shareDeltas[idx];
          const deltaPct = shareDeltaPcts[idx];
          const scale = scales[idx];
          let html = `<div style="margin-bottom:4px;color:${COLORS.textSub}">${date}</div>`;
          html += `<div>价格：${price !== null && price !== undefined ? price.toFixed(3) : "--"}</div>`;
          html += `<div>份额：${share !== null && share !== undefined ? share.toFixed(2) + " 亿份" : "--"}</div>`;
          html += `<div>规模：${scale !== null && scale !== undefined ? scale.toFixed(2) + " 亿元" : "--"}</div>`;
          if (delta !== null && delta !== undefined) {
            const color = delta >= 0 ? COLORS.up : COLORS.down;
            const sign = delta >= 0 ? "+" : "";
            html += `<div style="color:${color}">份额净变动：${sign}${delta.toFixed(2)} 亿份 (${sign}${(deltaPct || 0).toFixed(2)}%)</div>`;
          }
          return html;
        },
      },
      xAxis: {
        type: "category",
        data: dates,
        axisLine: { lineStyle: { color: COLORS.border } },
        axisLabel: { color: COLORS.textSub, fontSize: 10 },
        axisTick: { show: false },
      },
      yAxis: [
        {
          type: "value",
          name: "价格",
          position: "left",
          axisLine: { show: true, lineStyle: { color: COLORS.up } },
          axisLabel: { color: COLORS.textSub, fontSize: 10 },
          splitLine: { lineStyle: { color: COLORS.border } },
          scale: true,
        },
        {
          type: "value",
          name: "份额(亿)",
          position: "right",
          axisLine: { show: true, lineStyle: { color: COLORS.purple } },
          axisLabel: { color: COLORS.textSub, fontSize: 10 },
          splitLine: { show: false },
          scale: true,
        },
      ],
      series: [
        {
          name: "价格",
          type: "line",
          data: prices,
          yAxisIndex: 0,
          showSymbol: false,
          smooth: false,
          lineStyle: { color: COLORS.up, width: 1.8 },
          itemStyle: { color: COLORS.up },
          connectNulls: true,
        },
        {
          name: "份额",
          type: "line",
          data: shares,
          yAxisIndex: 1,
          showSymbol: false,
          smooth: false,
          lineStyle: { color: COLORS.purple, width: 1.5 },
          itemStyle: { color: COLORS.purple },
          areaStyle: { color: COLORS.purple, opacity: 0.12 },
          connectNulls: true,
        },
      ],
    };

    chart.setOption(option, true);
  }

  function renderSubChart(dates, shareDeltas, scales, scaleDeltas) {
    if (!state.chartSub) {
      state.chartSub = echarts.init($("#chartSub"), null, { renderer: "canvas" });
    }
    const chart = state.chartSub;

    const option = {
      backgroundColor: "transparent",
      grid: { left: 54, right: 54, top: 10, bottom: 20 },
      tooltip: {
        trigger: "axis",
        backgroundColor: "#151820",
        borderColor: COLORS.border,
        textStyle: { color: COLORS.text, fontSize: 12, fontFamily: "JetBrains Mono, monospace" },
        formatter: (params) => {
          if (!params || params.length === 0) return "";
          const i = params[0].dataIndex;
          const v = shareDeltas[i];
          const scale = scales[i];
          const scaleDelta = scaleDeltas[i];
          let html = `<div style="margin-bottom:4px;color:${COLORS.textSub}">${dates[i]}</div>`;
          if (v === null || v === undefined) {
            html += `<div>份额净变动：--</div>`;
          } else {
            const sign = v >= 0 ? "+" : "";
            const color = v >= 0 ? COLORS.up : COLORS.down;
            html += `<div style="color:${color}">份额净变动：${sign}${v.toFixed(2)} 亿份</div>`;
          }
          html += `<div>规模：${scale !== null && scale !== undefined ? scale.toFixed(2) + " 亿元" : "--"}</div>`;
          if (scaleDelta !== null && scaleDelta !== undefined) {
            const sign = scaleDelta >= 0 ? "+" : "";
            const color = scaleDelta >= 0 ? COLORS.up : COLORS.down;
            html += `<div style="color:${color}">规模变动：${sign}${scaleDelta.toFixed(2)} 亿元</div>`;
          }
          return html;
        },
      },
      xAxis: {
        type: "category",
        data: dates,
        axisLine: { lineStyle: { color: COLORS.border } },
        axisLabel: { show: false },
        axisTick: { show: false },
      },
      yAxis: {
        type: "value",
        name: "亿份",
        axisLine: { show: false },
        axisLabel: { color: COLORS.textSub, fontSize: 10 },
        splitLine: { lineStyle: { color: COLORS.border } },
      },
      series: [
        {
          name: "份额净变动",
          type: "bar",
          data: shareDeltas,
          itemStyle: {
            color: (params) => (params.value >= 0 ? COLORS.up : COLORS.down),
          },
          barMaxWidth: 12,
        },
      ],
    };

    chart.setOption(option, true);
  }

  function renderMetrics(meta, data, shareDeltas) {
    const validPrices = data.map((r) => r.price).filter((v) => v !== null && v !== undefined);
    const firstPrice = validPrices[0];
    const lastPrice = validPrices[validPrices.length - 1];
    let rangeChg = null;
    if (firstPrice !== undefined && lastPrice !== undefined && firstPrice !== 0) {
      rangeChg = ((lastPrice - firstPrice) / firstPrice) * 100;
    }
    const rangeChgEl = $("#metricRangeChg");
    rangeChgEl.textContent = fmtPct(rangeChg);
    rangeChgEl.className = "metric-value " + pctClass(rangeChg);

    const validShares = data.map((r) => r.share).filter((v) => v !== null && v !== undefined);
    let rangeShareNet = null;
    if (validShares.length >= 2) {
      rangeShareNet = validShares[validShares.length - 1] - validShares[0];
    }
    const rangeShareEl = $("#metricRangeShare");
    rangeShareEl.textContent = fmtShareDelta(rangeShareNet);
    rangeShareEl.className = "metric-value " + pctClass(rangeShareNet);

    const currentShare = validShares.length > 0 ? validShares[validShares.length - 1] : null;
    $("#metricCurrentShare").textContent = currentShare !== null ? fmtShare(currentShare) : "--";

    // 当前规模 = 最新价格 × 最新份额
    const currentScale =
      currentShare !== null && lastPrice !== undefined && lastPrice !== null
        ? lastPrice * currentShare
        : null;
    $("#metricCurrentScale").textContent = fmtScale(currentScale);

    const noteEl = $("#metricShareNote");
    if (meta.exchange === "szse" && meta.share_start_date) {
      noteEl.textContent = `份额历史自 ${meta.share_start_date} 起`;
    } else {
      noteEl.textContent = "";
    }

    $("#metricIndex").textContent = meta.index || "--";
  }

  // ---------------- 窗口 resize ----------------

  window.addEventListener("resize", () => {
    if (state.chartMain) state.chartMain.resize();
    if (state.chartSub) state.chartSub.resize();
  });

  // ---------------- 添加基金弹窗 ----------------

  const modalState = {
    selected: new Set(),
    searchTerm: "",
  };

  function setupModal() {
    const overlay = $("#modalOverlay");
    const openBtn = $("#addFundBtn");
    const closeBtn = $("#modalCloseBtn");
    const cancelBtn = $("#modalCancelBtn");
    const confirmBtn = $("#modalConfirmBtn");
    const searchInput = $("#modalSearchInput");

    function openModal() {
      modalState.selected = new Set();
      modalState.searchTerm = "";
      searchInput.value = "";
      overlay.style.display = "flex";
      renderModalList();
      updateModalFooter();
      searchInput.focus();
    }

    function closeModal() {
      overlay.style.display = "none";
    }

    openBtn.addEventListener("click", openModal);
    closeBtn.addEventListener("click", closeModal);
    cancelBtn.addEventListener("click", closeModal);

    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) closeModal();
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && overlay.style.display === "flex") closeModal();
    });

    searchInput.addEventListener("input", () => {
      modalState.searchTerm = searchInput.value.trim().toLowerCase();
      renderModalList();
    });

    confirmBtn.addEventListener("click", () => {
      if (modalState.selected.size === 0) return;
      addToWatchlist(Array.from(modalState.selected));
      closeModal();
    });
  }

  function renderModalList() {
    const listEl = $("#modalList");
    listEl.innerHTML = "";

    const term = modalState.searchTerm;
    const filtered = term
      ? state.fundsMeta.filter((m) => m.code.includes(term) || m.name.toLowerCase().includes(term))
      : state.fundsMeta;

    if (filtered.length === 0) {
      const looksLikeCode = /^\d{6}$/.test(term);
      listEl.innerHTML = looksLikeCode
        ? `<div class="modal-empty">${term} 不在当前基金池中。<br/>运行 <code>python scripts/add_fund.py ${term}</code> 即可自动加入并抓取数据，<br/>也可在 GitHub Actions 里手动触发并填写该代码。</div>`
        : `<div class="modal-empty">没有匹配的基金，试试代码或名称关键字</div>`;
      updateModalFooter();
      return;
    }

    const groups = [
      { key: "broad", label: "宽基指数" },
      { key: "industry", label: "行业指数" },
    ];

    groups.forEach((g) => {
      const items = filtered.filter((m) => m.cat === g.key);
      if (items.length === 0) return;

      const header = document.createElement("div");
      header.className = `modal-group-header ${g.key}`;
      header.innerHTML = `<span class="bar"></span><span>${g.label}</span>`;
      listEl.appendChild(header);

      items.forEach((m) => {
        const added = state.watchlist.includes(m.code);
        const checked = modalState.selected.has(m.code);
        // 已在观察列表中的基金也列出来（置灰 + "已添加"），避免用户以为"加不了"
        const item = document.createElement(added ? "div" : "label");
        item.className = `modal-item${added ? " added" : ""}`;
        item.innerHTML = `
          <input type="checkbox" ${added || checked ? "checked" : ""} ${added ? "disabled" : ""} data-code="${m.code}" />
          <span class="m-name">${m.name}</span>
          <span class="m-code">${m.code}</span>
          ${added ? '<span class="m-added">已添加</span>' : ""}
        `;
        if (!added) {
          const checkbox = item.querySelector("input");
          checkbox.addEventListener("change", () => {
            if (checkbox.checked) modalState.selected.add(m.code);
            else modalState.selected.delete(m.code);
            updateModalFooter();
          });
        }
        listEl.appendChild(item);
      });
    });

    updateModalFooter();
  }

  function updateModalFooter() {
    $("#modalSelectedCount").textContent = `已选 ${modalState.selected.size} 只`;
    $("#modalConfirmBtn").disabled = modalState.selected.size === 0;
  }

  // ---------------- 启动 ----------------

  document.addEventListener("DOMContentLoaded", () => {
    setupFilterBar();
    setupRangeSelector();
    setupModal();
    setupDragSort();
    init();
  });
})();
