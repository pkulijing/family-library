const { query } = require('../../miniprogram/services/isbn')

function stubRequest(impl) {
  return jest.spyOn(global.wx, 'request').mockImplementation(impl)
}

describe('services/isbn.query (Open Library provider)', () => {
  afterEach(() => {
    jest.restoreAllMocks()
  })

  test('正常路径：发请求参数正确，返回完整 BookMetadata', async () => {
    const isbn = '9787108009265'
    const spy = stubRequest(({ url, method, data, success }) => {
      expect(url).toBe('https://openlibrary.org/api/books')
      expect(method).toBe('GET')
      expect(data).toEqual({
        bibkeys: `ISBN:${isbn}`,
        format: 'json',
        jscmd: 'data',
      })
      success({
        statusCode: 200,
        data: {
          [`ISBN:${isbn}`]: {
            title: '城市与狗',
            authors: [{ name: '马里奥·巴尔加斯·略萨' }],
            publishers: [{ name: '生活·读书·新知三联书店' }],
            publish_date: '2009',
          },
        },
      })
    })

    const meta = await query(isbn)
    expect(spy).toHaveBeenCalledTimes(1)
    expect(meta).toEqual({
      isbn,
      title: '城市与狗',
      author: '马里奥·巴尔加斯·略萨',
      publisher: '生活·读书·新知三联书店',
      publishDate: '2009',
      cover: `https://covers.openlibrary.org/b/isbn/${isbn}-M.jpg?default=false`,
    })
  })

  test('多作者 / 多出版社用 " / " 拼接', async () => {
    const isbn = '9780000000010'
    stubRequest(({ success }) => {
      success({
        statusCode: 200,
        data: {
          [`ISBN:${isbn}`]: {
            title: 'Multi',
            authors: [{ name: 'A' }, { name: 'B' }],
            publishers: [{ name: 'X' }, { name: 'Y' }],
          },
        },
      })
    })
    const meta = await query(isbn)
    expect(meta.author).toBe('A / B')
    expect(meta.publisher).toBe('X / Y')
  })

  test('字段缺失时降级为空字符串（仍返回对象，不报错）', async () => {
    const isbn = '9780000000011'
    stubRequest(({ success }) => {
      success({
        statusCode: 200,
        data: { [`ISBN:${isbn}`]: {} },
      })
    })
    expect(await query(isbn)).toEqual({
      isbn,
      title: '',
      author: '',
      publisher: '',
      publishDate: '',
      cover: `https://covers.openlibrary.org/b/isbn/${isbn}-M.jpg?default=false`,
    })
  })

  test('OL 返回空对象（查无该 ISBN）→ resolve null', async () => {
    stubRequest(({ success }) => {
      success({ statusCode: 200, data: {} })
    })
    expect(await query('9780000000012')).toBeNull()
  })

  test('封面 URL 带 ?default=false 以触发 404（让前端 binderror 兜底）', async () => {
    const isbn = '9780000000013'
    stubRequest(({ success }) => {
      success({
        statusCode: 200,
        data: { [`ISBN:${isbn}`]: { title: 'X' } },
      })
    })
    const meta = await query(isbn)
    expect(meta.cover).toMatch(/[?&]default=false\b/)
    expect(meta.cover).toContain(`/${isbn}-M.jpg`)
  })

  test('HTTP 非 200 → reject', async () => {
    stubRequest(({ success }) => {
      success({ statusCode: 500, data: {} })
    })
    await expect(query('9780000000014')).rejects.toThrow(/HTTP 500/)
  })

  test('返回非 JSON（如 HTML 字符串）→ reject', async () => {
    stubRequest(({ success }) => {
      success({ statusCode: 200, data: '<html>oops</html>' })
    })
    await expect(query('9780000000015')).rejects.toThrow(/非 JSON/)
  })

  test('wx.request fail → reject 并保留 errMsg', async () => {
    stubRequest(({ fail }) => {
      fail({ errMsg: 'request:fail timeout' })
    })
    await expect(query('9780000000016')).rejects.toThrow(/request:fail timeout/)
  })
})
