/**
 * 藏书仓储抽象 + 本地存储实现。
 *
 * 后续轮次接入云开发时，新增 cloudRepo.js 实现同样的接口形态，
 * 调用方（pages/）零改动切换。所以这里所有方法都返回 Promise。
 *
 * @typedef {Object} Book
 * @property {string} isbn         13 位 ISBN
 * @property {string} title
 * @property {string} author       多作者用 ' / ' 拼接
 * @property {string} publisher
 * @property {string} publishDate
 * @property {string} cover        封面 URL（可能 404，前端 binderror 兜底）
 * @property {number} scannedAt    录入时间戳（ms）
 */

const STORAGE_KEY = 'books'

function readAll() {
  return wx.getStorageSync(STORAGE_KEY) || []
}

function writeAll(books) {
  wx.setStorageSync(STORAGE_KEY, books)
}

/**
 * @param {Book} book
 * @returns {Promise<void>}
 */
async function add(book) {
  const books = readAll()
  if (books.some(b => b.isbn === book.isbn)) {
    throw new Error(`ISBN ${book.isbn} 已存在`)
  }
  books.push(book)
  writeAll(books)
  console.log('[bookRepo] added', book.isbn, book.title)
}

/** @returns {Promise<Book[]>} 按 scannedAt 倒序 */
async function list() {
  return [...readAll()].sort((a, b) => b.scannedAt - a.scannedAt)
}

/**
 * @param {string} isbn
 * @returns {Promise<Book | null>}
 */
async function getByIsbn(isbn) {
  return readAll().find(b => b.isbn === isbn) || null
}

/**
 * @param {string} isbn
 * @returns {Promise<boolean>}
 */
async function has(isbn) {
  return readAll().some(b => b.isbn === isbn)
}

module.exports = { add, list, getByIsbn, has }
