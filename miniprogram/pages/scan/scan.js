const isbnService = require('../../services/isbn.js')
const bookRepo = require('../../services/bookRepo.js')

Page({
  data: {
    scanning: false,
    candidate: null,
    coverFailed: false,
    manualIsbnInput: '',
    manualBookMode: false,
    manualBook: null
  },

  onScan() {
    wx.scanCode({
      scanType: ['barCode'],
      success: (res) => {
        const isbn = (res.result || '').trim()
        this.handleIsbn(isbn)
      },
      fail: (err) => {
        if (err.errMsg && err.errMsg.includes('cancel')) return
        wx.showToast({ title: '扫码失败', icon: 'none' })
      }
    })
  },

  onManualIsbnInput(e) {
    this.setData({ manualIsbnInput: e.detail.value })
  },

  onSubmitManualIsbn() {
    const isbn = this.data.manualIsbnInput.trim()
    if (!isbn) {
      wx.showToast({ title: '请输入 ISBN', icon: 'none' })
      return
    }
    this.handleIsbn(isbn)
  },

  async handleIsbn(isbn) {
    if (!/^\d{10}(\d{3})?$/.test(isbn)) {
      wx.showToast({ title: 'ISBN 格式不正确', icon: 'none' })
      return
    }

    if (await bookRepo.has(isbn)) {
      wx.showToast({ title: '这本书已在藏书里', icon: 'none' })
      return
    }

    this.setData({ scanning: true })
    try {
      const meta = await isbnService.query(isbn)
      if (!meta) {
        this.setData({
          manualBookMode: true,
          manualBook: { isbn, title: '', author: '', publisher: '', publishDate: '' }
        })
        return
      }
      this.setData({ candidate: meta, coverFailed: false })
    } catch (err) {
      console.error(err)
      wx.showToast({ title: '查询失败：' + err.message, icon: 'none' })
    } finally {
      this.setData({ scanning: false })
    }
  },

  async onConfirm() {
    const { candidate } = this.data
    if (!candidate) return
    try {
      await bookRepo.add({ ...candidate, scannedAt: Date.now() })
      wx.showToast({ title: '已录入', icon: 'success' })
      this.setData({ candidate: null, coverFailed: false, manualIsbnInput: '' })
    } catch (err) {
      wx.showToast({ title: '录入失败：' + err.message, icon: 'none' })
    }
  },

  onCancel() {
    this.setData({ candidate: null, coverFailed: false })
  },

  onCoverError() {
    this.setData({ coverFailed: true })
  },

  onManualBookField(e) {
    const field = e.currentTarget.dataset.field
    this.setData({ [`manualBook.${field}`]: e.detail.value })
  },

  async onManualBookConfirm() {
    const { manualBook } = this.data
    if (!manualBook.title.trim()) {
      wx.showToast({ title: '至少填写书名', icon: 'none' })
      return
    }
    const book = {
      isbn: manualBook.isbn,
      title: manualBook.title.trim(),
      author: manualBook.author.trim(),
      publisher: manualBook.publisher.trim(),
      publishDate: manualBook.publishDate.trim(),
      cover: '',
      scannedAt: Date.now()
    }
    try {
      await bookRepo.add(book)
      wx.showToast({ title: '已录入', icon: 'success' })
      this.setData({ manualBookMode: false, manualBook: null, manualIsbnInput: '' })
    } catch (err) {
      wx.showToast({ title: '录入失败：' + err.message, icon: 'none' })
    }
  },

  onManualBookCancel() {
    this.setData({ manualBookMode: false, manualBook: null })
  }
})
