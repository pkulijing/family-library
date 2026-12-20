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
    const err = new Error(data?.detail || `请求失败 (${resp.status})`);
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

export async function listBooks({ q = "", status = "", shelf = "", tag = "" } = {}) {
  const params = new URLSearchParams();
  if (q.trim()) params.set("q", q.trim());
  if (status) params.set("status", status);
  if (shelf) params.set("shelf", shelf);
  if (tag) params.set("tag", tag);
  const query = params.toString();
  const resp = await fetch(`/api/books${query ? `?${query}` : ""}`);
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

export function exportUrl() {
  return "/api/export";
}

export function coverProxyUrl(url) {
  return `/api/cover-proxy?url=${encodeURIComponent(url)}`;
}
