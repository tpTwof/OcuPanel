import assert from 'node:assert/strict'
import test from 'node:test'
import { chatSkillInput, mergeFundusSkills, selectChatSkill } from '../src/patient/chatSkills.js'

for (const id of ['fundus_vascular', 'fundus_optic_disc', 'fundus_macular', 'fundus_myopia', 'fundus_peripheral']) {
  const skills = mergeFundusSkills([{ id }])
  test(`QA: /${id} accepts the exact command`, () => {
    assert.deepEqual(chatSkillInput(` /${id}\n保留正文`, skills), { skill: id, text: '保留正文' })
  })
  test(`QA: /${id} does not consume a longer command`, () => {
    assert.deepEqual(chatSkillInput(`/${id}_extra`, skills), { skill: undefined, text: `/${id}_extra` })
  })
  test(`QA: switching to /${id} preserves the draft`, () => {
    assert.equal(selectChatSkill('/ocr 检查\n保留正文', id), `/${id} 检查\n保留正文`)
  })
}
