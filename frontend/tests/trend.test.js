// 成长走势的纯函数回归：分组硬约束、数值解析、守恒式（对账恒等式）与禁止判定词。
// 与 calendar.test.js 同一写法：`node --test` 直接 import 源码，不需要 DOM。
import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildGroups, chartText, groupKey, parseNumeric, recorded, sideFilled,
} from '../src/components/eyeRecords/trend.js'

let sequence = 0

/** 构造一条记录：默认是一条字段齐全的学校裸眼五分记录法视力记录。 */
function record(overrides = {}) {
  sequence += 1
  return {
    id: `record-${sequence}`,
    project: 'acuity',
    source: 'school',
    source_name: '示例学校',
    exam_date: '2026-03-12',
    created_at: 1_780_000_000 + sequence,
    updated_at: 1_780_000_000 + sequence,
    revision: 1,
    review: 'confirmed',
    unit: '五分记录法',
    method: null,
    correction: 'uncorrected',
    cycloplegia: null,
    source_text: '虚构样例，仅用于回归',
    eyes: { right: { value: '4.8' }, left: { value: '4.9' } },
    ...overrides,
  }
}

/** 屈光记录：球镜 / 柱镜 / 轴位三项齐全。 */
function refraction(overrides = {}) {
  return record({
    project: 'refraction',
    source: 'clinic',
    source_name: '示例眼科门诊',
    unit: '球镜、柱镜 D，轴位 °',
    correction: null,
    cycloplegia: 'yes',
    eyes: {
      right: { sphere: '-0.50', cylinder: '-0.25', axis: '180' },
      left: { sphere: '-0.25', cylinder: '0.00', axis: '180' },
    },
    ...overrides,
  })
}

/**
 * 对账恒等式：图上记录数 + 未载明记录数 + 未计入走势条数 = 该项目记录总数。
 * `未载明` 由 `recordCount − 已绘制记录数 − 已排除条数` 反解，日期为空的记录
 * 已经算在「未计入走势」里，不会被重复算进「未载明」。
 */
function assertReconciled(records, project = '') {
  const { groups, totalRecords } = buildGroups(records, project)
  let plotted = 0
  let silent = 0
  let excluded = 0
  let counted = 0
  for (const group of groups) {
    assert.equal(
      group.slots + group.notRecorded + group.excluded.length,
      group.recordCount,
      `组 ${group.key} 的记账不平：slots=${group.slots} notRecorded=${group.notRecorded} excluded=${group.excluded.length} recordCount=${group.recordCount}`,
    )
    assert.equal(
      group.notRecorded,
      group.recordCount - group.plottedRecords - group.excluded.length,
      `组 ${group.key} 的「未载明」反解不平`,
    )
    plotted += group.slots
    silent += group.notRecorded
    excluded += group.excluded.length
    counted += group.recordCount
  }
  assert.equal(counted, totalRecords)
  assert.equal(plotted + silent + excluded, totalRecords)
  return { totalRecords, plotted, silent, excluded }
}

test('不同单位 / 不同矫正或散瞳条件各成一组，互不串轴', () => {
  const records = [
    record({ id: 'acuity-five', unit: '五分记录法', correction: 'uncorrected', exam_date: '2026-03-12' }),
    record({
      id: 'acuity-decimal',
      unit: '小数记录法',
      correction: 'corrected',
      exam_date: '2026-05-20',
      eyes: { right: { value: '0.9' }, left: { value: '0.8' } },
    }),
    refraction({ id: 'refraction-mydriatic', unit: '球镜、柱镜 D，轴位 °', cycloplegia: 'yes', exam_date: '2026-04-18' }),
  ]

  const { groups, totalRecords } = buildGroups(records, '')
  assert.equal(totalRecords, 3)
  assert.equal(groups.length, 3)

  assert.deepEqual(
    groups.map((group) => group.key).sort(),
    [
      'acuity|五分记录法|uncorrected',
      'acuity|小数记录法|corrected',
      'refraction|球镜、柱镜 D，轴位 °|yes',
    ].sort(),
  )
  // 每一组里所有记录的分组键都相同：组间没有混进别的条件。
  for (const group of groups) {
    assert.equal(new Set(group.records.map(groupKey)).size, 1, group.key)
    assert.ok(group.records.every((item) => item.project === group.project), group.key)
  }

  const titles = groups.map((group) => group.title)
  assert.ok(titles.includes('视力 · 五分记录法 · 裸眼'), titles.join(' / '))
  assert.ok(titles.includes('视力 · 小数记录法 · 矫正'), titles.join(' / '))
  assert.ok(titles.includes('屈光 · 球镜、柱镜 D，轴位 ° · 散瞳'), titles.join(' / '))
})

