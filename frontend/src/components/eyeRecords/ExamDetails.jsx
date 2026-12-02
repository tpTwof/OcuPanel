import { formatCalendarDate } from '../../patient/formatTime.js'
import { t } from '../../i18n.js'
import { CORRECTION, CYCLOPLEGIA, EYES, PROJECTS, REVIEW, SOURCES, formatDateTime } from './examDetails.js'
import { sideFilled } from './trend.js'

export function ExamSource({ record }) {
  return (
    <p className="tool-note">
      {formatCalendarDate(record.exam_date) || t('日期待核对')} / {t(SOURCES[record.source])}
      {record.source_name ? `（${record.source_name}）` : ''}
    </p>
  )
}

/** 录入时间与修改时间：两者相同（从未改过）时只显示录入时间。 */
function Edited({ record }) {
  const created = formatDateTime(record.created_at)
  const modified = record.updated_at && record.updated_at !== record.created_at
  return (
    <>{t('/ 录入于') + ' '}{created}
      {modified ? t(' / 修改于 {v1}', { v1: formatDateTime(record.updated_at) }) : null}
    </>
  )
}

export default function ExamDetails({ record, print = false }) {
  const project = PROJECTS[record.project]
  const review = REVIEW[record.review]
  const original = <p className="tool-original">{record.source_text}</p>
  return (
    <>
      <p className="tool-note">{t('个人抄录 /') + ' '}{t(review)}
        {!print ? <> <Edited record={record} /></> : null}
      </p>
      {record.review !== 'laterality_conflict' ? (
        <>
          <p className="tool-note">
            {t(project.unit)} {record.unit || t('未注明')}{' ' + t('/ 方法') + ' '}{record.method || t('未注明')}
            {record.project === 'acuity' && t(' / 矫正状态 {v1}', { v1: t(CORRECTION[record.correction] || '未注明') })}
            {record.project === 'refraction' && t(' / 散瞳情况 {v1}', { v1: t(CYCLOPLEGIA[record.cycloplegia] || '未注明') })}
          </p>
          <table className="exam-table">
            <thead><tr><th scope="col">{t('眼别')}</th>{Object.values(project.fields).map((label) => <th key={label} scope="col">{t(label)}</th>)}</tr></thead>
            <tbody>
              {Object.entries(EYES).map(([eye, label]) => {
                // 该侧完全没有数据（eyes 里没这个键，或字段全空）→ 单元格留空并标注原文未载明；
                // 只有该侧确实载明、但某个字段没抄到时，才写「未注明」。
                const filled = sideFilled(record, eye)
                return (
                  <tr key={eye}>
                    <th scope="row">{t(label)}{filled ? null : t('（原件未载明）')}</th>
                    {Object.keys(project.fields).map((field) => (
                      <td key={field}>{filled ? (record.eyes?.[eye]?.[field] || t('未注明')) : ''}</td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </>
      ) : null}
      {print ? <div><strong>{t('检查单原文摘录')}</strong>{original}</div> : (
        <details className="tool-source"><summary>{t('核对检查单原文')}</summary>{original}</details>
      )}
    </>
  )
}
