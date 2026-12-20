export function normalizeIsbn(raw) {
  return String(raw ?? "")
    .replace(/^\s*isbn(?:[-\s]?(?:10|13))?\s*[:：]?\s*/i, "")
    .replace(/[\s-]+/g, "")
    .toUpperCase();
}

function isbn10CheckDigit(firstNine) {
  let total = 0;
  for (let i = 0; i < 9; i += 1) {
    total += (10 - i) * Number(firstNine[i]);
  }
  const rem = (11 - (total % 11)) % 11;
  return rem === 10 ? "X" : String(rem);
}

function isbn13CheckDigit(firstTwelve) {
  let total = 0;
  for (let i = 0; i < 12; i += 1) {
    total += (i % 2 === 0 ? 1 : 3) * Number(firstTwelve[i]);
  }
  const rem = (10 - (total % 10)) % 10;
  return String(rem);
}

export function isValidIsbn10(raw) {
  const norm = normalizeIsbn(raw);
  if (norm.length !== 10 || !/^\d{9}[0-9X]$/.test(norm)) {
    return false;
  }
  return isbn10CheckDigit(norm.slice(0, 9)) === norm[9];
}

export function isValidIsbn13(raw) {
  const norm = normalizeIsbn(raw);
  if (norm.length !== 13 || !/^\d{13}$/.test(norm)) {
    return false;
  }
  if (!norm.startsWith("978") && !norm.startsWith("979")) {
    return false;
  }
  return isbn13CheckDigit(norm.slice(0, 12)) === norm[12];
}

export function isbn10ToIsbn13(raw) {
  const norm = normalizeIsbn(raw);
  if (!isValidIsbn10(norm)) {
    throw new Error(`无效的 ISBN-10: ${raw}`);
  }
  const prefix = `978${norm.slice(0, 9)}`;
  return prefix + isbn13CheckDigit(prefix);
}

export function isbn13ToIsbn10(raw) {
  const norm = normalizeIsbn(raw);
  if (isValidIsbn10(norm)) {
    return norm;
  }
  if (isValidIsbn13(norm) && norm.startsWith("978")) {
    const body = norm.slice(3, 12);
    return body + isbn10CheckDigit(body);
  }
  return null;
}

export function canonicalizeIsbn(raw) {
  const norm = normalizeIsbn(raw);
  if (isValidIsbn13(norm)) {
    return norm;
  }
  if (isValidIsbn10(norm)) {
    return isbn10ToIsbn13(norm);
  }
  throw new Error(`无效的 ISBN: ${raw}`);
}
