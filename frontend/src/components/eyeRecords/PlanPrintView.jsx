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
    <section className="tool-preview cv-print-preview" aria-label="打印预览">
      <div className="tool-no-print">
        {/* 固定位置的急症入口：不看计划状态、不调 API；tool-no-print 打印时隐藏。 */}
        <div className="tool-actions">
          <a className="button cv-emergency-link" href={DOCTOR_PATH} onClick={onNavigate}>
            打开儿童急症指引
          </a>
          <span className="tool-note">突然看不清、眼痛或眼睛受伤，不用等复查日期。</span>
        </div>
        <div className="tool-heading-row">
          <h2>打印预览</h2>
          <button type="button" className="button tool-secondary" onClick={onClose} disabled={busy}>
            返回计划
          </button>
        </div>
        <p className="tool-note">
          打印件只含这份计划里的安排，不含账号、联系方式或其它孩子的内容。
          打印或另存 PDF 后由你保管。
        </p>
        <div className="tool-actions">
          <button type="button" className="button" onClick={onPrint} disabled={busy}>打印或另存 PDF</button>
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
      <h1>儿童视力规划 · 复查安排</h1>
      <p className="cv-print-ident">
        <strong>{data.child_nickname}</strong> · 生成时间 {formatDateTime(data.generated_at)}
      </p>
      <p className="cv-print-version">
        规划规则版本 {data.rule_version} · 急症清单版本 {data.emergency_rule_version}
      </p>
      {/* 打印契约没有眼别字段，不伪造左右眼值：只提示按原件核对，左右眼不合并。 */}
      <p className="cv-print-laterality">眼别按检查单原件核对；不同眼的记录不合并。</p>
      <p className="cv-print-disclaimer">{DISCLAIMER}</p>

      <ul className="cv-print-milestones">
        {data.milestones.map((milestone) => (
          <li key={milestone.id}>
            <h2>第 {milestone.seq} 项 · {VISIT_TYPES[milestone.visit_type] || '复查'}</h2>
            <p className="cv-print-state">状态：{MILESTONE_STATUS[milestone.status] || milestone.status}</p>
            <dl>
              <div>
                <dt>复查窗口</dt>
                <dd>
                  {windowText(milestone)}
                  <span className="cv-value-source">（{windowSource(milestone)}）</span>
                </dd>
              </div>
              <div>
                <dt>去哪类机构</dt>
                <dd>{VISIT_TYPES[milestone.visit_type] || '按接诊机构安排'}</dd>
              </div>
              <div>
                <dt>依据</dt>
                <dd>{basisText(milestone)}</dd>
              </div>
              <div>
                <dt>携带资料</dt>
                <dd>
                  {milestone.bring.length ? (
                    <ul>
                      {milestone.bring.map((item, index) => (
                        <li key={index}>{bringText(item, null)}</li>
                      ))}
                    </ul>
                  ) : '没有特别要带的资料。'}
                </dd>
              </div>
              <div>
                <dt>想问的问题</dt>
                <dd>
                  {milestone.ask.length ? (
                    <ul>{milestone.ask.map((text) => <li key={text}>{text}</li>)}</ul>
                  ) : '没有记下想问的问题。'}
                </dd>
              </div>
              {milestone.watch.length ? (
                <div>
                  <dt>这段时间看什么变化</dt>
                  <dd>
                    <ul>{milestone.watch.map((item) => <li key={item.code}>{item.text}</li>)}</ul>
                  </dd>
                </div>
              ) : null}
            </dl>
            {milestone.basis_missing ? <p className="cv-print-flag">依据的检查记录已被删除，请对照原件。</p> : null}
            {milestone.done_on ? <p className="cv-print-flag">实际完成日期 {milestone.done_on}</p> : null}
          </li>
        ))}
      </ul>

      <div className="cv-print-notices">
        <p>{DISCLAIMER}</p>
        <ul>
          {data.notices.map((text) => <li key={text}>{text}</li>)}
        </ul>
      </div>
    </article>
  )
}
