import assert from 'node:assert/strict'
import test from 'node:test'
import { chatSkillInput, mergeFundusSkills, selectChatSkill } from '../src/patient/chatSkills.js'

const fundusIds = ['fundus', 'fundus_vascular', 'fundus_optic_disc', 'fundus_macular', 'fundus_myopia', 'fundus_peripheral']
const skills = mergeFundusSkills(fundusIds.map((id) => ({ id })))

test('only a standalone leading command activates a chat skill', () => {
  assert.deepEqual(chatSkillInput('/suggest'), { skill: 'suggest', text: '' })
  assert.deepEqual(chatSkillInput('  /ocr\n第 2 页'), { skill: 'ocr', text: '第 2 页' })
  assert.deepEqual(chatSkillInput('/fundusx'), { skill: undefined, text: '/fundusx' })
  assert.deepEqual(chatSkillInput('试试 /fundus'), { skill: undefined, text: '试试 /fundus' })
  for (const skill of ['fundus_vascular', 'fundus_optic_disc', 'fundus_macular', 'fundus_myopia', 'fundus_peripheral']) {
    assert.deepEqual(chatSkillInput(`/${skill} 待分析`, skills), { skill, text: '待分析' })
  }
})

test('choosing a skill keeps the draft and replaces the existing command', () => {
  const draft = '检查这一页\n并保留日期'
  const withOcr = selectChatSkill(draft, 'ocr')
  assert.equal(selectChatSkill(withOcr, 'ocr'), withOcr)
  assert.equal(selectChatSkill(withOcr, 'fundus'), `/fundus ${draft}`)
})

for (const skill of fundusIds) {
  test(`/${skill} requires a complete command and preserves multiline drafts`, () => {
    const draft = '请看这张图\n保留第二行'
    assert.deepEqual(chatSkillInput(`/${skill}\n${draft}`, skills), { skill, text: draft })
    assert.deepEqual(chatSkillInput(`/${skill}_extra`, skills), { skill: undefined, text: `/${skill}_extra` })
    assert.equal(selectChatSkill(`/ocr ${draft}`, skill), `/${skill} ${draft}`)
  })
}

test('mergeFundusSkills filters fundus entries by server availability and keeps base skills', () => {
  const minimal = mergeFundusSkills([
    { id: 'fundus', name: '眼底分析', description: '仅第一层', fundus: true },
    { id: 'fundus_new_task', name: '后端新增技能', description: '', fundus: true },
  ])
  assert.deepEqual(minimal.map((s) => s.id), ['suggest', 'ocr', 'fundus', 'fundus_new_task'])
  assert.equal(minimal[2].description, '仅第一层')

  const none = mergeFundusSkills([])
  assert.deepEqual(none.map((s) => s.id), ['suggest', 'ocr'])

  const fallback = mergeFundusSkills(null)
  assert.deepEqual(fallback.map((s) => s.id), ['suggest', 'ocr'])
})
