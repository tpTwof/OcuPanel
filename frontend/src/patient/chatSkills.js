export const BASE_CHAT_SKILLS = [
  { id: 'suggest', name: 'suggest', description: 'Get eye health advice and guidance on when to seek care' },
  { id: 'ocr', name: 'OCR 识别', description: 'Extract text from photos, screenshots, or scanned PDFs' },
]

const fundusCommand = /^fundus(?:_[a-z]+)*$/
const command = /^\s*\/(suggest|ocr|fundus(?:_[a-z]+)*)(?=\s|$)\s*/

export function isFundusSkill(skill) {
  return Boolean(skill && fundusCommand.test(skill))
}

export function mergeFundusSkills(serverSkills) {
  if (!Array.isArray(serverSkills)) return BASE_CHAT_SKILLS
  return [...BASE_CHAT_SKILLS, ...serverSkills.filter((item) => isFundusSkill(item.id))]
}

export function chatSkillInput(value, skills = BASE_CHAT_SKILLS) {
  const match = command.exec(value)
  if (!match || !skills.some((skill) => skill.id === match[1])) {
    return { skill: undefined, text: value.trim() }
  }
  return { skill: match[1], text: value.slice(match[0].length).trim() }
}

export function selectChatSkill(value, skill, skills) {
  const current = chatSkillInput(value, skills)
  return `/${skill} ${current.skill ? value.replace(command, '') : value}`
}

export function clearChatSkill(value, skills) {
  const current = chatSkillInput(value, skills)
  return current.skill ? value.replace(command, '') : value
}

const slashQueryPattern = /^\s*\/([^\s]*)$/

export function parseSlashSkillQuery(value) {
  const match = slashQueryPattern.exec(value)
  return match ? { query: match[1] } : null
}

export function filterChatSkills(skills, query) {
  const list = Array.isArray(skills) ? skills : BASE_CHAT_SKILLS
  const needle = (query || '').trim().toLowerCase()
  if (!needle) return list
  const scored = []
  for (const skill of list) {
    const id = (skill.id || '').toLowerCase()
    const name = (skill.name || '').toLowerCase()
    const description = (skill.description || '').toLowerCase()
    let rank = -1
    if (id.startsWith(needle) || name.startsWith(needle)) rank = 0
    else if (id.includes(needle) || name.includes(needle)) rank = 1
    else if (description.includes(needle)) rank = 2
    if (rank >= 0) scored.push({ skill, rank })
  }
  scored.sort((a, b) => a.rank - b.rank)
  return scored.map((entry) => entry.skill)
}
