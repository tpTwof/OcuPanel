import { useRef } from 'react'

import { CHAT_ACCEPT } from '../../uploads.js'

export default function AttachmentPicker({ busy, onUpload }) {
  const picker = useRef(null)
  return <>
    <input type="file" ref={picker} hidden multiple accept={CHAT_ACCEPT}
      onChange={(event) => {
        const files = Array.from(event.target.files)
        event.target.value = ''
        if (files.length) void onUpload(files)
      }} />
    <button type="button" className="chat-upload" disabled={busy} onClick={() => picker.current.click()}
      aria-label="上传文件（可多选）" title="上传文档或图片（可多选）">
      <span aria-hidden="true">+</span>
    </button>
  </>
}
