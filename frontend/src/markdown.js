// 把回复和摘要切成 Markdown 小块，交给 components/Markdown.jsx 渲染。
//
// 只认最基本的语法：标题、无序/有序列表、引用、代码块、**粗体**、*斜体*、`行内代码`。
// 不解析 HTML，也不解析链接——解析结果里只有文字和块结构，渲染时不使用
// dangerouslySetInnerHTML，所以模型输出里的尖括号只会当文字显示。

const FENCE = /^```\s*[\w+-]*\s*$/
const HEADING = /^(#{1,6})\s+(.*)$/
const BULLET = /^[-*+]\s+(.*)$/
const ORDERED = /^(\d{1,3})[.)]\s+(.*)$/
const QUOTE = /^>\s?(.*)$/
const INLINE = /\*\*[^*\n]+\*\*|`[^`\n]+`|\*[^\s*][^*\n]*\*/

function startsBlock(line) {
  return FENCE.test(line) || HEADING.test(line) || BULLET.test(line)
    || ORDERED.test(line) || QUOTE.test(line)
}

/** 行内标记，返回文字与粗体/斜体/行内代码的混合片段。 */
export function parseInline(text) {
  const tokens = []
  let rest = String(text ?? '')
  while (rest) {
    const match = INLINE.exec(rest)
    if (!match) {
      tokens.push({ type: 'text', text: rest })
      break
    }
    if (match.index > 0) tokens.push({ type: 'text', text: rest.slice(0, match.index) })
    const raw = match[0]
    if (raw.startsWith('**')) tokens.push({ type: 'strong', tokens: parseInline(raw.slice(2, -2)) })
    else if (raw.startsWith('`')) tokens.push({ type: 'code', text: raw.slice(1, -1) })
    else tokens.push({ type: 'em', tokens: parseInline(raw.slice(1, -1)) })
    rest = rest.slice(match.index + raw.length)
  }
  return tokens
}

/**
 * 块级解析。段落和列表项保留原来的换行（每条一个 `lines`），
 * 因为中文回复里的单换行是作者刻意断的行，不能当成空格吞掉。
 */
export function parseMarkdown(text) {
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n')
  const blocks = []
  let cursor = 0

  while (cursor < lines.length) {
    const line = lines[cursor]
    if (!line.trim()) {
      cursor += 1
      continue
    }

    if (FENCE.test(line)) {
      const body = []
      cursor += 1
      while (cursor < lines.length && !FENCE.test(lines[cursor])) {
        body.push(lines[cursor])
        cursor += 1
      }
      cursor += 1 // 跳过收尾的 ```；流式回复没有收尾时直接结束。
      blocks.push({ type: 'code', text: body.join('\n') })
      continue
    }

    const heading = HEADING.exec(line)
    if (heading) {
      blocks.push({ type: 'heading', level: heading[1].length, tokens: parseInline(heading[2].trim()) })
      cursor += 1
      continue
    }

    const bullet = BULLET.exec(line)
    const ordered = bullet ? null : ORDERED.exec(line)
    if (bullet || ordered) {
      const isOrdered = Boolean(ordered)
      const items = []
      while (cursor < lines.length) {
        const current = lines[cursor]
        const item = isOrdered ? ORDERED.exec(current) : BULLET.exec(current)
        if (item) {
          items.push({ lines: [parseInline((isOrdered ? item[2] : item[1]).trim())] })
          cursor += 1
        } else if (!current.trim() || startsBlock(current)) {
          break
        } else {
          items[items.length - 1].lines.push(parseInline(current.trim()))
          cursor += 1
        }
      }
      blocks.push({ type: 'list', ordered: isOrdered, items })
      continue
    }

    if (QUOTE.test(line)) {
      const quoted = []
      while (cursor < lines.length) {
        const matched = QUOTE.exec(lines[cursor])
        if (!matched) break
        quoted.push(parseInline(matched[1]))
        cursor += 1
      }
      blocks.push({ type: 'quote', lines: quoted })
      continue
    }

    const paragraph = []
    while (cursor < lines.length && lines[cursor].trim() && !startsBlock(lines[cursor])) {
      paragraph.push(parseInline(lines[cursor].trim()))
      cursor += 1
    }
    blocks.push({ type: 'paragraph', lines: paragraph })
  }

  return blocks
}
