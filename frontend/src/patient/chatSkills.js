export const CHAT_SKILLS = [
  { id: 'suggest', name: 'suggest', description: 'Get eye health advice and guidance on when to seek care' },
  { id: 'ocr', name: 'OCR 识别', description: 'Extract text from photos, screenshots, or scanned PDFs' },
  { id: 'fundus', name: '眼底分析', description: '检查一张彩色眼底照', fundus: true },
  { id: 'fundus_vascular', name: '眼底血管分析', description: '检查糖网相关影像信号', fundus: true },
  { id: 'fundus_optic_disc', name: '视盘与视神经分析', description: '检查青光眼相关视盘影像信号', fundus: true },
  { id: 'fundus_macular', name: '黄斑分析', description: '检查年龄相关黄斑变性的影像信号', fundus: true },
  { id: 'fundus_myopia', name: '近视相关眼底分析', description: '检查病理性近视相关眼底改变', fundus: true },
  { id: 'fundus_peripheral', name: '周边视网膜分析', description: '上传能看清周边视网膜的彩色眼底照', fundus: true },
]

const command = new RegExp(`^\\s*\\/(${CHAT_SKILLS.map(({ id }) => id).join('|')})(?=\\s|$)\\s*`)

export function chatSkillInput(value) {
  const match = command.exec(value)
  return { skill: match?.[1], text: value.slice(match?.[0].length || 0).trim() }
}

export function selectChatSkill(value, skill) {
  return `/${skill} ${value.replace(command, '')}`
}
