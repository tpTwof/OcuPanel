export const BASE_CHAT_SKILLS = [
  { id: 'suggest', name: 'suggest', description: 'Get eye health advice and guidance on when to seek care' },
  { id: 'ocr', name: 'OCR 识别', description: 'Extract text from photos, screenshots, or scanned PDFs' },
]

export const FUNDUS_CHAT_SKILLS = [
  { id: 'fundus', name: '眼底分析', description: '检查一张单眼彩色眼底原图的类型、画质与适用影像信号', fundus: true },
  { id: 'fundus_vascular', name: '眼底血管分析', description: '检查后极部血管及糖网相关影像信号', fundus: true },
  { id: 'fundus_optic_disc', name: '视盘与视神经分析', description: '检查视盘区域相关影像信号', fundus: true },
  { id: 'fundus_macular', name: '黄斑分析', description: '检查黄斑中央区域相关影像信号', fundus: true },
  { id: 'fundus_myopia', name: '近视相关眼底分析', description: '检查病理性近视相关眼底改变信号', fundus: true },
  { id: 'fundus_peripheral', name: '周边视网膜分析', description: '上传能看清中周边视网膜的彩色眼底照进行分析', fundus: true },
]

export const CHAT_SKILLS = [...BASE_CHAT_SKILLS, ...FUNDUS_CHAT_SKILLS]

const command = new RegExp(`^\\s*\\/(${CHAT_SKILLS.map(({ id }) => id).join('|')})(?=\\s|$)\\s*`)

export function mergeFundusSkills(serverSkills) {
  if (!Array.isArray(serverSkills)) return CHAT_SKILLS
  const allowed = new Map(serverSkills.map((item) => [item.id, item]))
  const activeFundus = FUNDUS_CHAT_SKILLS
    .filter((item) => allowed.has(item.id))
    .map((item) => {
      const remote = allowed.get(item.id)
      return {
        ...item,
        name: remote.name || item.name,
        description: remote.description || item.description,
      }
    })
  return [...BASE_CHAT_SKILLS, ...activeFundus]
}

export function chatSkillInput(value) {
  const match = command.exec(value)
  return { skill: match?.[1], text: value.slice(match?.[0].length || 0).trim() }
}

export function selectChatSkill(value, skill) {
  return `/${skill} ${value.replace(command, '')}`
}
