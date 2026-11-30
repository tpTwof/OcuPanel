// 把 markdown.js 解析出来的块渲染成元素。这里只用 React 元素，
// 不拼 HTML 字符串，模型或用户输入里的标签只会显示成文字。

import { Fragment, useMemo } from 'react'

import { parseMarkdown } from '../markdown.js'

function inlineNodes(tokens) {
  return tokens.map((token, index) => {
    if (token.type === 'strong') return <strong key={index}>{inlineNodes(token.tokens)}</strong>
    if (token.type === 'em') return <em key={index}>{inlineNodes(token.tokens)}</em>
    if (token.type === 'code') return <code key={index}>{token.text}</code>
    return <Fragment key={index}>{token.text}</Fragment>
  })
}

function lineNodes(lines) {
  return lines.map((tokens, index) => (
    <Fragment key={index}>
      {index ? <br /> : null}
      {inlineNodes(tokens)}
    </Fragment>
  ))
}

function Block({ block }) {
  if (block.type === 'heading') {
    return <p className="md-heading" data-level={block.level}>{inlineNodes(block.tokens)}</p>
  }
  if (block.type === 'list') {
    const List = block.ordered ? 'ol' : 'ul'
    return <List>{block.items.map((item, index) => <li key={index}>{lineNodes(item.lines)}</li>)}</List>
  }
  if (block.type === 'code') return <pre><code>{block.text}</code></pre>
  if (block.type === 'quote') return <blockquote>{lineNodes(block.lines)}</blockquote>
  return <p>{lineNodes(block.lines)}</p>
}

/**
 * 按 Markdown 呈现一段文本。
 *
 * @param {{ text: string, className?: string }} props
 */
export default function Markdown({ text, className = '' }) {
  const blocks = useMemo(() => parseMarkdown(text), [text])
  return <div className={className ? `markdown ${className}` : 'markdown'}>
    {blocks.map((block, index) => <Block key={index} block={block} />)}
  </div>
}
