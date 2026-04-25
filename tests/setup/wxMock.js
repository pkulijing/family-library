/**
 * 单测里使用的全局 `wx` 桩。
 *
 * - storage：内存 Map 模拟，测试间用 wx.__resetStorage() 清空
 * - request：默认抛错，逼每个测试自己 stub（jest.spyOn(global.wx, 'request')）
 *   —— 不给"沉默成功"的默认值，避免漏配置 stub 时测试假阳性
 */

const storage = new Map()

global.wx = {
  getStorageSync(key) {
    return storage.has(key) ? storage.get(key) : ''
  },
  setStorageSync(key, value) {
    storage.set(key, value)
  },
  removeStorageSync(key) {
    storage.delete(key)
  },

  request() {
    throw new Error('wx.request 未被本测试 stub —— 请在用例里 spyOn 后再调用')
  },

  __resetStorage() {
    storage.clear()
  },
}
