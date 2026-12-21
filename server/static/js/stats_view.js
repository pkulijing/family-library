const CATEGORY_COLORS = [
  "#2f5d50",
  "#b87c2b",
  "#3e6b89",
  "#8c5a44",
  "#5d7d63",
  "#a65722",
  "#6b6588",
  "#4f807c",
  "#9b7846",
  "#7b6b5d",
];

const UNASSIGNED_COLOR = "#a8a298";
const OTHER_COLOR = "#8f9893";

const RATING_COLORS = {
  lt_6: "#c06c5b",
  "6_7": "#c99345",
  "6.0_6.5": "#c48441",
  "6.5_7.0": "#cca049",
  "7_8": "#6d947f",
  "7.0_7.5": "#84a38c",
  "7.5_8.0": "#5c8672",
  "8_9": "#2f5d50",
  "8.0_8.5": "#3c7061",
  "8.5_9.0": "#264f44",
  gte_9: "#b87c2b",
  "9.0_9.5": "#be8736",
  "gte_9.5": "#9e6619",
  unrated: UNASSIGNED_COLOR,
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatPercent(count, denominator) {
  if (!denominator || denominator <= 0) return "0.0%";
  const pct = (count / denominator) * 100;
  return `${pct.toFixed(1)}%`;
}

function truncateLabel(text, maxLen = 7) {
  const str = String(text ?? "");
  if (str.length <= maxLen) return str;
  return `${str.slice(0, maxLen - 1)}…`;
}

function getItemColor(item, idx, isRating) {
  if (item.is_unrated || item.is_unassigned) return UNASSIGNED_COLOR;
  if (item.is_other) return OTHER_COLOR;
  if (isRating) return RATING_COLORS[item.key] || CATEGORY_COLORS[idx % CATEGORY_COLORS.length];
  return CATEGORY_COLORS[idx % CATEGORY_COLORS.length];
}

function computeNiceScale(maxCount) {
  if (maxCount <= 4) return { maxTick: 4, tickCount: 4 };
  if (maxCount <= 6) return { maxTick: 6, tickCount: 3 };
  if (maxCount <= 8) return { maxTick: 8, tickCount: 4 };
  if (maxCount <= 10) return { maxTick: 10, tickCount: 5 };
  const roughStep = maxCount / 4;
  const mag = 10 ** Math.floor(Math.log10(roughStep));
  const norm = roughStep / mag;
  let niceNorm = 1;
  if (norm > 5) niceNorm = 10;
  else if (norm > 2) niceNorm = 5;
  else if (norm > 1) niceNorm = 2;
  const step = niceNorm * mag;
  const tickCount = Math.ceil(maxCount / step);
  return { maxTick: tickCount * step, tickCount };
}

function buildRatingDisplayOrder(items) {
  const rated = items.filter((item) => !item.is_unrated).slice().reverse();
  const unrated = items.filter((item) => item.is_unrated);
  return [...rated, ...unrated];
}

function bindInteractiveElement(el, handler) {
  el.addEventListener("click", () => handler());
  el.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      handler();
    }
  });
}

export function prepareDimensionSeries(
  statsData,
  { dimension = "owner", ratingGranularity = "coarse", includeUnrated = true } = {}
) {
  const overview = statsData?.overview || {
    library_total: 0,
    total: 0,
    rated_count: 0,
    unrated_count: 0,
    avg_rating: null,
    median_rating: null,
    min_rating: null,
    max_rating: null,
  };
  const totalAll = Number(overview.total || 0);
  const ratedCount = Number(overview.rated_count || 0);
  const unratedCount = Number(overview.unrated_count || 0);

  if (dimension === "rating") {
    const raw = ratingGranularity === "fine"
      ? (statsData?.by_rating_fine || [])
      : (statsData?.by_rating_coarse || []);
    const items = includeUnrated ? raw.slice() : raw.filter((b) => !b.is_unrated);
    const denominator = includeUnrated ? totalAll : ratedCount;
    const excludedUnratedCount = includeUnrated ? 0 : unratedCount;
    let emptyReason = "";
    if (totalAll === 0) {
      emptyReason = "filtered_empty";
    } else if (!includeUnrated && ratedCount === 0) {
      emptyReason = "all_unrated_excluded";
    }
    return {
      dimension,
      items,
      denominator,
      totalAll,
      ratedCount,
      unratedCount,
      excludedUnratedCount,
      isRating: true,
      includeUnrated,
      ratingGranularity,
      emptyReason,
    };
  }

  const key = dimension === "shelf"
    ? "by_shelf"
    : (dimension === "status" ? "by_status" : "by_owner");
  const items = Array.isArray(statsData?.[key]) ? statsData[key].slice() : [];
  return {
    dimension,
    items,
    denominator: totalAll,
    totalAll,
    ratedCount,
    unratedCount,
    excludedUnratedCount: 0,
    isRating: false,
    includeUnrated: true,
    ratingGranularity,
    emptyReason: totalAll === 0 || !items.length ? "filtered_empty" : "",
  };
}

