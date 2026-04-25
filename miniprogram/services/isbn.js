/**
 * ISBN 元数据查询 —— Open Library provider。
 *
 * 端点：GET https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data
 * 封面：https://covers.openlibrary.org/b/isbn/{isbn}-M.jpg（无鉴权，缺图返回 1×1 透明像素）
 *
 * 已知局限（接受为 MVP 取舍，下一轮做数据源专项）：
 * - 中文书覆盖率约 75%
 * - 部分中文书的 title/author/publisher 字段是拼音音译
 *
 * @typedef {Object} BookMetadata
 * @property {string} isbn
 * @property {string} title
 * @property {string} author       多作者用 ' / ' 拼接
 * @property {string} publisher    多出版社用 ' / ' 拼接
 * @property {string} publishDate
 * @property {string} cover
 */

const OL_API = 'https://openlibrary.org/api/books'
const COVER_BASE = 'https://covers.openlibrary.org/b/isbn'

function buildCoverUrl(isbn) {
  // ?default=false 让无封面时返回 404 而不是 1×1 透明像素，前端 binderror 才能触发占位
  return `${COVER_BASE}/${isbn}-M.jpg?default=false`
}

function parseEntry(isbn, entry) {
  return {
    isbn,
    title: entry.title || '',
    author: (entry.authors || []).map(a => a.name).join(' / '),
    publisher: (entry.publishers || []).map(p => p.name).join(' / '),
    publishDate: entry.publish_date || '',
    cover: buildCoverUrl(isbn)
  }
}

/**
 * @param {string} isbn
 * @returns {Promise<BookMetadata | null>}  查无返回 null；网络/HTTP 错误 reject
 */
function query(isbn) {
  console.log('[isbn] querying', isbn)
  return new Promise((resolve, reject) => {
    wx.request({
      url: OL_API,
      method: 'GET',
      data: {
        bibkeys: `ISBN:${isbn}`,
        format: 'json',
        jscmd: 'data'
      },
      success(res) {
        if (res.statusCode !== 200) {
          return reject(new Error(`OL 接口返回 HTTP ${res.statusCode}`))
        }
        if (!res.data || typeof res.data !== 'object') {
          return reject(new Error('OL 接口返回非 JSON'))
        }
        const entry = res.data[`ISBN:${isbn}`]
        if (!entry) {
          console.log('[isbn] not found in OL', isbn)
          return resolve(null)
        }
        const meta = parseEntry(isbn, entry)
        console.log('[isbn] hit', isbn, meta.title)
        resolve(meta)
      },
      fail(err) {
        reject(new Error(`OL 接口请求失败: ${err.errMsg || err}`))
      }
    })
  })
}

module.exports = { query }
