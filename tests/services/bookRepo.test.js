const repo = require('../../miniprogram/services/bookRepo')

function makeBook(isbn, scannedAt, overrides = {}) {
  return {
    isbn,
    title: `Title-${isbn}`,
    author: 'A',
    publisher: 'P',
    publishDate: '2024',
    cover: `https://covers.example/${isbn}.jpg`,
    scannedAt,
    ...overrides,
  }
}

describe('services/bookRepo (LocalStorage 实现)', () => {
  beforeEach(() => {
    global.wx.__resetStorage()
  })

  test('add 后能读出；list 按 scannedAt 倒序', async () => {
    await repo.add(makeBook('9780000000001', 1000))
    await repo.add(makeBook('9780000000002', 3000))
    await repo.add(makeBook('9780000000003', 2000))

    const list = await repo.list()
    expect(list.map(b => b.isbn)).toEqual([
      '9780000000002',
      '9780000000003',
      '9780000000001',
    ])
  })

  test('add 重复 ISBN 抛错并且不污染存储', async () => {
    await repo.add(makeBook('9780000000001', 1))
    await expect(
      repo.add(makeBook('9780000000001', 2)),
    ).rejects.toThrow(/已存在/)

    expect(await repo.list()).toHaveLength(1)
  })

  test('getByIsbn 命中返回该书，未命中返回 null', async () => {
    await repo.add(makeBook('9780000000001', 1))
    const hit = await repo.getByIsbn('9780000000001')
    expect(hit && hit.isbn).toBe('9780000000001')
    expect(await repo.getByIsbn('9789999999999')).toBeNull()
  })

  test('has 反映存在性', async () => {
    await repo.add(makeBook('9780000000001', 1))
    expect(await repo.has('9780000000001')).toBe(true)
    expect(await repo.has('9789999999999')).toBe(false)
  })

  test('空存储下 list/getByIsbn/has 都安全降级（不抛错）', async () => {
    expect(await repo.list()).toEqual([])
    expect(await repo.getByIsbn('any')).toBeNull()
    expect(await repo.has('any')).toBe(false)
  })

  test('list 返回数组的修改不会污染下一次读取', async () => {
    await repo.add(makeBook('9780000000001', 1))
    const list = await repo.list()
    list.pop()
    expect(await repo.list()).toHaveLength(1)
  })
})