export function renderStatsKpis(
  container,
  overview,
  { hasFilters = false, onClickUnrated = null } = {}
) {
  if (!container) return;
  const total = Number(overview?.total || 0);
  const libraryTotal = Number(overview?.library_total || 0);
  const ratedCount = Number(overview?.rated_count || 0);
  const unratedCount = Number(overview?.unrated_count || 0);
  const avgText = overview?.avg_rating != null ? Number(overview.avg_rating).toFixed(2) : "—";
  const medianText = overview?.median_rating != null ? Number(overview.median_rating).toFixed(2) : null;
  const rangeText = (overview?.min_rating != null && overview?.max_rating != null)
    ? `${Number(overview.min_rating).toFixed(1)}–${Number(overview.max_rating).toFixed(1)}`
    : null;
  const avgSub = medianText !== null
    ? `中位数 ${medianText}${rangeText ? ` · ${rangeText}` : ""}`
    : "暂无评分数据";
  const totalSub = hasFilters
    ? `占全库 ${formatPercent(total, libraryTotal)}（共 ${libraryTotal} 本）`
    : "全库总计";
  const ratedSub = `评分覆盖率 ${formatPercent(ratedCount, total)}`;
  const unratedSub = unratedCount > 0
    ? `占比 ${formatPercent(unratedCount, total)} · 点击查看`
    : "全部书籍已有评分";

  const unratedTag = unratedCount > 0 && typeof onClickUnrated === "function" ? "button" : "div";
  const unratedAttrs = unratedTag === "button"
    ? 'type="button" class="stats-kpi-card stats-kpi-clickable" id="btn-stats-kpi-unrated"'
    : 'class="stats-kpi-card"';

  container.innerHTML = `
    <div class="stats-kpi-card">
      <span class="stats-kpi-label">${hasFilters ? "筛选藏书" : "藏书总数"}</span>
      <strong class="stats-kpi-value">${total}<span class="stats-kpi-unit">本</span></strong>
      <span class="stats-kpi-sub">${escapeHtml(totalSub)}</span>
    </div>
    <div class="stats-kpi-card">
      <span class="stats-kpi-label">豆瓣均分</span>
      <strong class="stats-kpi-value stats-kpi-gold">${escapeHtml(avgText)}</strong>
      <span class="stats-kpi-sub">${escapeHtml(avgSub)}</span>
    </div>
    <div class="stats-kpi-card">
      <span class="stats-kpi-label">已评分</span>
      <strong class="stats-kpi-value">${ratedCount}<span class="stats-kpi-unit">本</span></strong>
      <span class="stats-kpi-sub">${escapeHtml(ratedSub)}</span>
    </div>
    <${unratedTag} ${unratedAttrs}>
      <span class="stats-kpi-label">暂无评分</span>
      <strong class="stats-kpi-value stats-kpi-muted">${unratedCount}<span class="stats-kpi-unit">本</span></strong>
      <span class="stats-kpi-sub">${escapeHtml(unratedSub)}</span>
    </${unratedTag}>
  `;

  if (unratedTag === "button") {
    container.querySelector("#btn-stats-kpi-unrated")?.addEventListener("click", () => {
      onClickUnrated();
    });
  }
}

function renderEmptyStage(container, series, { onRestoreUnrated } = {}) {
  if (series.emptyReason === "all_unrated_excluded") {
    container.innerHTML = `
      <div class="stats-empty-stage">
        <p class="empty-title">当前范围内没有已评分书籍</p>
        <p class="subtitle">有 ${series.unratedCount} 本书暂无豆瓣评分，可以开启「含暂无评分」查看分布</p>
        <button type="button" class="btn btn-secondary btn-sm" id="btn-stats-restore-unrated">显示暂无评分</button>
      </div>
    `;
    container.querySelector("#btn-stats-restore-unrated")?.addEventListener("click", () => {
      if (typeof onRestoreUnrated === "function") onRestoreUnrated();
    });
    return;
  }
  container.innerHTML = `
    <div class="stats-empty-stage">
      <p class="empty-title">当前筛选没有匹配书籍</p>
      <p class="subtitle">试着放宽或重置筛选条件</p>
    </div>
  `;
}

