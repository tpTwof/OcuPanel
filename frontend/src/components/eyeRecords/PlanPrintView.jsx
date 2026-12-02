import { t } from '../../i18n.js'
// 打印预览：数据来自 `POST /plans/{plan_id}/print`，浏览器负责分页与另存 PDF。
//
// 打印件必须能认出四件事：孩子昵称与生成时间、规划规则版本、急症清单版本，
// 以及「AI 生成，不构成诊断，具体诊疗由接诊机构决定」。

import { DOCTOR_PATH } from '../../routes.js'
import {
  MILESTONE_STATUS, VISIT_TYPES, basisText, bringText, formatDateTime, windowSource, windowText,
} from './planText.js'

const DISCLAIMER = 'AI 生成，不构成诊断，具体诊疗由接诊机构决定。'

/**
 * 打印预览与打印按钮。
 * @param {object} props
 * @param {object} props.data `POST /print` 的响应
 * @param {boolean} props.busy 请求中
 * @param {Function} props.onPrint 调 `window.print()`
 * @param {Function} props.onClose 返回计划
 * @param {Function} props.onNavigate 站内导航（保留前进/后退）
 */
export default function PlanPrintView({ data, busy, onPrint, onClose, onNavigate }) {
  return (
    <section className="tool-preview cv-print-preview" aria-label={t('打印预览')}>
      <div className="tool-no-print">
        {/* 固定位置的急症入口：不看计划状态、不调 API；tool-no-print 打印时隐藏。 */}
        <div className="tool-actions">
          <a className="button cv-emergency-link" href={DOCTOR_PATH} onClick={onNavigate}>{t('打开儿童急症指引')}</a>
          <span className="tool-note">{t('突然看不清、眼痛或眼睛受伤，不用等复查日期。')}</span>
        </div>
        <div className="tool-heading-row">
          <h2>{t('打印预览')}</h2>
          <button type="button" className="button tool-secondary" onClick={onClose} disabled={busy}>{t('返回计划')}</button>
        </div>
        <p className="tool-note">{t('打印件只含这份计划里的安排，不含账号、联系方式或其它孩子的内容。 打印或另存 PDF 后由你保管。')}</p>
        <div className="tool-actions">
          <button type="button" className="button" onClick={onPrint} disabled={busy}>{t('打印或另存 PDF')}</button>
        </div>
      </div>
      <PrintSheet data={data} />
    </section>
  )
}

/** 打印件本体：屏幕上显示的就是打印出来的那一张。 */
function PrintSheet({ data }) {
  return (
    <article className="cv-print-sheet">
      <h1>{t('儿童视力规划 · 复查安排')}</h1>
      <p className="cv-print-ident">
        <strong>{data.child_nickname}</strong>{' ' + t('· 生成时间') + ' '}{formatDateTime(data.generated_at)}
      </p>
      <p className="cv-print-version">{t('规划规则版本') + ' '}{data.rule_version}{' ' + t('· 急症清单版本') + ' '}{data.emergency_rule_version}
      </p>
      {/* 打印契约没有眼别字段，不伪造左右眼值：只提示按原件核对，左右眼不合并。 */}
      <p className="cv-print-laterality">{t('眼别按检查单原件核对；不同眼的记录不合并。')}</p>
      <p className="cv-print-disclaimer">{t(DISCLAIMER)}</p>

      <ul className="cv-print-milestones">
        {data.milestones.map((milestone) => (
          <li key={milestone.id}>
            <h2>{t('第{number}项 · {visit}', { number: milestone.seq, visit: t(VISIT_TYPES[milestone.visit_type] || '复查') })}</h2>
            <p className="cv-print-state">{t('状态：')}{t(MILESTONE_STATUS[milestone.status]) || milestone.status}</p>
            <dl>
              <div>
                <dt>{t('复查窗口')}</dt>
                <dd>
                  {windowText(milestone)}
                  <span className="cv-value-source">（{windowSource(milestone)}）</span>
                </dd>
              </div>
              <div>
                <dt>{t('去哪类机构')}</dt>
                <dd>{t(VISIT_TYPES[milestone.visit_type]) || t('按接诊机构安排')}</dd>
              </div>
              <div>
                <dt>{t('依据')}</dt>
                <dd>{basisText(milestone)}</dd>
              </div>
              <div>
                <dt>{t('携带资料')}</dt>
                <dd>
                  {milestone.bring.length ? (
                    <ul>
                      {milestone.bring.map((item, index) => (
                        <li key={index}>{bringText(item, null)}</li>
                      ))}
                    </ul>
                  ) : t('没有特别要带的资料。')}
                </dd>
              </div>
              <div>
                <dt>{t('想问的问题')}</dt>
                <dd>
                  {milestone.ask.length ? (
                    <ul>{milestone.ask.map((text) => <li key={text}>{text}</li>)}</ul>
                  ) : t('没有记下想问的问题。')}
                </dd>
              </div>
              {milestone.watch.length ? (
                <div>
                  <dt>{t('这段时间看什么变化')}</dt>
                  <dd>
                    <ul>{milestone.watch.map((item) => <li key={item.code}>{t(item.text)}</li>)}</ul>
                  </dd>
                </div>
              ) : null}
            </dl>
            {milestone.basis_missing ? <p className="cv-print-flag">{t('依据的检查记录已被删除，请对照原件。')}</p> : null}
            {milestone.done_on ? <p className="cv-print-flag">{t('实际完成日期') + ' '}{milestone.done_on}</p> : null}
          </li>
        ))}
      </ul>

      <div className="cv-print-notices">
        <p>{t(DISCLAIMER)}</p>
        <ul>
          {data.notices.map((text) => <li key={text}>{t(text)}</li>)}
        </ul>
      </div>
    </article>
  )
}