test('单位未注明自成一组，不与任何有单位的组并组', () => {
  const records = [
    record({ id: 'no-unit', unit: null }),
    record({ id: 'has-unit', unit: '五分记录法' }),
  ]
  const { groups } = buildGroups(records, 'acuity')
  assert.equal(groups.length, 2)
  // 分组键是 project｜unit｜correction，unit 为 null 时该段为空串。
  assert.deepEqual(
    groups.map((group) => group.key).sort(),
    ['acuity||uncorrected', 'acuity|五分记录法|uncorrected'],
  )
  const noUnit = groups.find((group) => group.key === 'acuity||uncorrected')
  assert.equal(noUnit.title, '视力 · 单位未注明 · 裸眼')
  assert.equal(noUnit.recordCount, 1)
})

test('只把单个数值当作可解析：区间、比较符、科学计数、全角、非字符串都不解析', () => {
  // 可解析：返回数值本身。不剥单位、不做全角转半角、不取区间中点。
  for (const [raw, expected] of [
    ['4.8', 4.8], ['-0.50', -0.5], ['+1.25', 1.25], ['23.10', 23.1], ['0', 0],
    [' 4.8 ', 4.8], [' 1.0 ', 1], ['+2', 2],
  ]) {
    assert.equal(parseNumeric(raw), expected, `应解析为 ${expected}：${raw}`)
  }
  // 不解析：区间、比较符、带单位、科学计数法、全角数字、占位串、任何非字符串入参。
  for (const raw of [
    '0.8-1.0', '<0.1', '≥0.8', '≥1.0', '0.00 D', '约0.3', '.5', '1e2', '１.０',
    '未注明', '未填', '不详', '—', '', null, undefined, 0.8, true,
  ]) {
    assert.equal(parseNumeric(raw), null, `不应解析：${String(raw)}`)
  }
})

test('未载明的固定占位串清单：9 个占位串一律按「没填」处理，不当作读不懂', () => {
  // 与 trend.js 的 PLACEHOLDERS 一一对应：往清单里加词或删词，这条都会挂。
  const placeholders = ['未注明', '未填', '未载明', '未记录', '不详', '—', '-', '/', '／']
  assert.equal(placeholders.length, 9)
  for (const raw of placeholders) {
    assert.equal(recorded(raw), false, `应视为未载明：${raw}`)
    // 前后带空格同样按占位串处理（比对前会 trim）。
    assert.equal(recorded(`  ${raw} `), false, `带空格的占位串也应视为未载明：${raw}`)
  }
  assert.equal(recorded(''), false)
  assert.equal(recorded(null), false)
  assert.equal(recorded(undefined), false)
  // 家长真抄了数（包括 0）就算载明。
  assert.equal(recorded('0.8'), true)
  assert.equal(recorded('0'), true)
})

test('对账行文案与 silent 计数一致：为 0 时不出现「另有 N 条」', () => {
  const withSilent = record({
    id: 'silent-1', exam_date: '2026-03-01', eyes: { right: { value: '未注明' }, left: { value: '未填' } },
  })
  const plotted = record({ id: 'plotted-1', exam_date: '2026-03-02' })

  const [mixed] = buildGroups([withSilent, plotted], 'acuity').groups
  assert.equal(mixed.notRecorded, 1)
  assert.ok(chartText(mixed).includes('另有 1 条记录该项未载明'), chartText(mixed))

  const [clean] = buildGroups([plotted], 'acuity').groups
  assert.equal(clean.notRecorded, 0)
  assert.equal(chartText(clean).includes('另有 '), false, chartText(clean))
})