export function renderBarChart(
  container,
  series,
  { onDrillDown, onRestoreUnrated } = {}
) {
  if (!container) return;
  if (series.emptyReason) {
    renderEmptyStage(container, series, { onRestoreUnrated });
    return;
  }
  const items = series.items;
  const maxCount = Math.max(1, ...items.map((item) => Number(item.count || 0)));
  const { maxTick, tickCount } = computeNiceScale(maxCount);

  const count = items.length;
  const slotWidth = series.isRating && series.ratingGranularity === "fine" ? 56 : 68;
  const padLeft = 40;
  const padRight = 20;
  const padTop = 26;
  const padBottom = 50;
  const plotHeight = 190;
  const unratedGap = (series.isRating && items.some((it) => it.is_unrated)) ? 18 : 0;
  const plotWidth = Math.max(360, count * slotWidth + unratedGap);
  const svgWidth = padLeft + plotWidth + padRight;
  const svgHeight = padTop + plotHeight + padBottom;
  const barWidth = Math.max(22, Math.min(44, slotWidth - 20));

  const gridLines = [];
  const stepVal = maxTick / tickCount;
  for (let i = 0; i <= tickCount; i += 1) {
    const ratio = i / tickCount;
    const tickVal = stepVal * i;
    const y = padTop + plotHeight - plotHeight * ratio;
    gridLines.push(`
      <line x1="${padLeft}" y1="${y.toFixed(1)}" x2="${padLeft + plotWidth}" y2="${y.toFixed(1)}" class="stats-svg-grid" />
      <text x="${padLeft - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" class="stats-svg-axis-text">${tickVal}</text>
    `);
  }

  let dividerMarkup = "";
  const barMarkups = [];
  const stepWidth = (plotWidth - unratedGap) / count;

  items.forEach((item, idx) => {
    const itemCount = Number(item.count || 0);
    const extraOffset = (series.isRating && item.is_unrated) ? unratedGap : 0;
    const centerX = padLeft + stepWidth * idx + stepWidth / 2 + extraOffset;
    if (series.isRating && item.is_unrated && idx > 0) {
      const dividerX = padLeft + stepWidth * idx + unratedGap / 2;
      dividerMarkup = `
        <line x1="${dividerX.toFixed(1)}" y1="${padTop}" x2="${dividerX.toFixed(1)}" y2="${padTop + plotHeight}" class="stats-svg-divider" />
      `;
    }
    const barH = itemCount > 0 ? Math.max(4, (itemCount / maxTick) * plotHeight) : 0;
    const barX = centerX - barWidth / 2;
    const barY = padTop + plotHeight - barH;
    const color = getItemColor(item, idx, series.isRating);
    const pctText = formatPercent(itemCount, series.denominator);
    const titleTip = `${item.label}：${itemCount} 本（${pctText}）${item.avg_rating != null ? ` · 均分 ${Number(item.avg_rating).toFixed(2)}` : ""}`;
    const labelText = truncateLabel(item.label, series.isRating ? 8 : 6);
    const interactive = itemCount > 0;

    barMarkups.push(`
      <g class="stats-bar-group${interactive ? " is-clickable" : ""}" data-bar-idx="${idx}"${interactive ? ` role="button" tabindex="0" aria-label="${escapeHtml(titleTip)}"` : ""}>
        <title>${escapeHtml(titleTip)}</title>
        <rect x="${(centerX - stepWidth / 2 + 2).toFixed(1)}" y="${padTop}" width="${Math.max(10, stepWidth - 4).toFixed(1)}" height="${plotHeight}" fill="transparent" />
        ${barH > 0 ? `<rect x="${barX.toFixed(1)}" y="${barY.toFixed(1)}" width="${barWidth.toFixed(1)}" height="${barH.toFixed(1)}" rx="6" fill="${color}" class="stats-svg-bar" />` : `<line x1="${(barX + 4).toFixed(1)}" y1="${(padTop + plotHeight - 1).toFixed(1)}" x2="${(barX + barWidth - 4).toFixed(1)}" y2="${(padTop + plotHeight - 1).toFixed(1)}" stroke="${color}" stroke-opacity="0.35" stroke-width="2" stroke-linecap="round" />`}
        <text x="${centerX.toFixed(1)}" y="${(barY - 6).toFixed(1)}" text-anchor="middle" class="stats-svg-value${itemCount === 0 ? " is-zero" : ""}">${itemCount}</text>
        <text x="${centerX.toFixed(1)}" y="${(padTop + plotHeight + 20).toFixed(1)}" text-anchor="middle" class="stats-svg-label">${escapeHtml(labelText)}</text>
        <text x="${centerX.toFixed(1)}" y="${(padTop + plotHeight + 35).toFixed(1)}" text-anchor="middle" class="stats-svg-pct">${itemCount > 0 ? pctText : ""}</text>
      </g>
    `);
  });

  const needsScroll = count > 8 || (series.isRating && series.ratingGranularity === "fine");
  const svgClass = needsScroll ? "stats-svg-chart stats-svg-scrollable" : "stats-svg-chart";
  const svgStyle = needsScroll ? `width:${svgWidth}px;min-width:100%;height:auto;` : "width:100%;height:auto;";

  container.innerHTML = `
    <div class="stats-bar-scroll">
      <svg viewBox="0 0 ${svgWidth} ${svgHeight}" class="${svgClass}" style="${svgStyle}" role="img" aria-label="藏书统计柱状图">
        ${gridLines.join("")}
        <line x1="${padLeft}" y1="${padTop + plotHeight}" x2="${padLeft + plotWidth}" y2="${padTop + plotHeight}" class="stats-svg-baseline" />
        ${dividerMarkup}
        ${barMarkups.join("")}
      </svg>
    </div>
  `;

  container.querySelectorAll(".stats-bar-group.is-clickable").forEach((el) => {
    const idx = Number(el.dataset.barIdx);
    const item = items[idx];
    if (item && typeof onDrillDown === "function") {
      bindInteractiveElement(el, () => onDrillDown(item));
    }
  });
}

