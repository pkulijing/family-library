import {
  attachBookToUnresolved,
  batchUpdateBooks,
  coverProxyUrl,
  createBook,
  createOption,
  deleteBook,
  deleteOption,
  deleteUnresolved,
  enrichUnresolved,
  getBook,
  getOpenLibrarySettings,
  listBooks,
  listOptions,
  listUnresolved,
  lookupIsbn,
  recordUnresolved,
  retryUnresolved,
  testOpenLibraryConnection,
  unresolvedExportUrl,
  updateBook,
  updateOpenLibrarySettings,
  updateOption,
  updateUnresolved,
} from "./api.js";
import { canonicalizeIsbn, isbn13ToIsbn10 } from "./isbn.js";
import { LookupQueue } from "./lookup_queue.js";
import { IsbnScanner } from "./scanner.js";

const STATUS_LABELS = {
  unread: "买未读",
  reading: "在读",
  read_keep: "读过收藏",
  read_sell: "读过待出",
  collect: "收藏不读",
};

const SOURCE_LABELS = {
  douban: "豆瓣",
  openlibrary: "Open Library",
  isbn_work: "isbn.work",
  manual: "手动录入",
};

const UNASSIGNED_FILTER = "__none__";
const BATCH_KEEP = "__keep__";
const BATCH_CLEAR = "__clear__";

const state = {
  activeTab: "scan",
  books: [],
  shelves: [],
  owners: [],
  tags: [],
  managedOptions: {
    shelves: [],
    owners: [],
    defaults: { shelf: null, owner: null },
    unassigned_counts: { shelf: 0, owner: 0 },
  },
  filterQ: "",
  filterStatus: "",
  filterShelf: "",
  filterOwner: "",
  filterTag: "",
  batchMode: false,
  selectedBookIds: new Set(),
  lastClickedBookIndex: null,
  editingOptionId: null,
  batchSubmitting: false,
  booksReqSeq: 0,
  optionsReqSeq: 0,
  olSettings: null,
  olSettingsReqSeq: 0,
  olSettingsDirty: false,
  olSettingsSaving: false,
  olSettingsTesting: false,
  detailSessionSeq: 0,
  pendingMetadata: null,
  pendingEnrichItem: null,
  pendingEnrichBook: null,
  unresolvedItems: [],
  pendingByIsbn: new Map(),
  pendingFilterStatus: "pending",
  pendingFilterQ: "",
  pendingSearchTimer: null,
  unresolvedContext: null,
  editingBook: null,
  detailBook: null,
  entryExtraFields: null,
  resumeAfterModal: false,
  inFlightRetryIds: new Set(),
  unresolvedReqSeq: 0,
  freshActionSeq: 0,
  searchTimer: null,
  toastTimer: null,
};

function isRetryBusy() {
  return state.inFlightRetryIds.size > 0;
}

const els = {
  tabPanels: {
    scan: document.getElementById("tab-scan"),
    shelf: document.getElementById("tab-shelf"),
    pending: document.getElementById("tab-pending"),
    settings: document.getElementById("tab-settings"),
  },
  navButtons: document.querySelectorAll("[data-tab]"),
  headerCount: document.getElementById("header-count"),
  headerPendingCount: document.getElementById("header-pending-count"),
  mobilePendingCount: document.getElementById("mobile-pending-count"),
  shelfTotal: document.getElementById("shelf-total"),
  shelfFilter: document.getElementById("shelf-filter"),
  ownerFilter: document.getElementById("owner-filter"),
  tagFilter: document.getElementById("tag-filter"),
  searchInput: document.getElementById("search-input"),
  statusChips: document.querySelectorAll("#status-chips .chip"),
  btnToggleBatch: document.getElementById("btn-toggle-batch"),
  batchBar: document.getElementById("batch-bar"),
  batchCountLabel: document.getElementById("batch-count-label"),
  batchHint: document.getElementById("batch-hint"),
  btnBatchSelectAll: document.getElementById("btn-batch-select-all"),
  btnBatchInvert: document.getElementById("btn-batch-invert"),
  btnBatchClear: document.getElementById("btn-batch-clear"),
  btnBatchExit: document.getElementById("btn-batch-exit"),
  batchShelfSelect: document.getElementById("batch-shelf-select"),
  batchOwnerSelect: document.getElementById("batch-owner-select"),
  btnBatchApply: document.getElementById("btn-batch-apply"),
  bookGrid: document.getElementById("book-grid"),
  shelfEmpty: document.getElementById("shelf-empty"),
  btnEmptyGoScan: document.getElementById("btn-empty-go-scan"),

  settingsUnassignedBar: document.getElementById("settings-unassigned-bar"),
  olStatusBadge: document.getElementById("ol-status-badge"),
  olSettingsForm: document.getElementById("ol-settings-form"),
  olEnabledInput: document.getElementById("ol-enabled-input"),
  olProvidersHint: document.getElementById("ol-providers-hint"),
  olProxyInput: document.getElementById("ol-proxy-input"),
  olTestResult: document.getElementById("ol-test-result"),
  btnOlSave: document.getElementById("btn-ol-save"),
  btnOlTest: document.getElementById("btn-ol-test"),
  btnOlClearProxy: document.getElementById("btn-ol-clear-proxy"),
  settingsShelfDefaultBadge: document.getElementById("settings-shelf-default-badge"),
  settingsOwnerDefaultBadge: document.getElementById("settings-owner-default-badge"),
  addShelfForm: document.getElementById("add-shelf-form"),
  newShelfInput: document.getElementById("new-shelf-input"),
  settingsShelfList: document.getElementById("settings-shelf-list"),
  addOwnerForm: document.getElementById("add-owner-form"),
  newOwnerInput: document.getElementById("new-owner-input"),
  settingsOwnerList: document.getElementById("settings-owner-list"),

  pendingTotal: document.getElementById("pending-total"),
  btnCopyPendingIsbns: document.getElementById("btn-copy-pending-isbns"),
  btnExportPendingTxt: document.getElementById("btn-export-pending-txt"),
  btnExportPendingJson: document.getElementById("btn-export-pending-json"),
  pendingSearchInput: document.getElementById("pending-search-input"),
  pendingStatusChips: document.querySelectorAll("#pending-status-chips .chip"),
  pendingList: document.getElementById("pending-list"),
  pendingEmpty: document.getElementById("pending-empty"),

  viewfinderWrap: document.getElementById("viewfinder-wrap"),
  videoEl: document.getElementById("scanner-video"),
  engineBadge: document.getElementById("engine-badge"),
  scannerError: document.getElementById("scanner-error"),
  btnToggleScan: document.getElementById("btn-toggle-scan"),
  btnToggleTorch: document.getElementById("btn-toggle-torch"),
  toggleContinuous: document.getElementById("toggle-continuous"),
  scanDefaultsBar: document.getElementById("scan-defaults-bar"),
  manualIsbnForm: document.getElementById("manual-isbn-form"),
  isbnInput: document.getElementById("isbn-input"),
  btnLookupIsbn: document.getElementById("btn-lookup-isbn"),
  btnOpenManual: document.getElementById("btn-open-manual"),
  scanQueueBar: document.getElementById("scan-queue-bar"),
  scanStatus: document.getElementById("scan-status"),
  scanRecentCard: document.getElementById("scan-recent-card"),

  confirmModal: document.getElementById("confirm-modal"),
  confirmTitle: document.getElementById("confirm-title"),
  confirmBody: document.getElementById("confirm-body"),
  confirmStatus: document.getElementById("confirm-status"),
  confirmShelf: document.getElementById("confirm-shelf"),
  confirmOwner: document.getElementById("confirm-owner"),
  confirmTags: document.getElementById("confirm-tags"),
  btnConfirmSave: document.getElementById("btn-confirm-save"),
  btnConfirmEdit: document.getElementById("btn-confirm-edit"),

  entryModal: document.getElementById("entry-modal"),
  entryTitle: document.getElementById("entry-title"),
  entryForm: document.getElementById("entry-form"),
  entryIsbn: document.getElementById("entry-isbn"),
  entryBookTitle: document.getElementById("entry-book-title"),
  entryAuthor: document.getElementById("entry-author"),
  entryTranslator: document.getElementById("entry-translator"),
  entryPublisher: document.getElementById("entry-publisher"),
  entryPubDate: document.getElementById("entry-pub-date"),
  entryStatus: document.getElementById("entry-status"),
  entryShelf: document.getElementById("entry-shelf"),
  entryOwner: document.getElementById("entry-owner"),
  entryTags: document.getElementById("entry-tags"),
  entryNote: document.getElementById("entry-note"),
  entryError: document.getElementById("entry-error"),

  detailModal: document.getElementById("detail-modal"),
  detailBody: document.getElementById("detail-body"),
  btnDetailRetry: document.getElementById("btn-detail-retry"),
  btnDetailEdit: document.getElementById("btn-detail-edit"),
  btnDetailDouban: document.getElementById("btn-detail-douban"),
  btnDetailDelete: document.getElementById("btn-detail-delete"),

  unresolvedModal: document.getElementById("unresolved-modal"),
  unresolvedModalTitle: document.getElementById("unresolved-modal-title"),
  unresolvedSummary: document.getElementById("unresolved-summary"),
  unresolvedForm: document.getElementById("unresolved-form"),
  unresolvedTitle: document.getElementById("unresolved-title"),
  unresolvedShelf: document.getElementById("unresolved-shelf"),
  unresolvedOwner: document.getElementById("unresolved-owner"),
  unresolvedNote: document.getElementById("unresolved-note"),
  unresolvedError: document.getElementById("unresolved-error"),
  btnUnresolvedSaveBook: document.getElementById("btn-unresolved-save-book"),
  btnUnresolvedRecordOnly: document.getElementById("btn-unresolved-record-only"),
  btnUnresolvedFullManual: document.getElementById("btn-unresolved-full-manual"),

  toast: document.getElementById("toast"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function parseTagsInput(raw) {
  const result = [];
  const seen = new Set();
  for (const part of String(raw ?? "").split(/[,，、;；]/)) {
    const tag = part.trim();
    if (tag && !seen.has(tag)) {
      seen.add(tag);
      result.push(tag);
    }
  }
  return result;
}

function formatTagsInput(tags) {
  return Array.isArray(tags) ? tags.join(", ") : "";
}

function safeHttpUrl(url) {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : null;
  } catch {
    return null;
  }
}

function showToast(message) {
  els.toast.textContent = message;
  els.toast.classList.remove("is-hidden");
  if (state.toastTimer) {
    window.clearTimeout(state.toastTimer);
  }
  state.toastTimer = window.setTimeout(() => {
    els.toast.classList.add("is-hidden");
  }, 2600);
}

function setScanStatus(message) {
  if (!message) {
    els.scanStatus.classList.add("is-hidden");
    els.scanStatus.textContent = "";
    return;
  }
  els.scanStatus.textContent = message;
  els.scanStatus.classList.remove("is-hidden");
}

function setScannerError(message) {
  if (!message) {
    els.scannerError.classList.add("is-hidden");
    els.scannerError.textContent = "";
    return;
  }
  els.scannerError.textContent = message;
  els.scannerError.classList.remove("is-hidden");
}

function renderCoverHtml(src, title, extraClass = "") {
  const cls = extraClass ? ` ${extraClass}` : "";
  const safeTitle = escapeHtml(title || "无封面");
  if (src) {
    return `<img class="book-cover${cls}" src="${escapeHtml(src)}" alt="${safeTitle}" loading="lazy" data-fallback-title="${safeTitle}">`;
  }
  return `<div class="cover-placeholder${cls}">${safeTitle}</div>`;
}

function attachCoverFallbacks(container) {
  container.querySelectorAll("img[data-fallback-title]").forEach((img) => {
    img.addEventListener("error", () => {
      const placeholder = document.createElement("div");
      placeholder.className = img.className.replace("book-cover", "cover-placeholder");
      placeholder.textContent = img.dataset.fallbackTitle || "无封面";
      img.replaceWith(placeholder);
    }, { once: true });
  });
}

function mergeTags(first, second) {
  const result = [];
  const seen = new Set();
  for (const tag of [...(Array.isArray(first) ? first : []), ...(Array.isArray(second) ? second : [])]) {
    const cleaned = String(tag ?? "").trim();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      result.push(cleaned);
    }
  }
  return result;
}

