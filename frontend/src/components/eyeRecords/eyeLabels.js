// 眼健康档案与成长册共用的中文标签：同一个后端枚举只在这里写一次。
// 只有纯数据与 Set，可被 `node --test` 直接导入。

export const EYES = { right: '右眼', left: '左眼' }

export const SOURCES = { school: '学校筛查', clinic: '医疗机构检查', other: '其他来源' }

/** 核对状态：档案与成长册统一成同一套字样，避免同一后端值在两页显示不同。 */
export const REVIEW = { confirmed: '已核对原文', pending: '待核对', laterality_conflict: '眼别冲突，待核对原文' }

/** 矫正状态（视力用）：值是完整说法，页面不要再拼「矫正」两个字。 */
export const CORRECTION = { uncorrected: '裸眼', corrected: '矫正' }

/** 散瞳情况（屈光用）：字段值本身是完整说法。 */
export const CYCLOPLEGIA = { yes: '已散瞳', no: '未散瞳' }

/** 走势分组标题用短写法，避免出现「散瞳 已散瞳」这种半句话。 */
export const CYCLOPLEGIA_TITLE = { yes: '散瞳', no: '未散瞳' }

/** 原文里表示「没写」的占位串：档案判定与走势图共用同一份白名单。 */
export const PLACEHOLDERS = new Set(['未注明', '未填', '未载明', '未记录', '不详', '—', '-', '/', '／'])
