const bookRepo = require('../../services/bookRepo.js')

Page({
  data: {
    books: [],
    loaded: false
  },

  async onShow() {
    const books = await bookRepo.list()
    this.setData({ books, loaded: true })
  },

  goScan() {
    wx.switchTab({ url: '/pages/scan/scan' })
  },

  onItemCoverError(e) {
    const idx = e.currentTarget.dataset.index
    this.setData({ [`books[${idx}].coverFailed`]: true })
  }
})