test('不可解析的值进「未计入走势」清单，占位串只算未载明、不进清单', () => {
  const unparsable = record({
    id: 'both-unparsable',
    exam_date: '2026-03-01',
    eyes: { right: { value: '0.8-1.0' }, left: { value: '<0.1' } },
  })
  const placeholder = record({
    id: 'both-placeholder',
    exam_date: '2026-03-02',
    eyes: { right: { value: '未注明' }, left: { value: '未填' } },
  })
  const oneSideUnparsable = record({
    id: 'one-side-unparsable',
    exam_date: '2026-03-03',
    eyes: { right: { value: '约0.3' }, left: { value: '4.9' } },
  })
  const usable = record({ id: 'usable', exam_date: '2026-03-04' })

  const { groups } = buildGroups([unparsable, placeholder, oneSideUnparsable, usable], 'acuity')
  assert.equal(groups.length, 1)
  const [group] = groups

  const excludedIds = group.excluded.map((item) => item.record_id)
  assert.deepEqual(excludedIds, ['both-unparsable'], `未计入清单：${excludedIds.join(',')}`)
  assert.equal(group.excluded[0].reason, 'unparsable')
  // 原串要显示给家长看，不能被改写或补零。
  assert.equal(group.excluded[0].raw, '0.8-1.0 / <0.1')

  // 占位串：不画点，也不进清单，只在对账行里以「未载明」出现。
  assert.ok(!excludedIds.includes('both-placeholder'))
  assert.equal(group.points.filter((point) => point.record_id === 'both-placeholder').length, 0)
  assert.equal(group.notRecorded, 1)

  // 只一侧可解析：只画可解析的那一侧，整条记录计入本组且不进清单。
  assert.ok(!excludedIds.includes('one-side-unparsable'))
  const oneSide = group.points.filter((point) => point.record_id === 'one-side-unparsable')
  assert.equal(oneSide.length, 1)
  assert.equal(oneSide[0].eye, 'left')

  assert.equal(group.recordCount, 4)
  // 未计入清单的那条不算「图上记录数」：4 条里 1 条进清单、1 条未载明、2 条画点。
  assert.equal(group.slots, 2)
  assert.equal(group.notRecorded + group.excluded.length + group.slots, group.recordCount)
})

test('恒等式：图上记录数 + 未载明 + 未计入 = 该项目记录总数（三种输入）', () => {
  // ① 有「未注明」
  const withPlaceholders = assertReconciled([
    record({ id: 'p1', exam_date: '2026-03-01' }),
    record({ id: 'p2', exam_date: '2026-03-02' }),
    record({ id: 'p3', exam_date: '2026-03-03', eyes: { right: { value: '未注明' }, left: { value: '—' } } }),
  ])
  assert.equal(withPlaceholders.totalRecords, 3)
  assert.equal(withPlaceholders.plotted, 2)
  assert.equal(withPlaceholders.silent, 1)
  assert.equal(withPlaceholders.excluded, 0)

  // ② 有日期为空
  const withUndated = assertReconciled([
    record({ id: 'd1', exam_date: '2026-03-01' }),
    record({ id: 'd2', exam_date: null }),
    record({ id: 'd3', exam_date: null, eyes: { right: { value: '0.8-1.0' }, left: { value: '4.9' } } }),
  ])
  assert.equal(withUndated.totalRecords, 3)
  assert.equal(withUndated.plotted, 1)
  assert.equal(withUndated.silent, 0)
  // 日期为空一律进清单，即使数值本身能解析。
  assert.equal(withUndated.excluded, 2)

  // ③ 两者都有，且跨两个项目
  const mixed = assertReconciled([
    record({ id: 'm1', exam_date: '2026-03-01' }),
    record({ id: 'm2', exam_date: null }),
    record({ id: 'm3', exam_date: '2026-03-03', eyes: { right: { value: '未注明' }, left: { value: '未注明' } } }),
    record({ id: 'm4', exam_date: '2026-03-04', eyes: { right: { value: '<0.1' }, left: { value: '？' } } }),
    record({ id: 'm5', exam_date: '2026-03-05', eyes: { right: { value: '4.6' }, left: { value: '4.7' } } }),
    refraction({ id: 'm6', exam_date: '2026-04-18' }),
  ])
  assert.equal(mixed.totalRecords, 6)
  assert.equal(mixed.plotted, 3)
  assert.equal(mixed.silent, 1)
  assert.equal(mixed.excluded, 2)
  assert.equal(mixed.plotted + mixed.silent + mixed.excluded, mixed.totalRecords)
})

