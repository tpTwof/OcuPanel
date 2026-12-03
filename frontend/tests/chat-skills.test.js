import assert from 'node:assert/strict'
import test from 'node:test'
import { chatSkillInput, selectChatSkill } from '../src/patient/chatSkills.js'

test('only a standalone leading command activates a chat skill', () => {
  assert.deepEqual(chatSkillInput('/suggest'), { skill: 'suggest', text: '' })
  assert.deepEqual(chatSkillInput('  /ocr\n第 2 页'), { skill: 'ocr', text: '第 2 页' })
  assert.deepEqual(chatSkillInput('/fundusx'), { skill: undefined, text: '/fundusx' })
  assert.deepEqual(chatSkillInput('试试 /fundus'), { skill: undefined, text: '试试 /fundus' })
  for (const skill of ['fundus_vascular', 'fundus_optic_disc', 'fundus_macular', 'fundus_myopia', 'fundus_peripheral']) {
    assert.deepEqual(chatSkillInput(`/${skill} 待分析`), { skill, text: '待分析' })
  }
})

test('choosing a skill keeps the draft and replaces the existing command', () => {
  const draft = '检查这一页\n并保留日期'
  const withOcr = selectChatSkill(draft, 'ocr')
  assert.equal(selectChatSkill(withOcr, 'ocr'), withOcr)
  assert.equal(selectChatSkill(withOcr, 'fundus'), `/fundus ${draft}`)
})
