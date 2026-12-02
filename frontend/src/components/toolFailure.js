import { t } from '../i18n.js'

// 工具页共用的失败文案：404 与 401 说清楚，其它用服务端 detail。
// 只做翻译，不改错误类型——需要区分 401 的页面仍然自己判断。

export function failureText(failure, { notFound = t('当前无法打开。') } = {}) {
  if (failure?.status === 404) return notFound
  if (failure?.status === 401) return t('登录已过期，请重新登录。')
  return failure?.message || t('当前无法打开，请稍后重试。')
}
