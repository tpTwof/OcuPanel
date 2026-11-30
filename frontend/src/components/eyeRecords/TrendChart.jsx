// 走势图：手写 SVG，无图表库。单色（currentColor），眼别用形状区分。
// 组间不连线、不共享横轴、不做单位换算；不可解析与缺日期一律不画。

import { useMemo, useState } from 'react'
import {
  CHART, EYE_ORDER, REASONS, axisTicks, buildGroups, metricView, pointLabel, scaleOf,
} from './trend.js'
import { EYES, REVIEW, SOURCES, formatDateTime } from './examDetails.js'

const METRICS = [
  { key: 'sphere', label: '球镜' },
  { key: 'cylinder', label: '柱镜' },
]

function segmentsOf(points, eye) {
  const series = points.filter((point) => point.eye === eye).sort((a, b) => a.index - b.index)
  const segments = []
  let current = []
  let previous = null
  for (const point of series) {
    if (previous !== null && point.index !== previous + 1) {
      if (current.length) segments.push(current)
      current = []
    }
    current.push(point)
    previous = point.index
  }
  if (current.length) segments.push(current)
  return segments
}

function Plot({ group, view, selected, onSelect }) {
  const { width, height, pad } = CHART
  const plotW = width - pad.left - pad.right
  const plotH = height - pad.top - pad.bottom
  const scale = scaleOf(view.values)
  const n = view.slots
  const xOf = (index) => pad.left + (n === 1 ? plotW / 2 : (plotW * index) / (n - 1))
  const yOf = (value) => pad.top + plotH - ((value - scale.min) / (scale.max - scale.min)) * plotH
  const ticks = axisTicks(view.values)
  const slots = new Map()
  for (const point of view.points) {
    if (!slots.has(point.index)) slots.set(point.index, point.exam_date || '')
  }
  return (
    <svg className="tool-trend-svg" viewBox={`0 0 ${width} ${height}`} role="img"
      aria-label={`${group.title}，共 ${view.points.length} 个数据点`}>
      <g className="tool-trend-grid" aria-hidden="true">
        {ticks.map((label, index) => {
          const y = pad.top + (plotH * index) / (ticks.length - 1)
          return (
            <g key={label + index}>
              <line x1={pad.left} y1={y} x2={pad.left + plotW} y2={y} />
              <text x={pad.left - 6} y={y + 3} textAnchor="end">{label}</text>
            </g>
          )
        })}
      </g>
      <g className="tool-trend-axis" aria-hidden="true">
        {[...slots.entries()].map(([index, date]) => (
          <text key={index} x={xOf(index)} y={pad.top + plotH + 14} textAnchor="middle">
            {date.slice(5)}
          </text>
        ))}
      </g>
      <g className="tool-trend-lines">
        {EYE_ORDER.map((eye) => segmentsOf(view.points, eye)
          .filter((segment) => segment.length > 1)
          .map((segment) => (
            <polyline key={`${eye}-${segment[0].record_id}`}
              points={segment.map((point) => `${xOf(point.index)},${yOf(point.value)}`).join(' ')} />
          )))}
      </g>
      <g className="tool-trend-points">
        {view.points.map((point) => {
          const label = pointLabel(point)
          const cx = xOf(point.index)
          const cy = yOf(point.value)
          const active = selected?.record_id === point.record_id && selected?.eye === point.eye
          return (
            <g key={`${point.record_id}-${point.eye}`} role="button" tabIndex={0} aria-label={label}
              aria-pressed={active} className={active ? 'is-active' : undefined}
              onClick={() => onSelect(active ? null : point)}
              onKeyDown={(event) => {
                if (event.key !== 'Enter' && event.key !== ' ') return
                event.preventDefault()
                onSelect(active ? null : point)
              }}>
              <circle cx={cx} cy={cy} r="12" className="tool-trend-hit" />
              {point.eye === 'right'
                ? <circle cx={cx} cy={cy} r="4" className="tool-trend-dot" />
                : <circle cx={cx} cy={cy} r="4" className="tool-trend-ring" />}
              <title>{label}</title>
            </g>
          )
        })}
      </g>
    </svg>
  )
}

