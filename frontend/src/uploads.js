// 附件上传的硬性上限与聊天入口接受的文件类型。
// 客户端只做「提前拦住明显不合适的文件」，页数、魔数与内容仍由后端校验。

export const MAX_FILES = 10
export const MAX_FILE_BYTES = 10 * 1024 * 1024
export const MAX_TOTAL_BYTES = 25 * 1024 * 1024
export const MAX_FILE_MIB = Math.round(MAX_FILE_BYTES / 1024 / 1024)
export const CHAT_ACCEPT = '.pdf,.docx,.txt,.md,.csv,.jpg,.jpeg,.png'

/** 聊天多选上传：数量、单个大小与合计大小。返回空串表示通过。 */
export function chatFilesError(files) {
  if (!files?.length) return '请先选择文件。'
  if (files.length > MAX_FILES) return `每次最多 ${MAX_FILES} 个文件。`
  if (files.some((file) => file.size > MAX_FILE_BYTES)) {
    return `单个文件不能超过 ${MAX_FILE_MIB} MiB。`
  }
  if (files.reduce((total, file) => total + file.size, 0) > MAX_TOTAL_BYTES) {
    return `合计不能超过 ${Math.round(MAX_TOTAL_BYTES / 1024 / 1024)} MiB。`
  }
  return ''
}
