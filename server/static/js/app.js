import {
  coverProxyUrl,
  createBook,
  deleteBook,
  listBooks,
  lookupIsbn,
  updateBook,
} from "./api.js";
import { canonicalizeIsbn } from "./isbn.js";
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

const state = {
  activeTab: "scan",
  books: [],
  shelves: [],
  tags: [],
  filterQ: "",
  filterStatus: "",
  filterShelf: "",
  filterTag: "",
  pendingMetadata: null,
  editingBook: null,
  detailBook: null,
  entryExtraFields: null,
  resumeAfterModal: false,
  lookupBusy: false,
  searchTimer: null,
  toastTimer: null,
};

const els = {
  tabPanels: {
    scan: document.getElementById("tab-scan"),
    shelf: document.getElementById("tab-shelf"),
  },
  navButtons: document.querySelectorAll("[data-tab]"),
  headerCount: document.getElementById("header-count"),
  shelfTotal: document.getElementById("shelf-total"),
  shelfFilter: document.getElementById("shelf-filter"),
  tagFilter: document.getElementById("tag-filter"),
  shelfOptions: document.getElementById("shelf-options"),
  searchInput: document.getElementById("search-input"),
  statusChips: document.querySelectorAll("#status-chips .chip"),
  bookGrid: document.getElementById("book-grid"),
  shelfEmpty: document.getElementById("shelf-empty"),
  btnEmptyGoScan: document.getElementById("btn-empty-go-scan"),

  viewfinderWrap: document.getElementById("viewfinder-wrap"),
  videoEl: document.getElementById("scanner-video"),
  engineBadge: document.getElementById("engine-badge"),
  scannerError: document.getElementById("scanner-error"),
  btnToggleScan: document.getElementById("btn-toggle-scan"),
  btnToggleTorch: document.getElementById("btn-toggle-torch"),
  toggleContinuous: document.getElementById("toggle-continuous"),
  manualIsbnForm: document.getElementById("manual-isbn-form"),
  isbnInput: document.getElementById("isbn-input"),
  btnLookupIsbn: document.getElementById("btn-lookup-isbn"),
  btnOpenManual: document.getElementById("btn-open-manual"),
  scanStatus: document.getElementById("scan-status"),
  scanRecentCard: document.getElementById("scan-recent-card"),

  confirmModal: document.getElementById("confirm-modal"),
  confirmBody: document.getElementById("confirm-body"),
  confirmStatus: document.getElementById("confirm-status"),
  confirmShelf: document.getElementById("confirm-shelf"),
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
  entryTags: document.getElementById("entry-tags"),
  entryNote: document.getElementById("entry-note"),
  entryError: document.getElementById("entry-error"),

  detailModal: document.getElementById("detail-modal"),
  detailBody: document.getElementById("detail-body"),
  btnDetailEdit: document.getElementById("btn-detail-edit"),
  btnDetailDouban: document.getElementById("btn-detail-douban"),
  btnDetailDelete: document.getElementById("btn-detail-delete"),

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

function hasOpenModal() {
  return (
    !els.confirmModal.classList.contains("is-hidden") ||
    !els.entryModal.classList.contains("is-hidden") ||
    !els.detailModal.classList.contains("is-hidden")
  );
}

function openModal(modalEl) {
  if (scanner.running && !scanner.paused) {
    state.resumeAfterModal = true;
    scanner.pause();
  }
  modalEl.classList.remove("is-hidden");
}

function closeModal(modalEl) {
  modalEl.classList.add("is-hidden");
  if (modalEl === els.confirmModal) {
    state.pendingMetadata = null;
  } else if (modalEl === els.entryModal) {
    state.editingBook = null;
    state.entryExtraFields = null;
  } else if (modalEl === els.detailModal) {
    state.detailBook = null;
  }
  if (!hasOpenModal() && state.resumeAfterModal && state.activeTab === "scan" && scanner.running) {
    state.resumeAfterModal = false;
    scanner.resume();
  }
}

const scanner = new IsbnScanner({
  videoEl: els.videoEl,
  fallbackContainerId: "qr-fallback-reader",
  onDetected: (isbn) => {
    handleLookup(isbn, { fromScanner: true });
  },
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
  } else if (tab === "scan" && scanner.running && scanner.paused && !hasOpenModal()) {
    scanner.resume();
  }
}

function updateShelves(shelves) {
  state.shelves = shelves || [];
  const currentFilter = state.filterShelf;
  els.shelfFilter.innerHTML = `<option value="">全部书架</option>`;
  els.shelfOptions.innerHTML = "";
  for (const shelf of state.shelves) {
    const opt = document.createElement("option");
    opt.value = shelf;
    opt.textContent = shelf;
    els.shelfFilter.appendChild(opt);

    const dataOpt = document.createElement("option");
    dataOpt.value = shelf;
    els.shelfOptions.appendChild(dataOpt);
  }
  els.shelfFilter.value = state.shelves.includes(currentFilter) ? currentFilter : "";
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
  if (!state.books.length) {
    els.shelfEmpty.classList.remove("is-hidden");
    return;
  }
  els.shelfEmpty.classList.add("is-hidden");

  const fragment = document.createDocumentFragment();
  for (const book of state.books) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "book-card";

    const ratingBadge = book.douban_rating != null
      ? `<span class="badge badge-gold">豆瓣 ${escapeHtml(book.douban_rating.toFixed(1))}</span>`
      : "";
    const shelfBadge = book.shelf
      ? `<span class="badge badge-muted">${escapeHtml(book.shelf)}</span>`
      : "";
    const statusLabel = STATUS_LABELS[book.status] || book.status;
    const sourceLabel = SOURCE_LABELS[book.source] || book.source || "未知";
    const bookTags = Array.isArray(book.tags) ? book.tags : [];
    const tagBadges = bookTags
      .slice(0, 3)
      .map((t) => `<span class="tag-pill">${escapeHtml(t)}</span>`)
      .join("");
    const extraTagCount = bookTags.length > 3
      ? `<span class="tag-pill">+${bookTags.length - 3}</span>`
      : "";

    card.innerHTML = `
      ${renderCoverHtml(book.cover_local_url, book.title)}
      <div class="book-info">
        <p class="book-title">${escapeHtml(book.title)}</p>
        <p class="book-meta">${escapeHtml(book.author || "未知作者")}</p>
        <p class="book-meta">${escapeHtml([book.publisher, book.pub_date].filter(Boolean).join(" · ") || book.isbn)}</p>
        <div class="book-badges">
          <span class="badge badge-accent">${escapeHtml(statusLabel)}</span>
          <span class="badge badge-muted">来源：${escapeHtml(sourceLabel)}</span>
          ${ratingBadge}
          ${shelfBadge}
          ${tagBadges}
          ${extraTagCount}
        </div>
      </div>
    `;
    card.addEventListener("click", () => openDetailModal(book));
    fragment.appendChild(card);
  }
  els.bookGrid.appendChild(fragment);
  attachCoverFallbacks(els.bookGrid);
}

