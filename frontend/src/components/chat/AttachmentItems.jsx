import { t } from '../../i18n.js'
// 一组附件：图片显示缩略图，文档显示类型角标 + 文件名。
// 传了 onRemove 就变成输入框里的草稿，鼠标悬停或键盘聚焦时出现移除键。

import { attachmentKind, attachmentLabel } from '../../patient/attachments.js'
import AttachmentImage from './AttachmentImage.jsx'

function Item({ attachment }) {
  if (attachmentKind(attachment.file_name) === 'image') {
    return <AttachmentImage attachment={attachment} />
  }
  return <span className="chat-attachment-file">
    <span className="chat-attachment-kind" aria-hidden="true">{attachmentLabel(attachment.file_name)}</span>
    <span className="chat-attachment-name">{attachment.file_name}</span>
  </span>
}

export default function AttachmentItems({ items, className = '', onRemove, disabled = false }) {
  if (!items?.length) return null
  return <div className={className ? `chat-attachment-items ${className}` : 'chat-attachment-items'}>
    {items.map((item) => (onRemove
      ? <div className="chat-draft" key={item.attachment_id}>
        <Item attachment={item} />
        <button type="button" className="chat-draft-remove" disabled={disabled}
          aria-label={t('移除附件：{v1}', { v1: item.file_name })} title={t('移除')}
          onClick={() => onRemove(item)}>
          <span aria-hidden="true">×</span>
        </button>
      </div>
      : <div className="chat-attachment-item" key={item.attachment_id}>
        <Item attachment={item} />
      </div>))}
  </div>
}