function buildDonutArcPath(cx, cy, outerR, innerR, startAngle, endAngle) {
  const largeArc = endAngle - startAngle > Math.PI ? 1 : 0;
  const x1 = cx + outerR * Math.cos(startAngle);
  const y1 = cy + outerR * Math.sin(startAngle);
  const x2 = cx + outerR * Math.cos(endAngle);
  const y2 = cy + outerR * Math.sin(endAngle);
  const x3 = cx + innerR * Math.cos(endAngle);
  const y3 = cy + innerR * Math.sin(endAngle);
  const x4 = cx + innerR * Math.cos(startAngle);
  const y4 = cy + innerR * Math.sin(startAngle);
  return [
    `M ${x1.toFixed(2)} ${y1.toFixed(2)}`,
    `A ${outerR} ${outerR} 0 ${largeArc} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`,
    `L ${x3.toFixed(2)} ${y3.toFixed(2)}`,
    `A ${innerR} ${innerR} 0 ${largeArc} 0 ${x4.toFixed(2)} ${y4.toFixed(2)}`,
    "Z",
  ].join(" ");
}

export function renderDonutChart(
  container,
  series,
  { onDrillDown, onRestoreUnrated } = {}
) {
  if (!container) return;
  if (series.emptyReason) {
    renderEmptyStage(container, series, { onRestoreUnrated });
    return;
  }

  const ordered = series.isRating ? buildRatingDisplayOrder(series.items) : series.items;
  const nonZero = ordered.filter((item) => Number(item.count || 0) > 0);
  if (!nonZero.length) {
    renderEmptyStage(container, series, { onRestoreUnrated });
    return;
  }

  let slices = nonZero;
  if ((series.dimension === "owner" || series.dimension === "shelf") && nonZero.length > 8) {
    const head = nonZero.slice(0, 7);
    const tail = nonZero.slice(7);
    const otherCount = tail.reduce((sum, item) => sum + Number(item.count || 0), 0);
    slices = [
      ...head,
      {
        key: "__other__",
        label: `其他（含 ${tail.length} 项）`,
        count: otherCount,
        is_other: true,
        mergedItems: tail,
      },
    ];
  }

  const sumCount = slices.reduce((sum, item) => sum + Number(item.count || 0), 0);
  const cx = 110;
  const cy = 110;
  const outerR = 84;
  const innerR = 54;
  const midR = (outerR + innerR) / 2;
  const strokeW = outerR - innerR;
  const isSingleFullSlice = slices.length === 1;

  const arcMarkups = [];
  let cursor = -Math.PI / 2;

  slices.forEach((item, idx) => {
    const val = Number(item.count || 0);
    const angle = (val / sumCount) * Math.PI * 2;
    const color = getItemColor(item, idx, series.isRating);
    const pctText = formatPercent(val, series.denominator);
    const tip = `${item.label}：${val} 本（${pctText}）`;

    if (isSingleFullSlice || angle >= Math.PI * 2 - 1e-6) {
      arcMarkups.push(`
        <circle cx="${cx}" cy="${cy}" r="${midR}" fill="none" stroke="${color}" stroke-width="${strokeW}"
          class="stats-donut-slice" data-slice-idx="${idx}" role="button" tabindex="0" aria-label="${escapeHtml(tip)}">
          <title>${escapeHtml(tip)}</title>
        </circle>
      `);
    } else {
      const gap = slices.length > 1 ? Math.min(0.025, angle * 0.15) : 0;
      const start = cursor + gap / 2;
      const end = cursor + angle - gap / 2;
      const d = buildDonutArcPath(cx, cy, outerR, innerR, start, Math.max(start + 0.002, end));
      arcMarkups.push(`
        <path d="${d}" fill="${color}" class="stats-donut-slice" data-slice-idx="${idx}"
          role="button" tabindex="0" aria-label="${escapeHtml(tip)}">
          <title>${escapeHtml(tip)}</title>
        </path>
      `);
    }
    cursor += angle;
  });

  const centerDefaultUnit = series.isRating && !series.includeUnrated ? "本已评分" : "本藏书";
  const legendRows = slices.map((item, idx) => {
    const color = getItemColor(item, idx, series.isRating);
    const val = Number(item.count || 0);
    const pctText = formatPercent(val, series.denominator);
    const avgBadge = !item.is_other && !series.isRating && item.avg_rating != null
      ? `<span class="stats-legend-avg">均分 ${Number(item.avg_rating).toFixed(1)}</span>`
      : "";
    const otherToggleHint = item.is_other ? `<span class="stats-legend-toggle">展开 ▾</span>` : "";
    return `
      <div class="stats-legend-entry">
        <button type="button" class="stats-legend-row" data-slice-idx="${idx}">
          <span class="stats-swatch" style="background:${color}"></span>
          <span class="stats-legend-name">${escapeHtml(item.label)}</span>
          ${avgBadge}
          ${otherToggleHint}
          <span class="stats-legend-meta"><strong>${val}</strong> 本 · ${pctText}</span>
        </button>
        ${item.is_other ? `
          <div class="stats-donut-other-list is-hidden" data-other-panel="${idx}">
            ${item.mergedItems.map((sub, subIdx) => `
              <button type="button" class="stats-other-item" data-other-parent="${idx}" data-other-sub="${subIdx}">
                <span class="stats-legend-name">${escapeHtml(sub.label)}</span>
                <span class="stats-legend-meta">${sub.count} 本 · ${formatPercent(sub.count, series.denominator)}</span>
              </button>
            `).join("")}
          </div>
        ` : ""}
      </div>
    `;
  }).join("");

  container.innerHTML = `
    <div class="stats-donut-layout">
      <div class="stats-donut-svg-wrap">
        <svg viewBox="0 0 220 220" class="stats-donut-svg" role="img" aria-label="藏书统计环形图">
          ${arcMarkups.join("")}
        </svg>
        <div class="stats-donut-center" aria-live="polite">
          <strong class="stats-donut-center-value" id="stats-donut-val">${series.denominator}</strong>
          <span class="stats-donut-center-label" id="stats-donut-lbl">${centerDefaultUnit}</span>
        </div>
      </div>
      <div class="stats-donut-legend">
        ${legendRows}
      </div>
    </div>
  `;

  const valEl = container.querySelector("#stats-donut-val");
  const lblEl = container.querySelector("#stats-donut-lbl");

  const setActiveSlice = (idx) => {
    container.querySelectorAll(".stats-donut-slice").forEach((el) => {
      el.classList.toggle("is-highlighted", Number(el.dataset.sliceIdx) === idx);
    });
    container.querySelectorAll(".stats-legend-row").forEach((el) => {
      el.classList.toggle("is-highlighted", Number(el.dataset.sliceIdx) === idx);
    });
    if (idx === null || !slices[idx]) {
      valEl.textContent = String(series.denominator);
      lblEl.textContent = centerDefaultUnit;
      return;
    }
    const item = slices[idx];
    valEl.textContent = `${item.count} 本`;
    lblEl.textContent = `${truncateLabel(item.label, 9)} · ${formatPercent(item.count, series.denominator)}`;
  };

  const handleSliceClick = (idx) => {
    const item = slices[idx];
    if (!item) return;
    if (item.is_other) {
      const panel = container.querySelector(`[data-other-panel="${idx}"]`);
      const hint = container.querySelector(`.stats-legend-row[data-slice-idx="${idx}"] .stats-legend-toggle`);
      if (panel) {
        const hidden = panel.classList.toggle("is-hidden");
        if (hint) hint.textContent = hidden ? "展开 ▾" : "收起 ▴";
      }
      return;
    }
    if (typeof onDrillDown === "function") onDrillDown(item);
  };

  container.querySelectorAll("[data-slice-idx]").forEach((el) => {
    const idx = Number(el.dataset.sliceIdx);
    el.addEventListener("mouseenter", () => setActiveSlice(idx));
    el.addEventListener("mouseleave", () => setActiveSlice(null));
    el.addEventListener("focus", () => setActiveSlice(idx));
    el.addEventListener("blur", () => setActiveSlice(null));
    if (el.tagName.toLowerCase() === "button") {
      el.addEventListener("click", () => handleSliceClick(idx));
    } else {
      bindInteractiveElement(el, () => handleSliceClick(idx));
    }
  });

  container.querySelectorAll(".stats-other-item").forEach((btn) => {
    const parentIdx = Number(btn.dataset.otherParent);
    const subIdx = Number(btn.dataset.otherSub);
    const subItem = slices[parentIdx]?.mergedItems?.[subIdx];
    if (subItem && typeof onDrillDown === "function") {
      btn.addEventListener("click", () => onDrillDown(subItem));
    }
  });
}

