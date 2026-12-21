async function parseJsonOrThrow(resp) {
  const text = await resp.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!resp.ok) {
    let message = `请求失败 (${resp.status})`;
    const detail = data?.detail;
    if (typeof detail === "string" && detail.trim()) {
      message = detail;
    } else if (Array.isArray(detail) && detail.length) {
      message = detail
        .map((item) => {
          if (typeof item === "string") return item;
          const msg = typeof item?.msg === "string"
            ? item.msg.replace(/^Value error,\s*/, "").trim()
            : "";
          return msg || JSON.stringify(item);
        })
        .filter(Boolean)
        .join("；");
    }
    const err = new Error(message);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

export async function lookupIsbn(isbn) {
  const resp = await fetch(`/api/lookup/${encodeURIComponent(isbn)}`);
  return parseJsonOrThrow(resp);
}

export async function listBooks({
  q = "",
  status = "",
  sell_reason = "",
  shelf = "",
  owner = "",
  tag = "",
  rating_min = null,
  rating_max = null,
  rating_lt = null,
  unrated = null,
} = {}) {
  const params = new URLSearchParams();
  if (q.trim()) params.set("q", q.trim());
  if (status) params.set("status", status);
  if (sell_reason) params.set("sell_reason", sell_reason);
  if (shelf) params.set("shelf", shelf);
  if (owner) params.set("owner", owner);
  if (tag) params.set("tag", tag);
  if (rating_min !== null && rating_min !== undefined && rating_min !== "") {
    params.set("rating_min", String(rating_min));
  }
  if (rating_max !== null && rating_max !== undefined && rating_max !== "") {
    params.set("rating_max", String(rating_max));
  }
  if (rating_lt !== null && rating_lt !== undefined && rating_lt !== "") {
    params.set("rating_lt", String(rating_lt));
  }
  if (unrated !== null && unrated !== undefined && unrated !== "") {
    params.set("unrated", String(unrated));
  }
  const query = params.toString();
  const resp = await fetch(`/api/books${query ? `?${query}` : ""}`);
  return parseJsonOrThrow(resp);
}

export async function getStats({
  q = "",
  status = "",
  sell_reason = "",
  shelf = "",
  owner = "",
  tag = "",
  rating_min = null,
  rating_max = null,
  rating_lt = null,
  unrated = null,
} = {}) {
  const params = new URLSearchParams();
  if (q.trim()) params.set("q", q.trim());
  if (status) params.set("status", status);
  if (sell_reason) params.set("sell_reason", sell_reason);
  if (shelf) params.set("shelf", shelf);
  if (owner) params.set("owner", owner);
  if (tag) params.set("tag", tag);
  if (rating_min !== null && rating_min !== undefined && rating_min !== "") {
    params.set("rating_min", String(rating_min));
  }
  if (rating_max !== null && rating_max !== undefined && rating_max !== "") {
    params.set("rating_max", String(rating_max));
  }
  if (rating_lt !== null && rating_lt !== undefined && rating_lt !== "") {
    params.set("rating_lt", String(rating_lt));
  }
  if (unrated !== null && unrated !== undefined && unrated !== "") {
    params.set("unrated", String(unrated));
  }
  const query = params.toString();
  const resp = await fetch(`/api/stats${query ? `?${query}` : ""}`);
  return parseJsonOrThrow(resp);
}

export async function getBook(id) {
  const resp = await fetch(`/api/books/${encodeURIComponent(id)}`);
  return parseJsonOrThrow(resp);
}

export async function createBook(payload) {
  const resp = await fetch("/api/books", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function updateBook(id, patch) {
  const resp = await fetch(`/api/books/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  return parseJsonOrThrow(resp);
}

export async function deleteBook(id) {
  const resp = await fetch(`/api/books/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!resp.ok) {
    await parseJsonOrThrow(resp);
  }
}

export async function batchUpdateBooks(payload) {
  const resp = await fetch("/api/books/batch", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function listOptions() {
  const resp = await fetch("/api/options");
  return parseJsonOrThrow(resp);
}

export async function createOption(payload) {
  const resp = await fetch("/api/options", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function updateOption(id, patch) {
  const resp = await fetch(`/api/options/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  return parseJsonOrThrow(resp);
}

export async function deleteOption(id) {
  const resp = await fetch(`/api/options/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!resp.ok) {
    await parseJsonOrThrow(resp);
  }
}

export async function getOpenLibrarySettings() {
  const resp = await fetch("/api/settings/openlibrary");
  return parseJsonOrThrow(resp);
}

export async function updateOpenLibrarySettings(payload) {
  const resp = await fetch("/api/settings/openlibrary", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function testOpenLibraryConnection(payload = {}) {
  const resp = await fetch("/api/settings/openlibrary/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function listUnresolved({ status = "pending", q = "" } = {}) {
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (q.trim()) params.set("q", q.trim());
  const query = params.toString();
  const resp = await fetch(`/api/unresolved${query ? `?${query}` : ""}`);
  return parseJsonOrThrow(resp);
}

export async function recordUnresolved(payload) {
  const resp = await fetch("/api/unresolved", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function attachBookToUnresolved(id, payload) {
  const resp = await fetch(`/api/unresolved/${encodeURIComponent(id)}/book`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function updateUnresolved(id, patch) {
  const resp = await fetch(`/api/unresolved/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  return parseJsonOrThrow(resp);
}

export async function retryUnresolved(id) {
  const resp = await fetch(`/api/unresolved/${encodeURIComponent(id)}/retry`, {
    method: "POST",
  });
  return parseJsonOrThrow(resp);
}

export async function enrichUnresolved(id, payload) {
  const resp = await fetch(`/api/unresolved/${encodeURIComponent(id)}/enrich`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseJsonOrThrow(resp);
}

export async function deleteUnresolved(id) {
  const resp = await fetch(`/api/unresolved/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!resp.ok) {
    await parseJsonOrThrow(resp);
  }
}

export function unresolvedExportUrl({ status = "pending", format = "json" } = {}) {
  const params = new URLSearchParams();
  params.set("status", status || "pending");
  params.set("format", format || "json");
  return `/api/unresolved/export?${params.toString()}`;
}

export function exportUrl() {
  return "/api/export";
}

export function coverProxyUrl(url) {
  return `/api/cover-proxy?url=${encodeURIComponent(url)}`;
}