function PointDetail({ record, point }) {
  if (!record || !point) return null
  const modified = record.updated_at && record.updated_at !== record.created_at
  return (
    <div className="tool-trend-detail" role="status">
      <p><strong>{EYES[point.eye]}</strong> 原始数值 {point.raw}</p>
      <p className="tool-note">
        {record.exam_date || '日期待核对'} / {SOURCES[record.source] || '来源未注明'}
        {record.source_name ? `（${record.source_name}）` : ''} / {REVIEW[record.review] || '核对状态未注明'}
        {modified ? ` / 修改于 ${formatDateTime(record.updated_at)}` : ''}
      </p>
    </div>
  )
}

function AxisTable({ group }) {
  return (
    <table className="exam-table tool-trend-table">
      <caption className="tool-note">轴位只在这里按记录列出，不进折线</caption>
      <thead>
        <tr><th scope="col">检查日期</th><th scope="col">右眼轴位</th><th scope="col">左眼轴位</th></tr>
      </thead>
      <tbody>
        {group.records.map((record) => (
          <tr key={record.id}>
            <th scope="row">{record.exam_date || '日期待核对'}</th>
            <td>{record.eyes?.right?.axis || '未载明'}</td>
            <td>{record.eyes?.left?.axis || '未载明'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function TrendGroup({ group, open }) {
  const [expanded, setExpanded] = useState(open)
  const [metric, setMetric] = useState(group.metric)
  const [selected, setSelected] = useState(null)
  const view = useMemo(() => metricView(group, metric), [group, metric])
  const recordsById = useMemo(
    () => new Map(group.records.map((record) => [record.id, record])), [group.records],
  )

  return (
    <details className="tool-trend-group" open={expanded}
      onToggle={(event) => setExpanded(event.currentTarget.open)}>
      <summary>{group.title}（{view.points.length} 点）</summary>
      {group.project === 'refraction' ? (
        <div className="tool-actions" role="group" aria-label="选择要显示的指标">
          {METRICS.map((item) => (
            <button key={item.key} type="button" className="button tool-secondary"
              aria-pressed={metric === item.key}
              onClick={() => { setMetric(item.key); setSelected(null) }}>
              {item.label}
            </button>
          ))}
        </div>
      ) : null}
      {view.points.length ? (
        <>
          <p className="tool-note">● 右眼（实心）　○ 左眼（空心）</p>
          <Plot group={group} view={view} selected={selected} onSelect={setSelected} />
          <PointDetail record={selected ? recordsById.get(selected.record_id) : null} point={selected || {}} />
          <ul className="tool-trend-list">
            {view.points.map((point) => (
              <li key={`${point.record_id}-${point.eye}`}>
                <button type="button" className="button tool-secondary"
                  aria-pressed={selected?.record_id === point.record_id && selected?.eye === point.eye}
                  onClick={() => setSelected(point)}>
                  {pointLabel(point)}
                </button>
              </li>
            ))}
          </ul>
        </>
      ) : <p className="tool-note">这一组还没有可画出的数值。</p>}
      {/* 对账行：图上点数少于记录条数时，把「该项根本没抄到数值」的那部分说清楚。
          只做陈述，不带判断词；数值为 0 时不渲染。数量取 view.silent，
          它已排除「未计入走势」清单里的记录（见 trend.js metricView 的恒等式）。 */}
      {view.silent ? (
        <p className="tool-note">另有 {view.silent} 条记录该项未载明</p>
      ) : null}
      {group.project === 'refraction' ? <AxisTable group={group} /> : null}
      {view.excluded.length ? (
        <div className="tool-trend-excluded">
          <h4>未计入走势（{view.excluded.length} 条）</h4>
          <ul>
            {view.excluded.map((item) => (
              <li key={`${item.record_id}-${item.reason}`}>
                {item.reason === 'date_pending'
                  ? `日期待核对 / 原始数值 ${item.raw || '未载明'}`
                  : `${item.exam_date} / 原始数值 ${item.raw || '未载明'} / ${REASONS[item.reason]}`}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </details>
  )
}

export default function TrendChart({ records, project = '' }) {
  const { groups } = useMemo(() => buildGroups(records, project), [records, project])
  return (
    <section className="tool-trend tool-no-print" aria-labelledby="growth-trend-title">
      <h2 id="growth-trend-title">同类检查的走势</h2>
      <p className="tool-note">只显示记录里的原始数值，不作判断</p>
      <p className="tool-note">走势只在屏幕上查看，打印件为逐条原文。</p>
      {groups.length ? groups.map((group, index) => (
        <TrendGroup key={group.key} group={group} open={groups.length <= 3 || index === 0} />
      )      ) : <p className="tool-note">这个项目还没有可用于走势的记录</p>}
    </section>
  )
}