async function refreshBooks() {
  try {
    const data = await listBooks({
      q: state.filterQ,
      status: state.filterStatus,
      shelf: state.filterShelf,
      tag: state.filterTag,
    });
    state.books = data.items || [];
    const totalAll = data.stats?.total ?? state.books.length;
    els.headerCount.textContent = String(totalAll);
    els.shelfTotal.textContent = String(data.total ?? state.books.length);
    updateShelves(data.shelves);
    updateTags(data.tags);
    renderBooks();
  } catch (err) {
    showToast(`加载书库失败：${err.message}`);
  }
}

function renderRecentCard({ badge, title, subtitle, book }) {
  const sourceSuffix = book
    ? ` · 来源：${SOURCE_LABELS[book.source] || book.source || "未知"}`
    : "";
  els.scanRecentCard.innerHTML = `
    <div class="recent-meta">
      <p class="recent-title"><span class="badge badge-accent">${escapeHtml(badge)}</span> ${escapeHtml(title)}</p>
      <p class="recent-sub">${escapeHtml(`${subtitle}${sourceSuffix}`)}</p>
    </div>
    ${book ? `<button type="button" class="btn btn-secondary" id="btn-recent-detail">查看详情</button>` : ""}
  `;
  els.scanRecentCard.classList.remove("is-hidden");
  if (book) {
    const btn = document.getElementById("btn-recent-detail");
    btn?.addEventListener("click", () => openDetailModal(book));
  }
}

function openConfirmModal(metadata) {
  state.pendingMetadata = metadata;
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
  els.confirmStatus.value = "unread";
  els.confirmTags.value = formatTagsInput(metadata.tags);
  openModal(els.confirmModal);
}