function formatDateTime(ms) {
  if (!ms) return "";
  try {
    return new Date(ms).toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

function hasOpenModal() {
  return (
    !els.confirmModal.classList.contains("is-hidden") ||
    !els.entryModal.classList.contains("is-hidden") ||
    !els.detailModal.classList.contains("is-hidden") ||
    !els.unresolvedModal.classList.contains("is-hidden")
  );
}

function scheduleResumeAndDrain() {
  queueMicrotask(() => {
    if (!hasOpenModal() && !isRetryBusy()) {
      if (state.resumeAfterModal && state.activeTab === "scan" && scanner.running) {
        state.resumeAfterModal = false;
        scanner.resume();
      }
      lookupQueue.drain();
    }
    renderScanQueue(lookupQueue.snapshot());
  });
}

function openModal(modalEl) {
  if (scanner.running && !scanner.paused) {
    state.resumeAfterModal = true;
    scanner.pause();
  }
  modalEl.classList.remove("is-hidden");
  renderScanQueue(lookupQueue.snapshot());
}

function closeModal(modalEl) {
  modalEl.classList.add("is-hidden");
  if (modalEl === els.confirmModal) {
    state.pendingMetadata = null;
    state.pendingEnrichItem = null;
    state.pendingEnrichBook = null;
    els.confirmStatus.value = "unread";
  } else if (modalEl === els.entryModal) {
    state.editingBook = null;
    state.entryExtraFields = null;
  } else if (modalEl === els.detailModal) {
    state.detailSessionSeq += 1;
    state.detailBook = null;
  } else if (modalEl === els.unresolvedModal) {
    state.unresolvedContext = null;
  }
  scheduleResumeAndDrain();
}

const scanner = new IsbnScanner({
  videoEl: els.videoEl,
  fallbackContainerId: "qr-fallback-reader",
  onDetected: (isbn) => enqueueLookup(isbn, { fromScanner: true }),
  onStateChange: ({ running, paused, mode, torchSupported, torchOn }) => {
    els.viewfinderWrap.classList.toggle("is-native", running && mode === "native");
    els.viewfinderWrap.classList.toggle("is-fallback", running && mode === "fallback");
    els.btnToggleScan.textContent = running ? "停止扫码" : "开启扫码";

    if (!running) {
      els.engineBadge.textContent = "待启动";
      els.engineBadge.className = "badge badge-muted";
    } else if (paused) {
      els.engineBadge.textContent = "已暂停";
      els.engineBadge.className = "badge badge-gold";
    } else {
      els.engineBadge.textContent = mode === "native" ? "原生条码引擎" : "兼容引擎";
      els.engineBadge.className = "badge badge-accent";
    }

    els.btnToggleTorch.classList.toggle("is-hidden", !torchSupported);
    els.btnToggleTorch.textContent = torchOn ? "关闭补光" : "补光灯";
  },
  onError: (msg) => {
    setScannerError(msg);
  },
});

function getOptionItems(category) {
  return category === "shelf"
    ? (state.managedOptions.shelves || [])
    : (state.managedOptions.owners || []);
}

function getDefaultShelf() {
  return state.managedOptions.defaults?.shelf || "";
}

function getDefaultOwner() {
  return state.managedOptions.defaults?.owner || "";
}

function populateOptionSelect(selectEl, options, { currentValue = "", emptyLabel = "未设置" } = {}) {
  if (!selectEl) return;
  const list = Array.isArray(options) ? options : [];
  const targetVal = currentValue || "";
  selectEl.innerHTML = "";

  const emptyOpt = document.createElement("option");
  emptyOpt.value = "";
  emptyOpt.textContent = (!list.length && !targetVal)
    ? `${emptyLabel}（可前往管理页添加）`
    : emptyLabel;
  selectEl.appendChild(emptyOpt);

  const names = new Set();
  for (const item of list) {
    names.add(item.name);
    const opt = document.createElement("option");
    opt.value = item.name;
    opt.textContent = item.is_default ? `${item.name}（默认）` : item.name;
    selectEl.appendChild(opt);
  }

  if (targetVal && !names.has(targetVal)) {
    const legacyOpt = document.createElement("option");
    legacyOpt.value = targetVal;
    legacyOpt.textContent = `${targetVal}（未在预设中）`;
    selectEl.appendChild(legacyOpt);
  }
  selectEl.value = targetVal;
}

function populateBatchSelect(selectEl, options, { keepLabel = "保持不变", clearLabel = "清空" } = {}) {
  if (!selectEl) return;
  const list = Array.isArray(options) ? options : [];
  const prev = selectEl.value || BATCH_KEEP;
  selectEl.innerHTML = "";

  const keepOpt = document.createElement("option");
  keepOpt.value = BATCH_KEEP;
  keepOpt.textContent = keepLabel;
  selectEl.appendChild(keepOpt);

  const clearOpt = document.createElement("option");
  clearOpt.value = BATCH_CLEAR;
  clearOpt.textContent = clearLabel;
  selectEl.appendChild(clearOpt);

  const validValues = new Set([BATCH_KEEP, BATCH_CLEAR]);
  for (const item of list) {
    validValues.add(item.name);
    const opt = document.createElement("option");
    opt.value = item.name;
    opt.textContent = item.is_default ? `${item.name}（默认）` : item.name;
    selectEl.appendChild(opt);
  }

  selectEl.value = validValues.has(prev) ? prev : BATCH_KEEP;
}

function renderScanDefaultsBar() {
  if (!els.scanDefaultsBar) return;
  const defaultShelf = getDefaultShelf();
  const defaultOwner = getDefaultOwner();
  const shelfBadge = defaultShelf
    ? `<span class="badge badge-muted">书架：${escapeHtml(defaultShelf)}</span>`
    : `<span class="badge badge-muted">书架：未设默认</span>`;
  const ownerBadge = defaultOwner
    ? `<span class="badge badge-owner">主人：${escapeHtml(defaultOwner)}</span>`
    : `<span class="badge badge-muted">主人：未设默认</span>`;

  els.scanDefaultsBar.innerHTML = `
    <div class="scan-defaults-items">
      <span>新书默认：</span>
      ${shelfBadge}
      ${ownerBadge}
    </div>
    <button type="button" class="scan-defaults-link" id="btn-goto-settings">配置默认值</button>
  `;
  els.scanDefaultsBar.querySelector("#btn-goto-settings")?.addEventListener("click", () => {
    switchTab("settings");
  });
}

function syncBatchSelects() {
  populateBatchSelect(els.batchShelfSelect, getOptionItems("shelf"), {
    keepLabel: "保持不变",
    clearLabel: "清空书架",
  });
  populateBatchSelect(els.batchOwnerSelect, getOptionItems("owner"), {
    keepLabel: "保持不变",
    clearLabel: "清空主人",
  });
}

function updateBatchUI() {
  els.btnToggleBatch.classList.toggle("is-active-toggle", state.batchMode);
  els.btnToggleBatch.textContent = state.batchMode ? "退出批量" : "批量修改";
  els.btnToggleBatch.disabled = state.batchSubmitting;
  els.batchBar.classList.toggle("is-hidden", !state.batchMode);
  els.bookGrid.classList.toggle("is-batch-mode", state.batchMode);

  const selectedCount = state.selectedBookIds.size;
  const visibleCount = state.books.length;
  els.batchCountLabel.textContent = `已选 ${selectedCount} / 当前列表 ${visibleCount} 本`;

  const hasOptions = getOptionItems("shelf").length > 0 || getOptionItems("owner").length > 0;
  els.batchHint.textContent = hasOptions
    ? "点击卡片勾选，按住 Shift 可区间选择"
    : "尚未预设书架或主人选项，可前往「设置」添加，或先使用清空";

  const hasChange =
    els.batchShelfSelect.value !== BATCH_KEEP || els.batchOwnerSelect.value !== BATCH_KEEP;
  els.btnBatchSelectAll.disabled = state.batchSubmitting || visibleCount === 0;
  els.btnBatchInvert.disabled = state.batchSubmitting || visibleCount === 0;
  els.btnBatchClear.disabled = state.batchSubmitting || selectedCount === 0;
  els.btnBatchExit.disabled = state.batchSubmitting;
  els.batchShelfSelect.disabled = state.batchSubmitting;
  els.batchOwnerSelect.disabled = state.batchSubmitting;
  els.btnBatchApply.disabled = state.batchSubmitting || selectedCount === 0 || !hasChange;
  els.btnBatchApply.textContent = state.batchSubmitting ? "修改中…" : "应用修改";
}

function setBatchMode(enabled) {
  state.batchMode = Boolean(enabled);
  if (!state.batchMode) {
    state.selectedBookIds.clear();
    state.lastClickedBookIndex = null;
    els.batchShelfSelect.value = BATCH_KEEP;
    els.batchOwnerSelect.value = BATCH_KEEP;
  }
  renderBooks();
  updateBatchUI();
}

function syncBatchCardClasses() {
  els.bookGrid.querySelectorAll(".book-card[data-book-id]").forEach((card) => {
    const id = Number(card.dataset.bookId);
    const selected = state.selectedBookIds.has(id);
    card.classList.toggle("is-selected", selected);
    card.setAttribute("aria-pressed", selected ? "true" : "false");
    const indicator = card.querySelector(".book-select-indicator");
    if (indicator) {
      indicator.textContent = selected ? "✓" : "";
    }
  });
}

function jumpToShelfFilter({ shelf = undefined, owner = undefined, enterBatch = false } = {}) {
  state.filterQ = "";
  els.searchInput.value = "";
  state.filterStatus = "";
  els.statusChips.forEach((c) => c.classList.toggle("is-active", (c.dataset.status || "") === ""));
  state.filterTag = "";
  els.tagFilter.value = "";
  state.filterShelf = shelf !== undefined ? shelf : "";
  state.filterOwner = owner !== undefined ? owner : "";
  state.batchMode = Boolean(enterBatch);
  state.selectedBookIds.clear();
  state.lastClickedBookIndex = null;
  if (state.batchMode) {
    syncBatchSelects();
    els.batchShelfSelect.value = BATCH_KEEP;
    els.batchOwnerSelect.value = BATCH_KEEP;
  }
  updateBatchUI();
  switchTab("shelf");
}

function renderOptionCategory(category) {
  const isShelf = category === "shelf";
  const list = getOptionItems(category);
  const badgeEl = isShelf ? els.settingsShelfDefaultBadge : els.settingsOwnerDefaultBadge;
  const listEl = isShelf ? els.settingsShelfList : els.settingsOwnerList;
  const defaultVal = isShelf ? getDefaultShelf() : getDefaultOwner();

  if (badgeEl) {
    badgeEl.textContent = defaultVal ? `默认：${defaultVal}` : "未设默认";
    badgeEl.className = defaultVal ? "badge badge-accent" : "badge badge-muted";
  }
  if (!listEl) return;

  let preservedDraft = null;
  let preservedFocus = false;
  let preservedSelStart = null;
  let preservedSelEnd = null;
  if (state.editingOptionId !== null) {
    const existingForm = listEl.querySelector(
      `.option-rename-form[data-option-id="${state.editingOptionId}"]`
    );
    const existingInput = existingForm?.querySelector("input");
    if (existingInput) {
      preservedDraft = existingInput.value;
      preservedFocus = document.activeElement === existingInput;
      preservedSelStart = existingInput.selectionStart;
      preservedSelEnd = existingInput.selectionEnd;
    }
  }

  listEl.innerHTML = "";
  if (!list.length) {
    const empty = document.createElement("p");
    empty.className = "option-empty";
    empty.textContent = isShelf
      ? "还没有书架选项，在上方添加一个吧"
      : "还没有主人 / 购买人选项，在上方添加一个吧";
    listEl.appendChild(empty);
    return;
  }

  const fragment = document.createDocumentFragment();
  for (const item of list) {
    const row = document.createElement("div");
    row.className = "option-row";

    if (state.editingOptionId === item.id) {
      const form = document.createElement("form");
      form.className = "option-rename-form";
      form.dataset.optionId = String(item.id);
      form.innerHTML = `
        <input type="text" maxlength="60" value="${escapeHtml(item.name)}" aria-label="重命名选项">
        <button type="submit" class="btn btn-primary btn-sm">保存</button>
        <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-rename">取消</button>
      `;
      const input = form.querySelector("input");
      if (preservedDraft !== null) {
        input.value = preservedDraft;
      }
      const saveBtn = form.querySelector('button[type="submit"]');
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const nextName = input.value.trim();
        if (!nextName) {
          showToast("名称不能为空");
          input.focus();
          return;
        }
        if (nextName === item.name) {
          if (state.editingOptionId === item.id) {
            state.editingOptionId = null;
          }
          renderSettings();
          return;
        }
        saveBtn.disabled = true;
        try {
          await updateOption(item.id, { name: nextName, sync_books: true });
          if (state.editingOptionId === item.id) {
            state.editingOptionId = null;
          }
          showToast(`已重命名为「${nextName}」并同步相关书目`);
          await Promise.all([refreshOptions(), refreshBooks(), refreshUnresolved()]);
        } catch (err) {
          showToast(`重命名失败：${err.message}`);
          saveBtn.disabled = false;
        }
      });
      input.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") {
          if (state.editingOptionId === item.id) {
            state.editingOptionId = null;
          }
          renderSettings();
        }
      });
      form.querySelector('[data-action="cancel-rename"]')?.addEventListener("click", () => {
        if (state.editingOptionId === item.id) {
          state.editingOptionId = null;
        }
        renderSettings();
      });
      row.appendChild(form);
      fragment.appendChild(row);
      if (preservedDraft === null) {
        window.setTimeout(() => {
          input.focus();
          input.select();
        }, 0);
      } else if (preservedFocus) {
        window.setTimeout(() => {
          input.focus();
          if (preservedSelStart !== null && preservedSelEnd !== null) {
            input.setSelectionRange(preservedSelStart, preservedSelEnd);
          }
        }, 0);
      }
      continue;
    }

    row.innerHTML = `
      <div class="option-row-main">
        <div class="option-row-title">
          <span>${escapeHtml(item.name)}</span>
          ${item.is_default ? `<span class="badge badge-accent">默认</span>` : ""}
        </div>
        <button type="button" class="option-count-btn" data-action="view-books">${escapeHtml(item.book_count)} 本书</button>
      </div>
      <div class="option-row-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-action="toggle-default">${item.is_default ? "取消默认" : "设为默认"}</button>
        <button type="button" class="btn btn-secondary btn-sm" data-action="rename">重命名</button>
        <button type="button" class="btn btn-danger btn-sm" data-action="delete">删除</button>
      </div>
    `;

    row.querySelector('[data-action="view-books"]')?.addEventListener("click", () => {
      jumpToShelfFilter({
        shelf: isShelf ? item.name : undefined,
        owner: isShelf ? undefined : item.name,
        enterBatch: false,
      });
    });

    row.querySelector('[data-action="toggle-default"]')?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      try {
        await updateOption(item.id, { is_default: !item.is_default });
        showToast(item.is_default ? `已取消默认「${item.name}」` : `已将「${item.name}」设为默认`);
        await refreshOptions();
      } catch (err) {
        showToast(`更新默认值失败：${err.message}`);
        btn.disabled = false;
      }
    });

    row.querySelector('[data-action="rename"]')?.addEventListener("click", () => {
      state.editingOptionId = item.id;
      renderSettings();
    });

    row.querySelector('[data-action="delete"]')?.addEventListener("click", async () => {
      const tip = item.book_count > 0
        ? `确定删除预设选项「${item.name}」吗？已有 ${item.book_count} 本书的记录会保留原值，不会被清空。`
        : `确定删除预设选项「${item.name}」吗？`;
      if (!window.confirm(tip)) return;
      try {
        await deleteOption(item.id);
        showToast(`已删除选项「${item.name}」`);
        await Promise.all([refreshOptions(), refreshBooks()]);
      } catch (err) {
        showToast(`删除失败：${err.message}`);
      }
    });

    fragment.appendChild(row);
  }
  listEl.appendChild(fragment);
}

