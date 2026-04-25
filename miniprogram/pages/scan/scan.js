const isbnService = require('../../services/isbn.js')
const bookRepo = require('../../services/bookRepo.js')

Page({
  data: {
    scanning: false,
    candidate: null,
    coverFailed: false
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
        wx.showToast({ title: '未找到此 ISBN（手动补全 Step 5 上线）', icon: 'none' })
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
      this.setData({ candidate: null, coverFailed: false })
    } catch (err) {
      wx.showToast({ title: '录入失败：' + err.message, icon: 'none' })
    }
  },

  onCancel() {
    this.setData({ candidate: null, coverFailed: false })
  },

  onCoverError() {
    this.setData({ coverFailed: true })
  }
})