function openEntryModal({ book = null, metadata = null, prefillIsbn = "" } = {}) {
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
    els.entryShelf.value = book.shelf || "";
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
    els.entryStatus.value = els.confirmStatus.value || "unread";
    els.entryShelf.value = els.confirmShelf.value || "";
    els.entryTags.value = formatTagsInput(metadata?.tags);
    els.entryNote.value = "";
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

function openDetailModal(book) {
  state.detailBook = book;
  const ratingHtml = book.douban_rating != null
    ? `<span class="badge badge-gold">豆瓣 ${escapeHtml(book.douban_rating.toFixed(1))}</span>`
    : "";
  const sourceLabel = SOURCE_LABELS[book.source] || book.source;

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
        <div class="book-badges">
          <span class="badge badge-muted">来源：${escapeHtml(sourceLabel)}</span>
          ${ratingHtml}
          ${book.shelf ? `<span class="badge badge-accent">${escapeHtml(book.shelf)}</span>` : ""}
        </div>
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
        <input id="detail-shelf-input" type="text" list="shelf-options" value="${escapeHtml(book.shelf || "")}" placeholder="未设置">
      </label>
    </div>

    ${book.tags?.length ? `<div class="detail-section"><strong>标签</strong><div class="detail-tags">${book.tags.map((t) => `<button type="button" class="tag-pill tag-pill-btn" data-filter-tag="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join("")}</div></div>` : ""}
    ${book.note ? `<div class="detail-section"><strong>备注</strong><p>${escapeHtml(book.note)}</p></div>` : ""}
    ${book.description ? `<div class="detail-section"><strong>简介</strong><p>${escapeHtml(book.description)}</p></div>` : ""}
  `;
  attachCoverFallbacks(els.detailBody);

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

  const statusSelect = document.getElementById("detail-status-select");
  statusSelect?.addEventListener("change", async () => {
    try {
      const updated = await updateBook(book.id, { status: statusSelect.value });
      state.detailBook = updated;
      showToast("状态已更新");
      refreshBooks();
    } catch (err) {
      showToast(`更新失败：${err.message}`);
      statusSelect.value = book.status;
    }
  });

  const shelfInput = document.getElementById("detail-shelf-input");
  shelfInput?.addEventListener("change", async () => {
    try {
      const updated = await updateBook(book.id, { shelf: shelfInput.value.trim() || null });
      state.detailBook = updated;
      showToast("书架位置已更新");
      refreshBooks();
    } catch (err) {
      showToast(`更新失败：${err.message}`);
    }
  });

  openModal(els.detailModal);
}

async function saveMetadataToLibrary(metadata, status, shelf, tags) {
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
    shelf: shelf || null,
    tags: tags ?? metadata.tags ?? [],
  };
  return createBook(payload);
}

async function handleLookup(rawIsbn, { fromScanner = false } = {}) {
  if (state.lookupBusy) return;
  let isbn;
  try {
    isbn = canonicalizeIsbn(rawIsbn);
  } catch (err) {
    setScanStatus(err.message);
    return;
  }

  state.lookupBusy = true;
  els.btnLookupIsbn.disabled = true;
  setScanStatus(`正在查询 ISBN ${isbn}…`);
  if (fromScanner && !els.toggleContinuous.checked && scanner.running && !scanner.paused) {
    state.resumeAfterModal = true;
    scanner.pause();
  }

  try {
    const res = await lookupIsbn(isbn);
    setScanStatus("");
    els.isbnInput.value = "";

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
      if (fromScanner && els.toggleContinuous.checked) {
        try {
          const saved = await saveMetadataToLibrary(
            res.metadata,
            els.confirmStatus.value || "unread",
            els.confirmShelf.value.trim(),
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
    showToast(`未查到该书信息${errTip}，可手动录入`);
    renderRecentCard({
      badge: "未找到",
      title: `ISBN ${isbn}`,
      subtitle: errTip || "可点击右侧「手动录入」补充信息",
      book: null,
    });
    if (!els.toggleContinuous.checked) {
      openEntryModal({ prefillIsbn: isbn });
    }
  } catch (err) {
    setScanStatus(`查询失败：${err.message}`);
  } finally {
    state.lookupBusy = false;
    els.btnLookupIsbn.disabled = false;
    if (!hasOpenModal() && state.resumeAfterModal && state.activeTab === "scan" && scanner.running) {
      state.resumeAfterModal = false;
      scanner.resume();
    }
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
    handleLookup(val, { fromScanner: false });
  });

  els.btnOpenManual.addEventListener("click", () => {
    openEntryModal({ prefillIsbn: els.isbnInput.value.trim() });
  });

  els.btnConfirmSave.addEventListener("click", async () => {
    const metadata = state.pendingMetadata;
    if (!metadata) return;
    els.btnConfirmSave.disabled = true;
    try {
      const saved = await saveMetadataToLibrary(
        metadata,
        els.confirmStatus.value,
        els.confirmShelf.value.trim(),
        parseTagsInput(els.confirmTags.value)
      );
      closeModal(els.confirmModal);
      showToast(`已加入：${saved.title}`);
      renderRecentCard({
        badge: "已入库",
        title: saved.title,
        subtitle: saved.author || saved.isbn,
        book: saved,
      });
      refreshBooks();
    } catch (err) {
      if (err.status === 409 && err.data?.existing_book) {
        closeModal(els.confirmModal);
        showToast("这本书已在你的图书馆");
        openDetailModal(err.data.existing_book);
      } else {
        showToast(`保存失败：${err.message}`);
      }
    } finally {
      els.btnConfirmSave.disabled = false;
    }
  });

  els.btnConfirmEdit.addEventListener("click", () => {
    const metadata = state.pendingMetadata;
    const editedTags = parseTagsInput(els.confirmTags.value);
    closeModal(els.confirmModal);
    if (metadata) {
      openEntryModal({ metadata: { ...metadata, tags: editedTags } });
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
      shelf: els.entryShelf.value.trim() || null,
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
    } catch (err) {
      els.entryError.textContent = err.message;
      els.entryError.classList.remove("is-hidden");
    }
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

  els.tagFilter.addEventListener("change", () => {
    state.filterTag = els.tagFilter.value;
    refreshBooks();
  });

  els.statusChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      state.filterStatus = chip.dataset.status || "";
      els.statusChips.forEach((c) => c.classList.toggle("is-active", c === chip));
      refreshBooks();
    });
  });

  window.addEventListener("beforeunload", () => {
    scanner.stop();
  });
}

bindEvents();
refreshBooks();