export function renderHorizontalChart(
  container,
  series,
  { onDrillDown, onRestoreUnrated } = {}
) {
  if (!container) return;
  if (series.emptyReason) {
    renderEmptyStage(container, series, { onRestoreUnrated });
    return;
  }

  const ordered = series.isRating ? buildRatingDisplayOrder(series.items) : series.items;
  const nonZero = ordered.filter((item) => Number(item.count || 0) > 0);
  if (!nonZero.length) {
    renderEmptyStage(container, series, { onRestoreUnrated });
    return;
  }

  const maxCount = Math.max(1, ...nonZero.map((item) => Number(item.count || 0)));
  const rowsHtml = nonZero.map((item, idx) => {
    const val = Number(item.count || 0);
    const color = getItemColor(item, idx, series.isRating);
    const pctText = formatPercent(val, series.denominator);
    const widthPct = Math.max(3, (val / maxCount) * 100);
    const avgBadge = !series.isRating && item.avg_rating != null
      ? `<span class="badge badge-gold">均分 ${Number(item.avg_rating).toFixed(1)}</span>`
      : "";
    return `
      <button type="button" class="stats-rank-row" data-rank-idx="${idx}">
        <div class="stats-rank-top">
          <div class="stats-rank-title">
            <span class="stats-swatch" style="background:${color}"></span>
            <span class="stats-rank-label">${escapeHtml(item.label)}</span>
            ${avgBadge}
          </div>
          <div class="stats-rank-value">
            <strong>${val}</strong> 本 <span class="stats-rank-pct">(${pctText})</span>
          </div>
        </div>
        <div class="stats-rank-track">
          <div class="stats-rank-fill" style="width:${widthPct.toFixed(1)}%;background:${color}"></div>
        </div>
      </button>
    `;
  }).join("");

  container.innerHTML = `<div class="stats-rank-list">${rowsHtml}</div>`;

  container.querySelectorAll(".stats-rank-row").forEach((btn) => {
    const idx = Number(btn.dataset.rankIdx);
    const item = nonZero[idx];
    if (item && typeof onDrillDown === "function") {
      btn.addEventListener("click", () => onDrillDown(item));
    }
  });
}
