// 建计划与重新规划共用的「依据记录」状态：勾选、逐条抄录、来源与 advice 组装。
// 勾选时留下的记录快照用于 401 被动登出后仍能显示已选的记录，草稿不丢。

import { useState } from 'react'

import { MAX_BASIS_EXAMS, buildAdvice, visibleRecords } from './planText.js'

/**
 * @param {Array<object>} records 当前孩子的检查记录
 */
export function useExamBasis(records) {
  const [picked, setPicked] = useState([])
  const [snapshots, setSnapshots] = useState({})
  const [quotes, setQuotes] = useState({})
  const [sources, setSources] = useState({})

  const resolve = (id) => records.find((exam) => exam.id === id) || snapshots[id] || null
  const toggle = (id) => {
    const exam = records.find((item) => item.id === id)
    if (exam) setSnapshots((previous) => ({ ...previous, [id]: exam }))
    setPicked((previous) => (
      previous.includes(id)
        ? previous.filter((value) => value !== id)
        : (previous.length >= MAX_BASIS_EXAMS ? previous : [...previous, id])
    ))
  }

  return {
    picked,
    quotes,
    sources,
    resolve,
    toggle,
    basisRecords: visibleRecords(records, picked, snapshots),
    setQuote: (id, value) => setQuotes((previous) => ({ ...previous, [id]: value })),
    setSource: (id, value) => setSources((previous) => ({ ...previous, [id]: value })),
    advice: () => buildAdvice({ picked, quotes, sources, resolve }),
  }
}
