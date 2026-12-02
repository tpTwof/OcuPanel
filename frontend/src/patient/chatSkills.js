export const CHAT_SKILLS = [
  { id: 'suggest', name: 'suggest', description: 'Get eye health advice and guidance on when to seek care' },
  { id: 'ocr', name: 'OCR 识别', description: 'Extract text from photos, screenshots, or scanned PDFs' },
  { id: 'fundus', name: '眼底分析', description: 'Identify fundus photos and check image quality' },
]

const command = /^\s*\/(suggest|ocr|fundus)(?=\s|$)\s*/

export function chatSkillInput(value) {
  const match = command.exec(value)
  return { skill: match?.[1], text: value.slice(match?.[0].length || 0).trim() }
}

export function selectChatSkill(value, skill) {
  return `/${skill} ${value.replace(command, '')}`
}
