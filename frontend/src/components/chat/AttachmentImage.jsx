// 附件的缩略图：附件字节要带登录凭据取，浏览器不能直接把 URL 交给 <img>，
// 所以这里先 fetch 成 Blob 再转成 object URL，卸载时回收。

import { useEffect, useState } from 'react'

import { fetchAttachmentBlob } from '../../api.js'

const blobs = new Map() // attachment_id -> Promise<Blob>，同一张图在多处出现时只取一次

function loadBlob(attachmentId) {
  if (!blobs.has(attachmentId)) blobs.set(attachmentId, fetchAttachmentBlob(attachmentId))
  return blobs.get(attachmentId)
}

export default function AttachmentImage({ attachment }) {
  const [url, setUrl] = useState('')
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    let objectUrl = ''
    setUrl('')
    setFailed(false)
    loadBlob(attachment.attachment_id)
      .then((blob) => {
        if (!active) return
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch(() => {
        // 取不到就退回文件名，不能让气泡里留一个破图标；同时清掉缓存，下次还能重试。
        blobs.delete(attachment.attachment_id)
        if (active) setFailed(true)
      })
    return () => {
      active = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [attachment.attachment_id])

  if (failed) {
    return <span className="chat-attachment-file">
      <span className="chat-attachment-kind" aria-hidden="true">IMG</span>
      <span className="chat-attachment-name">{attachment.file_name}</span>
    </span>
  }
  if (!url) return <span className="chat-attachment-placeholder" aria-hidden="true" />
  return <img className="chat-attachment-image" src={url} alt={attachment.file_name} loading="lazy" />
}
