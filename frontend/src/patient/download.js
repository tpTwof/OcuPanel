// 触发浏览器下载。先插进 DOM 再点击、撤销 objectURL 延后，
// 否则 Firefox / 部分 Safari 会把刚发起的下载掐断。

const REVOKE_DELAY_MS = 30_000

export function downloadBlob(fileName, blob) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), REVOKE_DELAY_MS)
}