test('只有一侧眼有数据时只画那一侧，不补另一侧', () => {
  const onlyRight = record({ id: 'only-right', exam_date: '2026-03-01', eyes: { right: { value: '4.8' } } })
  const { groups } = buildGroups([onlyRight], 'acuity')
  assert.equal(groups.length, 1)
  const [group] = groups
  assert.equal(group.points.length, 1)
  assert.equal(group.points[0].eye, 'right')
  assert.equal(group.points.some((point) => point.eye === 'left'), false)
  assert.equal(sideFilled(onlyRight, 'right'), true)
  assert.equal(sideFilled(onlyRight, 'left'), false)
  // 不补的代价只是少一个点，不产生「未载明」也不进清单。
  assert.equal(group.notRecorded, 0)
  assert.equal(group.excluded.length, 0)
})

test('日期为空的记录不绘制，只进「未计入走势」并标日期待核对', () => {
  const undated = record({ id: 'undated', exam_date: null })
  const { groups, totalRecords } = buildGroups([undated], 'acuity')
  assert.equal(totalRecords, 1)
  assert.equal(groups.length, 1)
  const [group] = groups
  assert.equal(group.points.length, 0)
  assert.equal(group.excluded.length, 1)
  assert.equal(group.excluded[0].reason, 'date_pending')
  assert.equal(group.excluded[0].exam_date, null)
  assert.equal(group.excluded[0].record_id, 'undated')
})

test('走势区渲染出的文本不含任何判定性词汇', () => {
  const FORBIDDEN = [
    // 增量需求 §5 第 3 条与接口文档列出的禁用词
    '正常', '异常', '达标', '不达标', '偏低', '偏高', '好转', '恶化',
    '参考区间', '建议复查', '需复查', '预测', '外推',
    // 同类判定语的补充（缺失/警示/风险/诊断/严重等）
    '缺失', '警示', '风险', '建议', '诊断', '严重',
  ]
  // 反例提醒：矫正 / 未散瞳 / 屈光 / 球镜 是合法条件标签，不能当禁词，
  // 否则用例会假失败（见下一条断言）。
  const LEGITIMATE_LABELS = ['矫正', '未散瞳', '屈光', '球镜']
  const records = [
    record({ id: 'v1', exam_date: '2026-03-01' }),
    record({ id: 'v2', exam_date: '2026-03-02', eyes: { right: { value: '未注明' }, left: { value: '4.7' } } }),
    record({ id: 'v3', exam_date: '2026-03-03', eyes: { right: { value: '0.8-1.0' }, left: { value: '<0.1' } } }),
    record({ id: 'v4', exam_date: null }),
    refraction({ id: 'v5', exam_date: '2026-04-18' }),
  ]
  const { groups } = buildGroups(records, '')
  assert.ok(groups.length >= 2, `应至少有两个分组，实际 ${groups.length}`)

  for (const group of groups) {
    const texts = [chartText(group)]
    // 屈光可切换到柱镜，切换后的文本同样不得出现判定词。
    if (group.project === 'refraction') texts.push(chartText(group, 'cylinder'))
    for (const text of texts) {
      for (const word of FORBIDDEN) {
        assert.equal(text.includes(word), false, `「${group.key}」出现了「${word}」：${text}`)
      }
    }
  }

  // 合法标签必须真的出现在标题里，否则上一条的「零命中」可能是因为根本没渲染标题。
  const titles = groups.map((group) => group.title).join(' ')
  assert.ok(LEGITIMATE_LABELS.some((label) => titles.includes(label)), titles)
  assert.ok(titles.includes('散瞳'), titles)
})