function renderSettings() {
  const missingShelf = Number(state.managedOptions.unassigned_counts?.shelf || 0);
  const missingOwner = Number(state.managedOptions.unassigned_counts?.owner || 0);
  if (missingShelf > 0 || missingOwner > 0) {
    const parts = [];
    if (missingShelf > 0) parts.push(`<strong>${missingShelf}</strong> 本未设置书架`);
    if (missingOwner > 0) parts.push(`<strong>${missingOwner}</strong> 本未设置主人`);
    els.settingsUnassignedBar.innerHTML = `
      <span>当前有 ${parts.join("，")}，可一键筛选并进入批量修改。</span>
      <div class="unassigned-actions">
        ${missingShelf > 0 ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-fix-missing-shelf">批量补全书架</button>` : ""}
        ${missingOwner > 0 ? `<button type="button" class="btn btn-secondary btn-sm" id="btn-fix-missing-owner">批量补全主人</button>` : ""}
      </div>
    `;
    els.settingsUnassignedBar.classList.remove("is-hidden");
    els.settingsUnassignedBar.querySelector("#btn-fix-missing-shelf")?.addEventListener("click", () => {
      jumpToShelfFilter({ shelf: UNASSIGNED_FILTER, enterBatch: true });
    });
    els.settingsUnassignedBar.querySelector("#btn-fix-missing-owner")?.addEventListener("click", () => {
      jumpToShelfFilter({ owner: UNASSIGNED_FILTER, enterBatch: true });
    });
  } else {
    els.settingsUnassignedBar.classList.add("is-hidden");
    els.settingsUnassignedBar.innerHTML = "";
  }

  renderOptionCategory("shelf");
  renderOptionCategory("owner");
}

async function refreshOptions() {
  const seq = ++state.optionsReqSeq;
  try {
    const data = await listOptions();
    if (seq !== state.optionsReqSeq) return;
    state.managedOptions = {
      shelves: data.shelves || [],
      owners: data.owners || [],
      defaults: data.defaults || { shelf: null, owner: null },
      unassigned_counts: data.unassigned_counts || { shelf: 0, owner: 0 },
    };
    renderScanDefaultsBar();
    syncBatchSelects();
    renderSettings();
    updateBatchUI();
  } catch (err) {
    if (seq === state.optionsReqSeq) {
      showToast(`加载选项配置失败：${err.message}`);
    }
  }
}

function updateOpenLibraryButtons() {
  const loaded = state.olSettings !== null;
  const busy = state.olSettingsSaving || state.olSettingsTesting;
  els.olEnabledInput.disabled = busy || !loaded;
  els.olProxyInput.disabled = busy || !loaded;
  els.btnOlSave.disabled = busy || !loaded;
  els.btnOlTest.disabled = busy || !loaded;
  els.btnOlClearProxy.disabled = busy || !loaded;
  els.btnOlSave.textContent = state.olSettingsSaving ? "保存中…" : "保存设置";
  els.btnOlTest.textContent = state.olSettingsTesting ? "测试中…" : "测试连通";
}

function clearOpenLibraryResult() {
  els.olTestResult.textContent = "";
  els.olTestResult.className = "ol-feedback is-hidden";
}

function showOpenLibraryResult(kind, text) {
  els.olTestResult.textContent = text;
  els.olTestResult.className = `ol-feedback ${kind === "success" ? "inline-success" : "inline-alert"}`;
}

function renderOpenLibrarySettings({ syncInputs = false } = {}) {
  const data = state.olSettings;
  if (!data) {
    els.olStatusBadge.textContent = "加载中";
    els.olStatusBadge.className = "badge badge-muted";
    els.olProvidersHint.textContent = "";
    updateOpenLibraryButtons();
    return;
  }

  if (data.enabled && data.proxy) {
    els.olStatusBadge.textContent = "已启用 · 走代理";
    els.olStatusBadge.className = "badge badge-accent";
  } else if (data.enabled) {
    els.olStatusBadge.textContent = "已启用 · 直连";
    els.olStatusBadge.className = "badge badge-gold";
  } else {
    els.olStatusBadge.textContent = "已关闭";
    els.olStatusBadge.className = "badge badge-muted";
  }

  const labels = (data.active_providers || []).map((name) => SOURCE_LABELS[name] || name);
  els.olProvidersHint.textContent = labels.length
    ? `当前启用数据源：${labels.join(" → ")}`
    : "当前未启用任何外部数据源";

  if (syncInputs) {
    els.olEnabledInput.checked = Boolean(data.enabled);
    els.olProxyInput.value = data.proxy || "";
  }
  updateOpenLibraryButtons();
}

async function refreshOpenLibrarySettings({ forceSync = false } = {}) {
  const seq = ++state.olSettingsReqSeq;
  try {
    const data = await getOpenLibrarySettings();
    if (seq !== state.olSettingsReqSeq) return;
    state.olSettings = data;
    const shouldSync = forceSync || !state.olSettingsDirty;
    renderOpenLibrarySettings({ syncInputs: shouldSync });
  } catch (err) {
    if (seq === state.olSettingsReqSeq) {
      if (state.olSettings === null) {
        els.olStatusBadge.textContent = "加载失败";
        els.olStatusBadge.className = "badge badge-danger";
        updateOpenLibraryButtons();
      }
      showToast(`加载 Open Library 设置失败：${err.message}`);
    }
  }
}

async function saveOpenLibrarySettings() {
  if (!state.olSettings || state.olSettingsSaving || state.olSettingsTesting) return;
  const enabled = els.olEnabledInput.checked;
  const proxy = els.olProxyInput.value.trim();

  state.olSettingsSaving = true;
  updateOpenLibraryButtons();
  try {
    const data = await updateOpenLibrarySettings({ enabled, proxy });
    state.olSettings = data;
    state.olSettingsDirty = false;
    state.olSettingsReqSeq += 1;
    clearOpenLibraryResult();
    renderOpenLibrarySettings({ syncInputs: true });
    showToast("已保存 Open Library 设置");
  } catch (err) {
    showOpenLibraryResult("error", `保存失败：${err.message}`);
  } finally {
    state.olSettingsSaving = false;
    updateOpenLibraryButtons();
  }
}

async function runOpenLibraryTest() {
  if (state.olSettingsSaving || state.olSettingsTesting) return;
  const proxy = els.olProxyInput.value.trim();

  state.olSettingsTesting = true;
  clearOpenLibraryResult();
  updateOpenLibraryButtons();
  try {
    const res = await testOpenLibraryConnection({ proxy });
    showOpenLibraryResult(res.ok ? "success" : "error", res.message);
  } catch (err) {
    showOpenLibraryResult("error", `测试失败：${err.message}`);
  } finally {
    state.olSettingsTesting = false;
    updateOpenLibraryButtons();
  }
}

async function applyBatchUpdate() {
  if (state.batchSubmitting) return;
  const bookIds = [...state.selectedBookIds];
  if (!bookIds.length) {
    showToast("请先勾选要修改的书籍");
    return;
  }

  const shelfChoice = els.batchShelfSelect.value;
  const ownerChoice = els.batchOwnerSelect.value;
  const payload = { book_ids: bookIds };
  if (shelfChoice === BATCH_CLEAR) {
    payload.shelf = null;
  } else if (shelfChoice !== BATCH_KEEP) {
    payload.shelf = shelfChoice;
  }
  if (ownerChoice === BATCH_CLEAR) {
    payload.owner = null;
  } else if (ownerChoice !== BATCH_KEEP) {
    payload.owner = ownerChoice;
  }
  if (!("shelf" in payload) && !("owner" in payload)) {
    showToast("请至少选择要修改的书架或主人");
    return;
  }

  state.batchSubmitting = true;
  updateBatchUI();
  try {
    const res = await batchUpdateBooks(payload);
    state.selectedBookIds.clear();
    state.lastClickedBookIndex = null;
    showToast(`已批量更新 ${res.updated} 本书`);
    await Promise.all([refreshBooks(), refreshOptions(), refreshUnresolved()]);
  } catch (err) {
    showToast(`批量修改失败：${err.message}`);
  } finally {
    state.batchSubmitting = false;
    updateBatchUI();
  }
}

function switchTab(tab) {
  state.activeTab = tab;
  Object.entries(els.tabPanels).forEach(([key, panel]) => {
    panel.classList.toggle("is-active", key === tab);
  });
  els.navButtons.forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.tab === tab);
  });

  if (tab === "shelf") {
    if (scanner.running && !scanner.paused) {
      scanner.pause();
    }
    refreshBooks();
    refreshOptions();
  } else if (tab === "pending") {
    if (scanner.running && !scanner.paused) {
      scanner.pause();
    }
    refreshUnresolved();
  } else if (tab === "settings") {
    if (scanner.running && !scanner.paused) {
      scanner.pause();
    }
    refreshOptions();
    refreshOpenLibrarySettings();
  } else if (tab === "scan") {
    if (scanner.running && scanner.paused) {
      if (!hasOpenModal() && !isRetryBusy()) {
        scanner.resume();
      } else {
        state.resumeAfterModal = true;
      }
    }
    lookupQueue.drain();
    renderScanDefaultsBar();
  }
  renderScanQueue(lookupQueue.snapshot());
}

function updateShelves(shelves) {
  state.shelves = shelves || [];
  const currentFilter = state.filterShelf;
  els.shelfFilter.innerHTML = "";

  const allOpt = document.createElement("option");
  allOpt.value = "";
  allOpt.textContent = "全部书架";
  els.shelfFilter.appendChild(allOpt);

  const noneOpt = document.createElement("option");
  noneOpt.value = UNASSIGNED_FILTER;
  noneOpt.textContent = "未设置书架";
  els.shelfFilter.appendChild(noneOpt);

  for (const shelf of state.shelves) {
    const opt = document.createElement("option");
    opt.value = shelf;
    opt.textContent = shelf;
    els.shelfFilter.appendChild(opt);
  }
  const keepFilter = currentFilter === UNASSIGNED_FILTER || state.shelves.includes(currentFilter);
  const filterInvalidated = !keepFilter && Boolean(currentFilter);
  if (filterInvalidated) {
    state.filterShelf = "";
  }
  els.shelfFilter.value = keepFilter ? currentFilter : "";
  return filterInvalidated;
}

function updateOwners(owners) {
  state.owners = owners || [];
  const currentFilter = state.filterOwner;
  els.ownerFilter.innerHTML = "";

  const allOpt = document.createElement("option");
  allOpt.value = "";
  allOpt.textContent = "全部主人";
  els.ownerFilter.appendChild(allOpt);

  const noneOpt = document.createElement("option");
  noneOpt.value = UNASSIGNED_FILTER;
  noneOpt.textContent = "未设置主人";
  els.ownerFilter.appendChild(noneOpt);

  for (const owner of state.owners) {
    const opt = document.createElement("option");
    opt.value = owner;
    opt.textContent = owner;
    els.ownerFilter.appendChild(opt);
  }
  const keepFilter = currentFilter === UNASSIGNED_FILTER || state.owners.includes(currentFilter);
  const filterInvalidated = !keepFilter && Boolean(currentFilter);
  if (filterInvalidated) {
    state.filterOwner = "";
  }
  els.ownerFilter.value = keepFilter ? currentFilter : "";
  return filterInvalidated;
}

function updateTags(tags) {
  state.tags = tags || [];
  const currentTag = state.filterTag;
  els.tagFilter.innerHTML = `<option value="">全部标签</option>`;
  const names = new Set();
  for (const item of state.tags) {
    names.add(item.name);
    const opt = document.createElement("option");
    opt.value = item.name;
    opt.textContent = `${item.name} (${item.count})`;
    els.tagFilter.appendChild(opt);
  }
  if (currentTag && !names.has(currentTag)) {
    const opt = document.createElement("option");
    opt.value = currentTag;
    opt.textContent = currentTag;
    els.tagFilter.appendChild(opt);
  }
  els.tagFilter.value = currentTag;
}

function renderBooks() {
  els.bookGrid.innerHTML = "";
  els.bookGrid.classList.toggle("is-batch-mode", state.batchMode);
  if (!state.books.length) {
    els.shelfEmpty.classList.remove("is-hidden");
    return;
  }
  els.shelfEmpty.classList.add("is-hidden");

  const fragment = document.createDocumentFragment();
  state.books.forEach((book, idx) => {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "book-card";
    card.dataset.bookId = String(book.id);

    const isSelected = state.batchMode && state.selectedBookIds.has(book.id);
    if (isSelected) {
      card.classList.add("is-selected");
    }
    if (state.batchMode) {
      card.setAttribute("aria-pressed", isSelected ? "true" : "false");
    }

    const selectIndicator = state.batchMode
      ? `<span class="book-select-indicator" aria-hidden="true">${isSelected ? "✓" : ""}</span>`
      : "";
    const ratingBadge = book.douban_rating != null
      ? `<span class="badge badge-gold">豆瓣 ${escapeHtml(book.douban_rating.toFixed(1))}</span>`
      : "";
    const shelfBadge = book.shelf
      ? `<span class="badge badge-muted">书架：${escapeHtml(book.shelf)}</span>`
      : "";
    const ownerBadge = book.owner
      ? `<span class="badge badge-owner">主人：${escapeHtml(book.owner)}</span>`
      : "";
    const statusLabel = STATUS_LABELS[book.status] || book.status;
    const sourceLabel = SOURCE_LABELS[book.source] || book.source || "未知";
    const pendingBadge = state.pendingByIsbn.has(book.isbn)
      ? `<span class="badge badge-gold">待补全</span>`
      : "";
    const bookTags = Array.isArray(book.tags) ? book.tags : [];
    const tagBadges = bookTags
      .slice(0, 3)
      .map((t) => `<span class="tag-pill">${escapeHtml(t)}</span>`)
      .join("");
    const extraTagCount = bookTags.length > 3
      ? `<span class="tag-pill">+${bookTags.length - 3}</span>`
      : "";

    card.innerHTML = `
      ${selectIndicator}
      ${renderCoverHtml(book.cover_local_url, book.title)}
      <div class="book-info">
        <p class="book-title">${escapeHtml(book.title)}</p>
        <p class="book-meta">${escapeHtml(book.author || "未知作者")}</p>
        <p class="book-meta">${escapeHtml([book.publisher, book.pub_date].filter(Boolean).join(" · ") || book.isbn)}</p>
        <div class="book-badges">
          <span class="badge badge-accent">${escapeHtml(statusLabel)}</span>
          ${pendingBadge}
          <span class="badge badge-muted">来源：${escapeHtml(sourceLabel)}</span>
          ${ratingBadge}
          ${shelfBadge}
          ${ownerBadge}
          ${tagBadges}
          ${extraTagCount}
        </div>
      </div>
    `;
    card.addEventListener("click", (ev) => {
      if (!state.batchMode) {
        openDetailModal(book);
        return;
      }
      if (state.batchSubmitting) {
        return;
      }
      const shouldSelect = !state.selectedBookIds.has(book.id);
      if (ev.shiftKey && state.lastClickedBookIndex !== null) {
        const start = Math.min(state.lastClickedBookIndex, idx);
        const end = Math.max(state.lastClickedBookIndex, idx);
        for (let i = start; i <= end; i += 1) {
          const targetId = state.books[i].id;
          if (shouldSelect) {
            state.selectedBookIds.add(targetId);
          } else {
            state.selectedBookIds.delete(targetId);
          }
        }
      } else if (shouldSelect) {
        state.selectedBookIds.add(book.id);
      } else {
        state.selectedBookIds.delete(book.id);
      }
      state.lastClickedBookIndex = idx;
      syncBatchCardClasses();
      updateBatchUI();
    });
    fragment.appendChild(card);
  });
  els.bookGrid.appendChild(fragment);
  attachCoverFallbacks(els.bookGrid);
}

async function refreshBooks() {
  const seq = ++state.booksReqSeq;
  try {
    const data = await listBooks({
      q: state.filterQ,
      status: state.filterStatus,
      shelf: state.filterShelf,
      owner: state.filterOwner,
      tag: state.filterTag,
    });
    if (seq !== state.booksReqSeq) return;
    state.books = data.items || [];
    const visibleIds = new Set(state.books.map((book) => book.id));
    for (const selectedId of [...state.selectedBookIds]) {
      if (!visibleIds.has(selectedId)) {
        state.selectedBookIds.delete(selectedId);
      }
    }
    state.lastClickedBookIndex = null;
    const totalAll = data.stats?.total ?? state.books.length;
    els.headerCount.textContent = String(totalAll);
    els.shelfTotal.textContent = String(data.total ?? state.books.length);
    const shelfReset = updateShelves(data.shelves);
    const ownerReset = updateOwners(data.owners);
    updateTags(data.tags);
    if (shelfReset || ownerReset) {
      refreshBooks();
      return;
    }
    renderBooks();
    updateBatchUI();
  } catch (err) {
    if (seq === state.booksReqSeq) {
      showToast(`加载书库失败：${err.message}`);
    }
  }
}

function updatePendingExportLinks() {
  const status = state.pendingFilterStatus || "pending";
  els.btnExportPendingTxt.href = unresolvedExportUrl({ status, format: "txt" });
  els.btnExportPendingJson.href = unresolvedExportUrl({ status, format: "json" });
}

function updatePendingCounts(pendingCount) {
  const count = Number(pendingCount) || 0;
  els.headerPendingCount.textContent = String(count);
  els.mobilePendingCount.textContent = String(count);
  els.mobilePendingCount.classList.toggle("is-hidden", count <= 0);
}

function renderPending() {
  els.pendingList.innerHTML = "";
  updatePendingExportLinks();

  if (!state.unresolvedItems.length) {
    els.pendingEmpty.classList.remove("is-hidden");
    return;
  }
  els.pendingEmpty.classList.add("is-hidden");

  const fragment = document.createDocumentFragment();
  for (const item of state.unresolvedItems) {
    const card = document.createElement("article");
    card.className = "pending-card";

    const displayTitle = item.title || item.book_title || "未填书名";
    const statusBadge = item.status === "resolved"
      ? `<span class="badge badge-accent">已解决</span>`
      : `<span class="badge badge-gold">待补全</span>`;
    const linkedBadge = item.book_id
      ? `<span class="badge badge-accent">已入库</span>`
      : `<span class="badge badge-muted">仅记录</span>`;
    const attemptBadge = `<span class="badge badge-muted">已尝试 ${escapeHtml(item.attempts || 1)} 次</span>`;

    const isbnParts = [`ISBN-13: ${item.isbn}`];
    if (item.isbn10) isbnParts.push(`ISBN-10: ${item.isbn10}`);
    if (item.raw_isbn && item.raw_isbn !== item.isbn && item.raw_isbn !== item.isbn10) {
      isbnParts.push(`原始输入: ${item.raw_isbn}`);
    }

    const metaParts = [];
    if (item.shelf) metaParts.push(`书架：${item.shelf}`);
    if (item.owner) metaParts.push(`主人：${item.owner}`);
    if (item.note) metaParts.push(`备注：${item.note}`);
    if (item.last_tried_at) metaParts.push(`最近查询：${formatDateTime(item.last_tried_at)}`);

    const reasonText = item.provider_errors?.length
      ? item.provider_errors.join("；")
      : "所有数据源均未查到该书目";

    const isRetryingThis = state.inFlightRetryIds.has(item.id);
    card.innerHTML = `
      <div class="pending-card-head">
        <p class="pending-title">${escapeHtml(displayTitle)}</p>
        <div class="book-badges">
          ${statusBadge}
          ${linkedBadge}
          ${attemptBadge}
        </div>
      </div>
      <p class="pending-isbn-line">${escapeHtml(isbnParts.join(" · "))}</p>
      ${metaParts.length ? `<p class="pending-meta-line">${escapeHtml(metaParts.join(" · "))}</p>` : ""}
      <p class="pending-reason">${escapeHtml(reasonText)}</p>
      <div class="pending-actions">
        <button type="button" class="btn btn-primary" data-action="retry"${isRetryingThis ? " disabled" : ""}>${isRetryingThis ? "查询中…" : "重新查询"}</button>
        <button type="button" class="btn btn-secondary" data-action="edit">编辑 / 补书名</button>
        ${item.book_id ? `<button type="button" class="btn btn-secondary" data-action="view-book">查看书目</button>` : ""}
        <button type="button" class="btn btn-ghost" data-action="toggle-status">${item.status === "resolved" ? "重新打开" : "标记已解决"}</button>
        <button type="button" class="btn btn-danger" data-action="delete">删除</button>
      </div>
    `;

    card.querySelector('[data-action="retry"]')?.addEventListener("click", (ev) => {
      triggerRetryForItem(item, ev.currentTarget);
    });
    card.querySelector('[data-action="edit"]')?.addEventListener("click", () => {
      openUnresolvedModal({ mode: "edit", item });
    });
    card.querySelector('[data-action="view-book"]')?.addEventListener("click", async () => {
      if (!item.book_id) return;
      try {
        const book = await getBook(item.book_id);
        openDetailModal(book);
      } catch (err) {
        showToast(`打开书目失败：${err.message}`);
      }
    });
    card.querySelector('[data-action="toggle-status"]')?.addEventListener("click", async () => {
      const nextStatus = item.status === "resolved" ? "pending" : "resolved";
      try {
        await updateUnresolved(item.id, { status: nextStatus });
        showToast(nextStatus === "resolved" ? "已标记为已解决" : "已重新打开");
        refreshUnresolved();
      } catch (err) {
        showToast(`更新失败：${err.message}`);
      }
    });
    card.querySelector('[data-action="delete"]')?.addEventListener("click", async () => {
      const tip = item.book_id
        ? `确定删除 ${item.isbn} 的待补全记录吗？（书库中已关联的书目会保留）`
        : `确定删除 ${item.isbn} 的待补全记录吗？`;
      if (!window.confirm(tip)) return;
      try {
        await deleteUnresolved(item.id);
        showToast("已删除记录");
        refreshUnresolved();
      } catch (err) {
        showToast(`删除失败：${err.message}`);
      }
    });

    fragment.appendChild(card);
  }

  els.pendingList.appendChild(fragment);
}

async function refreshUnresolved() {
  const seq = ++state.unresolvedReqSeq;
  try {
    const needSeparateMap = state.pendingFilterStatus !== "pending" || Boolean(state.pendingFilterQ.trim());
    const [data, pendingAllData] = await Promise.all([
      listUnresolved({
        status: state.pendingFilterStatus,
        q: state.pendingFilterQ,
      }),
      needSeparateMap
        ? listUnresolved({ status: "pending", q: "" })
        : Promise.resolve(null),
    ]);

    if (seq !== state.unresolvedReqSeq) {
      return;
    }

    state.unresolvedItems = data.items || [];
    els.pendingTotal.textContent = String(data.total ?? state.unresolvedItems.length);
    updatePendingCounts(data.stats?.pending ?? 0);

    const mapSource = pendingAllData ? (pendingAllData.items || []) : state.unresolvedItems;
    const nextMap = new Map();
    for (const item of mapSource) {
      if (item.status === "pending") {
        nextMap.set(item.isbn, item);
      }
    }
    state.pendingByIsbn = nextMap;

    renderPending();
    renderBooks();
  } catch (err) {
    if (seq === state.unresolvedReqSeq) {
      showToast(`加载待补全列表失败：${err.message}`);
    }
  }
}

async function copyAllPendingIsbns() {
  const uniqueIsbns = [...new Set(state.unresolvedItems.map((item) => item.isbn).filter(Boolean))];
  if (!uniqueIsbns.length) {
    showToast("当前列表没有可复制的 ISBN");
    return;
  }
  const text = uniqueIsbns.join("\n");
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      document.body.appendChild(ta);
      try {
        ta.select();
        const copied = document.execCommand("copy");
        if (!copied) {
          throw new Error("浏览器拒绝复制");
        }
      } finally {
        document.body.removeChild(ta);
      }
    }
    showToast(`已复制 ${uniqueIsbns.length} 个 ISBN`);
  } catch (err) {
    showToast(`复制失败：${err.message}`);
  }
}

async function triggerRetryForItem(item, triggerBtn = null) {
  if (!item) return;
  if (state.inFlightRetryIds.size > 0) {
    if (!state.inFlightRetryIds.has(item.id)) {
      showToast("正在重新查询其他记录，请稍候");
    }
    return;
  }
  state.inFlightRetryIds.add(item.id);
  if (triggerBtn) triggerBtn.disabled = true;
  renderPending();
  try {
    const res = await retryUnresolved(item.id);
    await refreshUnresolved();
    if (res.found && res.metadata) {
      if (hasOpenModal()) {
        showToast(`已查到《${res.metadata.title}》，关闭当前弹层后可重新查询回填`);
      } else {
        openConfirmModal(res.metadata, {
          enrichItem: res.item,
          existingBook: res.existing_book || null,
        });
      }
    } else {
      const errTip = res.provider_errors?.length ? `（${res.provider_errors.join("；")}）` : "";
      showToast(`仍未查到该书信息${errTip}`);
    }
  } catch (err) {
    showToast(`重新查询失败：${err.message}`);
  } finally {
    state.inFlightRetryIds.delete(item.id);
    if (triggerBtn) triggerBtn.disabled = false;
    renderPending();
    scheduleResumeAndDrain();
  }
}

function renderRecentCard({ badge, badgeClass = "badge-accent", title, subtitle, book = null, actionLabel = "", onAction = null }) {
  const sourceSuffix = book
    ? ` · 来源：${SOURCE_LABELS[book.source] || book.source || "未知"}`
    : "";
  const buttonHtml = book
    ? `<button type="button" class="btn btn-secondary" id="btn-recent-action">查看详情</button>`
    : (actionLabel && onAction
      ? `<button type="button" class="btn btn-secondary" id="btn-recent-action">${escapeHtml(actionLabel)}</button>`
      : "");
  els.scanRecentCard.innerHTML = `
    <div class="recent-meta">
      <p class="recent-title"><span class="badge ${escapeHtml(badgeClass)}">${escapeHtml(badge)}</span> ${escapeHtml(title)}</p>
      <p class="recent-sub">${escapeHtml(`${subtitle}${sourceSuffix}`)}</p>
    </div>
    ${buttonHtml}
  `;
  els.scanRecentCard.classList.remove("is-hidden");
  const btn = document.getElementById("btn-recent-action");
  if (book && btn) {
    btn.addEventListener("click", () => openDetailModal(book));
  } else if (actionLabel && onAction && btn) {
    btn.addEventListener("click", onAction);
  }
}

function setUnresolvedActionsDisabled(disabled) {
  els.btnUnresolvedSaveBook.disabled = disabled;
  els.btnUnresolvedRecordOnly.disabled = disabled;
  els.btnUnresolvedFullManual.disabled = disabled;
}

async function openFreshUnresolvedAction({
  isbn,
  isbn10 = null,
  rawIsbn = "",
  providerErrors = [],
} = {}) {
  const seq = ++state.freshActionSeq;
  try {
    const data = await listUnresolved({ status: "all", q: isbn });
    if (seq !== state.freshActionSeq || hasOpenModal()) {
      return;
    }
    const fresh = (data.items || []).find((entry) => entry.isbn === isbn) || null;
    if (fresh && fresh.status === "resolved" && fresh.book_id) {
      try {
        const book = await getBook(fresh.book_id);
        if (seq !== state.freshActionSeq || hasOpenModal()) {
          return;
        }
        openDetailModal(book);
        return;
      } catch (bookErr) {
        if (seq !== state.freshActionSeq || hasOpenModal()) {
          return;
        }
        if (bookErr.status === 404) {
          openUnresolvedModal({ mode: "edit", item: { ...fresh, book_id: null } });
          return;
        }
        showToast(`打开书目失败：${bookErr.message}`);
        return;
      }
    }
    if (fresh) {
      openUnresolvedModal({ mode: "edit", item: fresh });
      return;
    }
    openUnresolvedModal({
      mode: "create",
      isbn,
      isbn10,
      rawIsbn,
      providerErrors,
    });
  } catch (err) {
    if (seq === state.freshActionSeq) {
      showToast(`读取最新记录失败：${err.message}`);
    }
  }
}

function openUnresolvedModal({
  mode = "create",
  isbn = "",
  isbn10 = null,
  rawIsbn = "",
  providerErrors = [],
  existing = null,
  item = null,
} = {}) {
  const target = item || existing;
  const resolvedIsbn = item?.isbn || isbn;
  const resolvedIsbn10 = item?.isbn10 ?? isbn10 ?? isbn13ToIsbn10(resolvedIsbn);
  const resolvedRaw = item?.raw_isbn || rawIsbn || existing?.raw_isbn || resolvedIsbn;
  const errors = item ? (item.provider_errors || []) : (providerErrors || []);

  state.unresolvedContext = {
    mode,
    isbn: resolvedIsbn,
    isbn10: resolvedIsbn10,
    rawIsbn: resolvedRaw,
    providerErrors: errors,
    item: item || existing || null,
  };

  els.unresolvedError.classList.add("is-hidden");
  els.unresolvedError.textContent = "";

  const isEdit = mode === "edit" && Boolean(item);
  els.unresolvedModalTitle.textContent = isEdit ? "编辑待补全记录" : "未查到书目 · 兜底记录";
  els.btnUnresolvedSaveBook.textContent = isEdit
    ? (item.book_id ? "保存并同步到书库" : "带书名入库")
    : "带书名入库并记入待补全";
  els.btnUnresolvedRecordOnly.textContent = isEdit ? "仅保存记录" : "仅记下 ISBN，稍后处理";
  els.btnUnresolvedFullManual.classList.toggle("is-hidden", isEdit && Boolean(item?.book_id));

  const isbnLines = [`<p class="pending-isbn-line">ISBN-13：${escapeHtml(resolvedIsbn)}</p>`];
  if (resolvedIsbn10) {
    isbnLines.push(`<p class="pending-isbn-line">ISBN-10：${escapeHtml(resolvedIsbn10)}</p>`);
  }
  if (resolvedRaw && resolvedRaw !== resolvedIsbn && resolvedRaw !== resolvedIsbn10) {
    isbnLines.push(`<p class="pending-isbn-line">原始输入：${escapeHtml(resolvedRaw)}</p>`);
  }
  const reasonText = errors.length
    ? `查询原因：${errors.join("；")}`
    : "所有数据源均未查到该书目";
  isbnLines.push(`<p class="pending-reason">${escapeHtml(reasonText)}</p>`);
  els.unresolvedSummary.innerHTML = isbnLines.join("");

  els.unresolvedTitle.value = target?.title || target?.book_title || "";
  populateOptionSelect(els.unresolvedShelf, getOptionItems("shelf"), {
    currentValue: isEdit ? (target?.shelf || "") : (target?.shelf || getDefaultShelf()),
  });
  populateOptionSelect(els.unresolvedOwner, getOptionItems("owner"), {
    currentValue: isEdit ? (target?.owner || "") : (target?.owner || getDefaultOwner()),
  });
  els.unresolvedNote.value = target?.note || "";
  setUnresolvedActionsDisabled(false);

  openModal(els.unresolvedModal);
  window.setTimeout(() => {
    els.unresolvedTitle.focus();
  }, 50);
}

function openConfirmModal(metadata, { enrichItem = null, existingBook = null } = {}) {
  state.pendingMetadata = metadata;
  state.pendingEnrichItem = enrichItem;
  state.pendingEnrichBook = existingBook;
  els.btnConfirmSave.disabled = false;
  els.btnConfirmEdit.disabled = false;

  const isEnrich = Boolean(enrichItem);
  els.confirmTitle.textContent = isEnrich ? "查到书目 · 确认回填补全" : "确认加入书库";
  els.btnConfirmSave.textContent = isEnrich ? "回填补全并标记已解决" : "加入书库";
  els.btnConfirmEdit.classList.toggle("is-hidden", isEnrich);

  const coverSrc = metadata.cover_url ? coverProxyUrl(metadata.cover_url) : null;
  const sourceLabel = SOURCE_LABELS[metadata.source] || metadata.source;
  const ratingHtml = metadata.douban_rating != null
    ? `<span class="badge badge-gold">豆瓣 ${escapeHtml(metadata.douban_rating.toFixed(1))}</span>`
    : "";

  els.confirmBody.innerHTML = `
    ${renderCoverHtml(coverSrc, metadata.title, "book-cover-lg")}
    <div class="confirm-meta">
      <h3>${escapeHtml(metadata.title)}</h3>
      ${metadata.subtitle ? `<p class="meta-line">${escapeHtml(metadata.subtitle)}</p>` : ""}
      <p class="meta-line">作者：${escapeHtml(metadata.author || "未知")}</p>
      ${metadata.translator ? `<p class="meta-line">译者：${escapeHtml(metadata.translator)}</p>` : ""}
      <p class="meta-line">出版：${escapeHtml([metadata.publisher, metadata.pub_date].filter(Boolean).join(" · ") || "未知")}</p>
      <p class="meta-line">ISBN：${escapeHtml(metadata.isbn)}</p>
      <div class="book-badges">
        <span class="badge badge-muted">来源：${escapeHtml(sourceLabel)}</span>
        ${ratingHtml}
      </div>
    </div>
  `;
  attachCoverFallbacks(els.confirmBody);
  els.confirmStatus.value = isEnrich ? (existingBook?.status || "unread") : "unread";
  const initialShelf = isEnrich
    ? (existingBook ? (existingBook.shelf || enrichItem.shelf || "") : (enrichItem.shelf || getDefaultShelf()))
    : getDefaultShelf();
  const initialOwner = isEnrich
    ? (existingBook ? (existingBook.owner || enrichItem.owner || "") : (enrichItem.owner || getDefaultOwner()))
    : getDefaultOwner();
  populateOptionSelect(els.confirmShelf, getOptionItems("shelf"), { currentValue: initialShelf || "" });
  populateOptionSelect(els.confirmOwner, getOptionItems("owner"), { currentValue: initialOwner || "" });
  if (isEnrich) {
    els.confirmTags.value = formatTagsInput(mergeTags(existingBook?.tags, metadata.tags));
  } else {
    els.confirmTags.value = formatTagsInput(metadata.tags);
  }
  openModal(els.confirmModal);
}

function openEntryModal({
  book = null,
  metadata = null,
  prefillIsbn = "",
  prefillShelf = undefined,
  prefillOwner = undefined,
  prefillNote = "",
} = {}) {
  state.editingBook = book;
  state.entryExtraFields = null;
  els.entryError.classList.add("is-hidden");
  els.entryError.textContent = "";

  if (book) {
    els.entryTitle.textContent = "编辑书籍信息";
    els.entryIsbn.value = book.isbn;
    els.entryIsbn.disabled = true;
    els.entryBookTitle.value = book.title || "";
    els.entryAuthor.value = book.author || "";
    els.entryTranslator.value = book.translator || "";
    els.entryPublisher.value = book.publisher || "";
    els.entryPubDate.value = book.pub_date || "";
    els.entryStatus.value = book.status || "unread";
    populateOptionSelect(els.entryShelf, getOptionItems("shelf"), { currentValue: book.shelf || "" });
    populateOptionSelect(els.entryOwner, getOptionItems("owner"), { currentValue: book.owner || "" });
    els.entryTags.value = formatTagsInput(book.tags);
    els.entryNote.value = book.note || "";
  } else {
    els.entryTitle.textContent = metadata ? "编辑后加入书库" : "手动录入书籍";
    els.entryIsbn.disabled = false;
    els.entryIsbn.value = metadata?.isbn || prefillIsbn || "";
    els.entryBookTitle.value = metadata?.title || "";
    els.entryAuthor.value = metadata?.author || "";
    els.entryTranslator.value = metadata?.translator || "";
    els.entryPublisher.value = metadata?.publisher || "";
    els.entryPubDate.value = metadata?.pub_date || "";
    els.entryStatus.value = metadata ? (els.confirmStatus.value || "unread") : "unread";
    const shelfVal = prefillShelf !== undefined ? prefillShelf : getDefaultShelf();
    const ownerVal = prefillOwner !== undefined ? prefillOwner : getDefaultOwner();
    populateOptionSelect(els.entryShelf, getOptionItems("shelf"), { currentValue: shelfVal || "" });
    populateOptionSelect(els.entryOwner, getOptionItems("owner"), { currentValue: ownerVal || "" });
    els.entryTags.value = formatTagsInput(metadata?.tags);
    els.entryNote.value = prefillNote || "";
    if (metadata) {
      state.entryExtraFields = {
        subtitle: metadata.subtitle,
        pages: metadata.pages,
        price: metadata.price,
        description: metadata.description,
        douban_rating: metadata.douban_rating,
        douban_url: metadata.douban_url,
        cover_url: metadata.cover_url,
        source: metadata.source || "manual",
      };
    }
  }
  openModal(els.entryModal);
}

function renderDetailHeaderBadges(book) {
  const container = document.getElementById("detail-header-badges");
  if (!container) return;
  const ratingHtml = book.douban_rating != null
    ? `<span class="badge badge-gold">豆瓣 ${escapeHtml(book.douban_rating.toFixed(1))}</span>`
    : "";
  const sourceLabel = SOURCE_LABELS[book.source] || book.source;
  container.innerHTML = `
    <span class="badge badge-muted">来源：${escapeHtml(sourceLabel)}</span>
    ${ratingHtml}
    ${book.shelf ? `<span class="badge badge-accent">书架：${escapeHtml(book.shelf)}</span>` : ""}
    ${book.owner ? `<span class="badge badge-owner">主人：${escapeHtml(book.owner)}</span>` : ""}
  `;
}

function openDetailModal(book) {
  const sessionSeq = ++state.detailSessionSeq;
  state.detailBook = book;
  const isSameDetail = () =>
    state.detailSessionSeq === sessionSeq && state.detailBook?.id === book.id;

  els.detailBody.innerHTML = `
    <div class="detail-top">
      ${renderCoverHtml(book.cover_local_url, book.title, "book-cover-lg")}
      <div class="detail-meta">
        <h3>${escapeHtml(book.title)}</h3>
        ${book.subtitle ? `<p class="meta-line">${escapeHtml(book.subtitle)}</p>` : ""}
        <p class="meta-line">作者：${escapeHtml(book.author || "未知")}</p>
        ${book.translator ? `<p class="meta-line">译者：${escapeHtml(book.translator)}</p>` : ""}
        <p class="meta-line">出版：${escapeHtml([book.publisher, book.pub_date].filter(Boolean).join(" · ") || "未知")}</p>
        <p class="meta-line">ISBN：${escapeHtml(book.isbn)}</p>
        ${book.pages || book.price ? `<p class="meta-line">${escapeHtml([book.pages ? `${book.pages}页` : "", book.price || ""].filter(Boolean).join(" · "))}</p>` : ""}
        <div class="book-badges" id="detail-header-badges"></div>
      </div>
    </div>

    <div class="detail-quick-row">
      <label class="field">
        <span>阅读状态</span>
        <select id="detail-status-select">
          ${Object.entries(STATUS_LABELS)
            .map(([val, label]) => `<option value="${val}"${book.status === val ? " selected" : ""}>${label}</option>`)
            .join("")}
        </select>
      </label>
      <label class="field">
        <span>书架位置</span>
        <select id="detail-shelf-select"></select>
      </label>
      <label class="field">
        <span>主人 / 购买人</span>
        <select id="detail-owner-select"></select>
      </label>
    </div>

    ${book.tags?.length ? `<div class="detail-section"><strong>标签</strong><div class="detail-tags">${book.tags.map((t) => `<button type="button" class="tag-pill tag-pill-btn" data-filter-tag="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join("")}</div></div>` : ""}
    ${book.note ? `<div class="detail-section"><strong>备注</strong><p>${escapeHtml(book.note)}</p></div>` : ""}
    ${book.description ? `<div class="detail-section"><strong>简介</strong><p>${escapeHtml(book.description)}</p></div>` : ""}
  `;
  attachCoverFallbacks(els.detailBody);
  renderDetailHeaderBadges(book);

  els.detailBody.querySelectorAll("[data-filter-tag]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tag = btn.dataset.filterTag || "";
      state.filterTag = tag;
      els.tagFilter.value = tag;
      closeModal(els.detailModal);
      if (state.activeTab === "shelf") {
        refreshBooks();
      } else {
        switchTab("shelf");
      }
    });
  });

  const doubanHref = safeHttpUrl(book.douban_url);
  if (doubanHref) {
    els.btnDetailDouban.href = doubanHref;
    els.btnDetailDouban.classList.remove("is-hidden");
  } else {
    els.btnDetailDouban.classList.add("is-hidden");
  }

  const pendingItem = state.pendingByIsbn.get(book.isbn) || null;
  els.btnDetailRetry.classList.toggle("is-hidden", !pendingItem);

  const statusSelect = document.getElementById("detail-status-select");
  statusSelect?.addEventListener("change", async () => {
    try {
      const updated = await updateBook(book.id, { status: statusSelect.value });
      if (!isSameDetail()) return;
      state.detailBook = { ...state.detailBook, status: updated.status, updated_at: updated.updated_at };
      showToast("状态已更新");
      refreshBooks();
    } catch (err) {
      if (!isSameDetail()) return;
      showToast(`更新失败：${err.message}`);
      statusSelect.value = state.detailBook?.status || book.status;
    }
  });

  const shelfSelect = document.getElementById("detail-shelf-select");
  populateOptionSelect(shelfSelect, getOptionItems("shelf"), { currentValue: book.shelf || "" });
  shelfSelect?.addEventListener("change", async () => {
    try {
      const updated = await updateBook(book.id, { shelf: shelfSelect.value || null });
      if (!isSameDetail()) return;
      state.detailBook = { ...state.detailBook, shelf: updated.shelf, updated_at: updated.updated_at };
      renderDetailHeaderBadges(state.detailBook);
      showToast("书架位置已更新");
      refreshBooks();
      refreshOptions();
      refreshUnresolved();
    } catch (err) {
      if (!isSameDetail()) return;
      showToast(`更新失败：${err.message}`);
      shelfSelect.value = state.detailBook?.shelf || "";
    }
  });

  const ownerSelect = document.getElementById("detail-owner-select");
  populateOptionSelect(ownerSelect, getOptionItems("owner"), { currentValue: book.owner || "" });
  ownerSelect?.addEventListener("change", async () => {
    try {
      const updated = await updateBook(book.id, { owner: ownerSelect.value || null });
      if (!isSameDetail()) return;
      state.detailBook = { ...state.detailBook, owner: updated.owner, updated_at: updated.updated_at };
      renderDetailHeaderBadges(state.detailBook);
      showToast("主人已更新");
      refreshBooks();
      refreshOptions();
      refreshUnresolved();
    } catch (err) {
      if (!isSameDetail()) return;
      showToast(`更新失败：${err.message}`);
      ownerSelect.value = state.detailBook?.owner || "";
    }
  });

  openModal(els.detailModal);
}

async function saveMetadataToLibrary(metadata, status, shelf, owner, tags) {
  const payload = {
    isbn: metadata.isbn,
    title: metadata.title,
    subtitle: metadata.subtitle,
    author: metadata.author,
    translator: metadata.translator,
    publisher: metadata.publisher,
    pub_date: metadata.pub_date,
    pages: metadata.pages,
    price: metadata.price,
    description: metadata.description,
    douban_rating: metadata.douban_rating,
    douban_url: metadata.douban_url,
    cover_url: metadata.cover_url,
    source: metadata.source || "manual",
    status,
    tags: tags ?? metadata.tags ?? [],
  };
  if (shelf !== undefined) {
    payload.shelf = shelf || null;
  }
  if (owner !== undefined) {
    payload.owner = owner || null;
  }
  return createBook(payload);
}

const lookupQueue = new LookupQueue({
  canProcess: () =>
    !hasOpenModal() &&
    !isRetryBusy() &&
    (state.activeTab === "scan" || els.toggleContinuous.checked),
  processItem: (item) => processLookupItem(item),
  onChange: (snapshot) => renderScanQueue(snapshot),
  onError: (err, item) => {
    showToast(`查询失败（${item.isbn}）：${err.message}`);
    setScanStatus(`查询失败：${err.message}`);
  },
});

function renderScanQueue({ active, waiting }) {
  if (!active && !waiting.length) {
    els.scanQueueBar.classList.add("is-hidden");
    els.scanQueueBar.innerHTML = "";
    return;
  }

  const headLeft = active
    ? `<span class="badge badge-accent">查询中</span><span class="queue-isbn">ISBN ${escapeHtml(active.isbn)}</span>`
    : `<span class="badge badge-gold">等待确认</span><span>${hasOpenModal() ? "当前弹层关闭后继续处理" : "返回扫码页或开启连扫后继续处理"}</span>`;

  const waitingBadge = waiting.length
    ? `<span class="badge badge-muted">排队 ${escapeHtml(waiting.length)} 本</span>`
    : "";

  const clearBtn = waiting.length
    ? `<button type="button" class="btn btn-ghost" id="btn-clear-queue">清空排队</button>`
    : "";

  const chipsHtml = waiting.length
    ? `<div class="queue-chips">${waiting
        .map(
          (item) =>
            `<span class="queue-chip"><span>${escapeHtml(item.isbn)}</span><button type="button" class="queue-chip-remove" data-remove-isbn="${escapeHtml(item.isbn)}" aria-label="移除 ${escapeHtml(item.isbn)}">&times;</button></span>`
        )
        .join("")}</div>`
    : "";

  els.scanQueueBar.innerHTML = `
    <div class="queue-bar-head">
      <div class="queue-bar-title">${headLeft}${waitingBadge}</div>
      ${clearBtn}
    </div>
    ${chipsHtml}
  `;
  els.scanQueueBar.classList.remove("is-hidden");

  els.scanQueueBar.querySelector("#btn-clear-queue")?.addEventListener("click", () => {
    const cleared = lookupQueue.clearWaiting();
    if (cleared > 0) {
      showToast(`已清空 ${cleared} 本排队记录`);
    }
  });

  els.scanQueueBar.querySelectorAll("[data-remove-isbn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetIsbn = btn.dataset.removeIsbn || "";
      if (targetIsbn && lookupQueue.remove(targetIsbn)) {
        showToast(`已移除排队：${targetIsbn}`);
      }
    });
  });
}

function enqueueLookup(rawIsbn, { fromScanner = false } = {}) {
  const rawInput = String(rawIsbn || "").trim();
  let isbn;
  try {
    isbn = canonicalizeIsbn(rawInput);
  } catch (err) {
    setScanStatus(err.message);
    return false;
  }

  setScanStatus("");
  if (!fromScanner) {
    els.isbnInput.value = "";
  }

  const res = lookupQueue.enqueue({ isbn, rawIsbn: rawInput, fromScanner });
  if (!res.accepted) {
    if (!fromScanner) {
      showToast(`ISBN ${isbn} 已在查询队列中`);
    }
    return false;
  }
  if (res.queued) {
    showToast(`已加入查询队列：${isbn}（排队 ${res.waitingCount} 本）`);
  }
  return true;
}

async function processLookupItem(item) {
  const { isbn, rawIsbn } = item;
  setScanStatus(`正在查询 ISBN ${isbn}…`);

  try {
    let res;
    if (item.prefetchedResult) {
      res = item.prefetchedResult;
      const listed = await listBooks({ q: isbn });
      const existingBook = (listed.items || []).find((book) => book.isbn === isbn) || null;
      if (existingBook) {
        res = { status: "already_exists", isbn, book: existingBook };
      } else if (res.status === "not_found") {
        const unresData = await listUnresolved({ status: "all", q: isbn });
        const freshUnres = (unresData.items || []).find((entry) => entry.isbn === isbn) || null;
        res = { ...res, unresolved: freshUnres };
      }
    } else {
      res = await lookupIsbn(isbn);
    }
    setScanStatus("");

    if (!els.toggleContinuous.checked && !lookupQueue.canProcess()) {
      if (res.status === "already_exists") {
        lookupQueue.requeueFront({ isbn, rawIsbn, fromScanner: item.fromScanner });
      } else {
        lookupQueue.requeueFront({ ...item, prefetchedResult: res });
      }
      const deferMsg = res.status === "not_found"
        ? `${isbn} 未查到，关闭当前弹层或返回扫码页后打开兜底记录`
        : `已查到 ${isbn}，关闭当前弹层或返回扫码页后展示`;
      showToast(deferMsg);
      return;
    }

    if (res.status === "already_exists" && res.book) {
      showToast("这本书已在你的图书馆");
      renderRecentCard({
        badge: "已在书库",
        title: res.book.title,
        subtitle: res.book.author || res.book.isbn,
        book: res.book,
      });
      if (!els.toggleContinuous.checked) {
        openDetailModal(res.book);
      }
      return;
    }

    if (res.status === "fetched" && res.metadata) {
      if (els.toggleContinuous.checked) {
        try {
          const saved = await saveMetadataToLibrary(
            res.metadata,
            els.confirmStatus.value || "unread",
            undefined,
            undefined,
            res.metadata.tags || []
          );
          showToast(`已入库：${saved.title}`);
          renderRecentCard({
            badge: "已入库",
            title: saved.title,
            subtitle: saved.author || saved.isbn,
            book: saved,
          });
          refreshBooks();
          refreshOptions();
          refreshUnresolved();
        } catch (saveErr) {
          if (saveErr.status === 409 && saveErr.data?.existing_book) {
            showToast("这本书已在你的图书馆");
          } else {
            showToast(`入库失败：${saveErr.message}`);
          }
        }
        return;
      }
      openConfirmModal(res.metadata);
      return;
    }

    const errTip = res.provider_errors?.length ? `（${res.provider_errors.join("；")}）` : "";
    const resolvedIsbn10 = res.isbn10 || isbn13ToIsbn10(res.isbn);
    if (els.toggleContinuous.checked) {
      try {
        const recorded = await recordUnresolved({
          isbn: res.isbn,
          raw_isbn: rawIsbn,
          provider_errors: res.provider_errors || [],
          add_to_library: false,
        });
        if (recorded.item?.status === "resolved" && recorded.book) {
          showToast(`该书已在书库中：${recorded.book.title}`);
          renderRecentCard({
            badge: "已在书库",
            badgeClass: "badge-accent",
            title: recorded.book.title,
            subtitle: recorded.book.author || recorded.book.isbn,
            book: recorded.book,
          });
        } else {
          showToast("未查到该书，已记入「待补全」");
          renderRecentCard({
            badge: "待补全",
            badgeClass: "badge-gold",
            title: recorded.item?.title || `ISBN ${res.isbn}`,
            subtitle: errTip || "已自动记入待补全列表，可点击右侧补填书名",
            actionLabel: "补填书名",
            onAction: () => {
              openFreshUnresolvedAction({
                isbn: res.isbn,
                isbn10: resolvedIsbn10,
                rawIsbn,
                providerErrors: res.provider_errors || [],
              });
            },
          });
        }
        refreshUnresolved();
      } catch (recordErr) {
        showToast(`未查到该书，且记录失败：${recordErr.message}`);
      }
      return;
    }

    showToast(`未查到该书信息${errTip}，已打开兜底记录`);
    renderRecentCard({
      badge: "未找到",
      badgeClass: "badge-gold",
      title: `ISBN ${res.isbn}`,
      subtitle: errTip || "可输入书名快速入库，或仅记下 ISBN 稍后处理",
      actionLabel: "兜底记录",
      onAction: () => {
        openFreshUnresolvedAction({
          isbn: res.isbn,
          isbn10: resolvedIsbn10,
          rawIsbn,
          providerErrors: res.provider_errors || [],
        });
      },
    });
    openUnresolvedModal({
      mode: "create",
      isbn: res.isbn,
      isbn10: resolvedIsbn10,
      rawIsbn,
      providerErrors: res.provider_errors || [],
      existing: res.unresolved || null,
    });
  } catch (err) {
    showToast(`查询失败（${isbn}）：${err.message}`);
    setScanStatus(`查询失败：${err.message}`);
  }
}

function bindEvents() {
  els.navButtons.forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  els.btnEmptyGoScan.addEventListener("click", () => switchTab("scan"));

  document.querySelectorAll("[data-close-modal]").forEach((el) => {
    el.addEventListener("click", () => {
      const target = document.getElementById(el.dataset.closeModal);
      if (target) closeModal(target);
    });
  });

  els.btnToggleScan.addEventListener("click", async () => {
    setScannerError("");
    if (scanner.running) {
      state.resumeAfterModal = false;
      await scanner.stop();
    } else {
      await scanner.start();
    }
  });

  els.btnToggleTorch.addEventListener("click", () => scanner.toggleTorch());

  els.manualIsbnForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const val = els.isbnInput.value.trim();
    if (!val) {
      els.isbnInput.focus();
      return;
    }
    enqueueLookup(val, { fromScanner: false });
  });

  els.toggleContinuous.addEventListener("change", () => {
    lookupQueue.drain();
    renderScanQueue(lookupQueue.snapshot());
  });

  els.btnOpenManual.addEventListener("click", () => {
    openEntryModal({ prefillIsbn: els.isbnInput.value.trim() });
  });

  els.btnConfirmSave.addEventListener("click", async () => {
    const metadata = state.pendingMetadata;
    if (!metadata) return;
    const enrichItem = state.pendingEnrichItem;
    const existingBook = state.pendingEnrichBook;
    els.btnConfirmSave.disabled = true;
    els.btnConfirmEdit.disabled = true;
    const isStillCurrent = () =>
      state.pendingMetadata === metadata && state.pendingEnrichItem === enrichItem;
    try {
      if (enrichItem) {
        const editedTags = parseTagsInput(els.confirmTags.value);
        const mergedTags = mergeTags(existingBook?.tags, editedTags);
        const res = await enrichUnresolved(enrichItem.id, {
          title: metadata.title,
          subtitle: metadata.subtitle,
          author: metadata.author,
          translator: metadata.translator,
          publisher: metadata.publisher,
          pub_date: metadata.pub_date,
          pages: metadata.pages,
          price: metadata.price,
          description: metadata.description,
          douban_rating: metadata.douban_rating,
          douban_url: metadata.douban_url,
          cover_url: metadata.cover_url,
          source: metadata.source || "manual",
          status: els.confirmStatus.value || existingBook?.status || "unread",
          shelf: els.confirmShelf.value || null,
          owner: els.confirmOwner.value || null,
          tags: mergedTags,
        });
        if (isStillCurrent()) {
          closeModal(els.confirmModal);
        }
        showToast(`已回填补全：${res.book?.title || metadata.title}`);
        refreshBooks();
        refreshOptions();
        refreshUnresolved();
        return;
      }

      const saved = await saveMetadataToLibrary(
        metadata,
        els.confirmStatus.value,
        els.confirmShelf.value || null,
        els.confirmOwner.value || null,
        parseTagsInput(els.confirmTags.value)
      );
      if (isStillCurrent()) {
        closeModal(els.confirmModal);
      }
      showToast(`已加入：${saved.title}`);
      renderRecentCard({
        badge: "已入库",
        title: saved.title,
        subtitle: saved.author || saved.isbn,
        book: saved,
      });
      refreshBooks();
      refreshOptions();
      refreshUnresolved();
    } catch (err) {
      if (err.status === 409 && err.data?.existing_book) {
        if (isStillCurrent()) {
          closeModal(els.confirmModal);
          openDetailModal(err.data.existing_book);
        }
        showToast("这本书已在你的图书馆");
      } else {
        showToast(`保存失败：${err.message}`);
      }
    } finally {
      if (isStillCurrent() || els.confirmModal.classList.contains("is-hidden")) {
        els.btnConfirmSave.disabled = false;
        els.btnConfirmEdit.disabled = false;
      }
    }
  });

  els.btnConfirmEdit.addEventListener("click", () => {
    const metadata = state.pendingMetadata;
    const editedTags = parseTagsInput(els.confirmTags.value);
    const chosenShelf = els.confirmShelf.value || "";
    const chosenOwner = els.confirmOwner.value || "";
    closeModal(els.confirmModal);
    if (metadata) {
      openEntryModal({
        metadata: { ...metadata, tags: editedTags },
        prefillShelf: chosenShelf,
        prefillOwner: chosenOwner,
      });
    }
  });

  els.entryForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    els.entryError.classList.add("is-hidden");

    const title = els.entryBookTitle.value.trim();
    if (!title) {
      els.entryError.textContent = "书名不能为空";
      els.entryError.classList.remove("is-hidden");
      return;
    }

    const common = {
      title,
      author: els.entryAuthor.value.trim() || null,
      translator: els.entryTranslator.value.trim() || null,
      publisher: els.entryPublisher.value.trim() || null,
      pub_date: els.entryPubDate.value.trim() || null,
      status: els.entryStatus.value,
      shelf: els.entryShelf.value || null,
      owner: els.entryOwner.value || null,
      tags: parseTagsInput(els.entryTags.value),
      note: els.entryNote.value.trim() || null,
    };

    try {
      if (state.editingBook) {
        const updated = await updateBook(state.editingBook.id, common);
        closeModal(els.entryModal);
        showToast("已保存修改");
        openDetailModal(updated);
      } else {
        const rawIsbn = els.entryIsbn.value.trim();
        let isbn;
        try {
          isbn = canonicalizeIsbn(rawIsbn);
        } catch (err) {
          els.entryError.textContent = err.message;
          els.entryError.classList.remove("is-hidden");
          return;
        }
        const saved = await createBook({
          isbn,
          ...common,
          ...(state.entryExtraFields || { source: "manual" }),
        });
        closeModal(els.entryModal);
        showToast(`已加入：${saved.title}`);
        renderRecentCard({
          badge: "已入库",
          title: saved.title,
          subtitle: saved.author || saved.isbn,
          book: saved,
        });
      }
      refreshBooks();
      refreshOptions();
      refreshUnresolved();
    } catch (err) {
      els.entryError.textContent = err.message;
      els.entryError.classList.remove("is-hidden");
    }
  });

  els.unresolvedForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const ctx = state.unresolvedContext;
    if (!ctx) return;
    els.unresolvedError.classList.add("is-hidden");

    const title = els.unresolvedTitle.value.trim();
    if (!title) {
      els.unresolvedError.textContent = "带书名入库时请先填写书名";
      els.unresolvedError.classList.remove("is-hidden");
      els.unresolvedTitle.focus();
      return;
    }

    const shelf = els.unresolvedShelf.value || null;
    const owner = els.unresolvedOwner.value || null;
    const note = els.unresolvedNote.value.trim() || null;
    setUnresolvedActionsDisabled(true);
    try {
      if (ctx.mode === "edit" && ctx.item) {
        if (ctx.item.book_id) {
          await updateUnresolved(ctx.item.id, { title, shelf, owner, note });
          if (state.unresolvedContext === ctx) {
            closeModal(els.unresolvedModal);
          }
          showToast("已保存并同步书名");
        } else {
          const res = await attachBookToUnresolved(ctx.item.id, {
            title,
            shelf,
            owner,
            note,
            status: "unread",
          });
          if (state.unresolvedContext === ctx) {
            closeModal(els.unresolvedModal);
          }
          if (res.book && res.book.source !== "manual") {
            showToast(`该书已在书库中：${res.book.title}`);
          } else {
            showToast(`已入库并关联：${res.book?.title || title}`);
          }
        }
      } else {
        const res = await recordUnresolved({
          isbn: ctx.isbn,
          raw_isbn: ctx.rawIsbn,
          title,
          shelf,
          owner,
          note,
          status: "unread",
          provider_errors: ctx.providerErrors || [],
          add_to_library: true,
        });
        if (state.unresolvedContext === ctx) {
          closeModal(els.unresolvedModal);
        }
        if (res.item?.status === "resolved" && res.book) {
          showToast(`该书已在书库中：${res.book.title}`);
        } else {
          showToast(`已入库并记入待补全：${res.book?.title || title}`);
        }
        if (res.book) {
          renderRecentCard({
            badge: res.item?.status === "resolved" ? "已在书库" : "待补全",
            badgeClass: res.item?.status === "resolved" ? "badge-accent" : "badge-gold",
            title: res.book.title,
            subtitle: res.item?.status === "resolved"
              ? (res.book.author || `ISBN ${res.book.isbn}`)
              : `已加入书库 · ISBN ${res.book.isbn}`,
            book: res.book,
          });
        }
      }
      refreshBooks();
      refreshOptions();
      refreshUnresolved();
    } catch (err) {
      if (state.unresolvedContext === ctx) {
        els.unresolvedError.textContent = err.message;
        els.unresolvedError.classList.remove("is-hidden");
      } else {
        showToast(`保存失败：${err.message}`);
      }
    } finally {
      if (state.unresolvedContext === ctx || els.unresolvedModal.classList.contains("is-hidden")) {
        setUnresolvedActionsDisabled(false);
      }
    }
  });

  els.btnUnresolvedRecordOnly.addEventListener("click", async () => {
    const ctx = state.unresolvedContext;
    if (!ctx) return;
    els.unresolvedError.classList.add("is-hidden");

    const title = els.unresolvedTitle.value.trim() || null;
    const shelf = els.unresolvedShelf.value || null;
    const owner = els.unresolvedOwner.value || null;
    const note = els.unresolvedNote.value.trim() || null;
    setUnresolvedActionsDisabled(true);
    try {
      if (ctx.mode === "edit" && ctx.item) {
        await updateUnresolved(ctx.item.id, { title, shelf, owner, note });
        if (state.unresolvedContext === ctx) {
          closeModal(els.unresolvedModal);
        }
        showToast("已更新待补全记录");
      } else {
        const res = await recordUnresolved({
          isbn: ctx.isbn,
          raw_isbn: ctx.rawIsbn,
          title,
          shelf,
          owner,
          note,
          provider_errors: ctx.providerErrors || [],
          add_to_library: false,
        });
        if (state.unresolvedContext === ctx) {
          closeModal(els.unresolvedModal);
        }
        if (res.item?.status === "resolved" && res.book) {
          showToast(`该书已在书库中：${res.book.title}`);
          renderRecentCard({
            badge: "已在书库",
            badgeClass: "badge-accent",
            title: res.book.title,
            subtitle: res.book.author || res.book.isbn,
            book: res.book,
          });
        } else {
          showToast("已记入「待补全」列表");
          renderRecentCard({
            badge: "待补全",
            badgeClass: "badge-gold",
            title: res.item?.title || `ISBN ${ctx.isbn}`,
            subtitle: "已记录，稍后可在「待补全」页面重查或导出",
            actionLabel: "编辑记录",
            onAction: () => {
              openFreshUnresolvedAction({
                isbn: ctx.isbn,
                isbn10: ctx.isbn10,
                rawIsbn: ctx.rawIsbn,
                providerErrors: ctx.providerErrors || [],
              });
            },
          });
        }
      }
      refreshUnresolved();
    } catch (err) {
      if (state.unresolvedContext === ctx) {
        els.unresolvedError.textContent = err.message;
        els.unresolvedError.classList.remove("is-hidden");
      } else {
        showToast(`保存失败：${err.message}`);
      }
    } finally {
      if (state.unresolvedContext === ctx || els.unresolvedModal.classList.contains("is-hidden")) {
        setUnresolvedActionsDisabled(false);
      }
    }
  });

  els.btnUnresolvedFullManual.addEventListener("click", () => {
    const ctx = state.unresolvedContext;
    const title = els.unresolvedTitle.value.trim();
    const shelf = els.unresolvedShelf.value || "";
    const owner = els.unresolvedOwner.value || "";
    const note = els.unresolvedNote.value.trim();
    closeModal(els.unresolvedModal);
    openEntryModal({
      prefillIsbn: ctx?.isbn || "",
      prefillShelf: shelf,
      prefillOwner: owner,
      prefillNote: note,
    });
    if (title) els.entryBookTitle.value = title;
  });

  els.btnDetailRetry.addEventListener("click", () => {
    const book = state.detailBook;
    if (!book) return;
    const pendingItem = state.pendingByIsbn.get(book.isbn);
    if (!pendingItem) {
      showToast("未找到对应的待补全记录");
      return;
    }
    closeModal(els.detailModal);
    triggerRetryForItem(pendingItem, els.btnDetailRetry);
  });

  els.btnDetailEdit.addEventListener("click", () => {
    const book = state.detailBook;
    closeModal(els.detailModal);
    if (book) openEntryModal({ book });
  });

  els.btnDetailDelete.addEventListener("click", async () => {
    const book = state.detailBook;
    if (!book) return;
    if (!window.confirm(`确定要从书库删除《${book.title}》吗？`)) return;
    try {
      await deleteBook(book.id);
      closeModal(els.detailModal);
      showToast("已删除");
      refreshBooks();
      refreshOptions();
      refreshUnresolved();
    } catch (err) {
      showToast(`删除失败：${err.message}`);
    }
  });

  els.searchInput.addEventListener("input", () => {
    state.filterQ = els.searchInput.value;
    if (state.searchTimer) window.clearTimeout(state.searchTimer);
    state.searchTimer = window.setTimeout(() => refreshBooks(), 250);
  });

  els.shelfFilter.addEventListener("change", () => {
    state.filterShelf = els.shelfFilter.value;
    refreshBooks();
  });

  els.ownerFilter.addEventListener("change", () => {
    state.filterOwner = els.ownerFilter.value;
    refreshBooks();
  });

  els.tagFilter.addEventListener("change", () => {
    state.filterTag = els.tagFilter.value;
    refreshBooks();
  });

  els.btnToggleBatch.addEventListener("click", () => {
    setBatchMode(!state.batchMode);
  });

  els.btnBatchSelectAll.addEventListener("click", () => {
    for (const book of state.books) {
      state.selectedBookIds.add(book.id);
    }
    state.lastClickedBookIndex = null;
    syncBatchCardClasses();
    updateBatchUI();
  });

  els.btnBatchInvert.addEventListener("click", () => {
    for (const book of state.books) {
      if (state.selectedBookIds.has(book.id)) {
        state.selectedBookIds.delete(book.id);
      } else {
        state.selectedBookIds.add(book.id);
      }
    }
    state.lastClickedBookIndex = null;
    syncBatchCardClasses();
    updateBatchUI();
  });

  els.btnBatchClear.addEventListener("click", () => {
    state.selectedBookIds.clear();
    state.lastClickedBookIndex = null;
    syncBatchCardClasses();
    updateBatchUI();
  });

  els.btnBatchExit.addEventListener("click", () => {
    setBatchMode(false);
  });

  els.batchShelfSelect.addEventListener("change", () => updateBatchUI());
  els.batchOwnerSelect.addEventListener("change", () => updateBatchUI());
  els.btnBatchApply.addEventListener("click", () => applyBatchUpdate());

  els.addShelfForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submitBtn = els.addShelfForm.querySelector('button[type="submit"]');
    if (submitBtn?.disabled) return;
    const name = els.newShelfInput.value.trim();
    if (!name) {
      els.newShelfInput.focus();
      return;
    }
    if (submitBtn) submitBtn.disabled = true;
    try {
      await createOption({ category: "shelf", name, is_default: false });
      if (els.newShelfInput.value.trim() === name) {
        els.newShelfInput.value = "";
      }
      showToast(`已添加书架「${name}」`);
      await Promise.all([refreshOptions(), refreshBooks()]);
    } catch (err) {
      showToast(`添加失败：${err.message}`);
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });

  els.addOwnerForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submitBtn = els.addOwnerForm.querySelector('button[type="submit"]');
    if (submitBtn?.disabled) return;
    const name = els.newOwnerInput.value.trim();
    if (!name) {
      els.newOwnerInput.focus();
      return;
    }
    if (submitBtn) submitBtn.disabled = true;
    try {
      await createOption({ category: "owner", name, is_default: false });
      if (els.newOwnerInput.value.trim() === name) {
        els.newOwnerInput.value = "";
      }
      showToast(`已添加主人「${name}」`);
      await Promise.all([refreshOptions(), refreshBooks()]);
    } catch (err) {
      showToast(`添加失败：${err.message}`);
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });

  els.olEnabledInput.addEventListener("change", () => {
    if (state.olSettings === null) return;
    state.olSettingsDirty = true;
    clearOpenLibraryResult();
  });

  els.olProxyInput.addEventListener("input", () => {
    if (state.olSettings === null) return;
    state.olSettingsDirty = true;
    clearOpenLibraryResult();
  });

  els.olSettingsForm.addEventListener("submit", (event) => {
    event.preventDefault();
    saveOpenLibrarySettings();
  });

  els.btnOlTest.addEventListener("click", () => {
    if (state.olSettings === null) return;
    runOpenLibraryTest();
  });

  els.btnOlClearProxy.addEventListener("click", () => {
    if (state.olSettings === null) return;
    els.olProxyInput.value = "";
    state.olSettingsDirty = true;
    clearOpenLibraryResult();
    els.olProxyInput.focus();
  });

  els.statusChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      state.filterStatus = chip.dataset.status || "";
      els.statusChips.forEach((c) => c.classList.toggle("is-active", c === chip));
      refreshBooks();
    });
  });

  els.pendingSearchInput.addEventListener("input", () => {
    state.pendingFilterQ = els.pendingSearchInput.value;
    if (state.pendingSearchTimer) window.clearTimeout(state.pendingSearchTimer);
    state.pendingSearchTimer = window.setTimeout(() => refreshUnresolved(), 250);
  });

  els.pendingStatusChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      state.pendingFilterStatus = chip.dataset.pendingStatus || "pending";
      els.pendingStatusChips.forEach((c) => c.classList.toggle("is-active", c === chip));
      updatePendingExportLinks();
      refreshUnresolved();
    });
  });

  els.btnCopyPendingIsbns.addEventListener("click", () => copyAllPendingIsbns());

  window.addEventListener("beforeunload", () => {
    scanner.stop();
  });
}

bindEvents();
renderOpenLibrarySettings();
refreshOptions();
refreshOpenLibrarySettings();
refreshBooks();
refreshUnresolved();
