// 本地兜底的急症清单。
//
// 服务端 /api/patient/safety 是权威来源，页面会把它缓存到 localStorage；
// 这份常量只在"第一次打开就断网/服务未启动"时使用，保证首屏永远能看到急症指引。
// 内容与 backend/modules/chat/utils/safety_rules.py 的 EMERGENCY_GUIDE 一一对应，
// 改动规则时需要同步这里（同步检查见 docs/患者行动卡规则.md）。

export const SAFETY_FALLBACK = {
  rules_version: '2026-11-27',
  guide: [
    {
      rule_id: 'ocu-em-001',
      flag: 'sudden_vision_loss',
      title: '突然看不见，或一只眼视力突然下降',
      signs: '刚才还看得见，突然看不清或看不见；范围可能是一部分，也可能是全部。',
      action: '立即去眼科急诊；没有眼科急诊就去综合医院急诊。'
    },
    {
      rule_id: 'ocu-em-002',
      flag: 'curtain',
      title: '视野像被窗帘或黑布挡住',
      signs: '突然出现一块黑影挡住视线，可能伴闪光或黑点增多。',
      action: '立即去眼科急诊，路上减少眼球转动和低头。'
    },
    {
      rule_id: 'ocu-em-003',
      flag: 'floaters_flashes',
      title: '黑点突然变多，同时有闪光',
      signs: '飞蚊突然增多、满眼黑点，或眼前反复闪光。',
      action: '立即去眼科急诊，需要散瞳检查视网膜。'
    },
    {
      rule_id: 'ocu-em-004',
      flag: 'severe_pain',
      title: '突发剧烈眼痛',
      signs: '眼睛剧痛、胀痛难忍，可能伴视力下降、看灯有彩色光圈、恶心呕吐。',
      action: '立即去眼科急诊；伴恶心呕吐时不要自行驾车。'
    },
    {
      rule_id: 'ocu-em-005',
      flag: 'chemical_injury',
      title: '化学品溅入眼睛',
      signs: '清洁剂、石灰、酸碱液体等溅入眼内。',
      action: '立刻用干净清水持续冲洗，同时前往急诊，不要等冲洗结束再出发。'
    },
    {
      rule_id: 'ocu-em-006',
      flag: 'penetrating_injury',
      title: '眼睛被扎伤或被东西穿透',
      signs: '尖锐物扎到眼睛、有物体扎在眼内、眼球破裂。',
      action: '不要揉眼、不要取出扎入物，用干净眼罩轻盖后立即去急诊。'
    },
    {
      rule_id: 'ocu-em-007',
      flag: 'blunt_trauma',
      title: '眼部撞击后视力变化',
      signs: '被球、拳头或其他物体撞击后看不清。',
      action: '立即去眼科急诊，不要按压眼球。'
    },
    {
      rule_id: 'ocu-em-008',
      flag: 'post_surgery',
      title: '眼部手术后出现疼痛或视力下降',
      signs: '近期做过眼部手术，出现明显疼痛、视力下降、分泌物增多。',
      action: '立即联系手术医院或去眼科急诊。'
    }
  ],
  escalation_note:
    '出现上面任何一条，直接去眼科急诊或综合医院急诊；无法判断时按最保守的方向处理，不要等线上结果。',
  disclosure:
    '本内容由 AI 按平台已发布规则生成，用于帮你决定下一步去哪里、现在做什么，不是医学诊断，也不代表平台已接诊、已预约或已签发任何医学文书。'
}

const CACHE_KEY = 'ocupanel.safety'

export function readCachedGuide() {
  try {
    const raw = localStorage.getItem(CACHE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed?.guide) && parsed.guide.length ? parsed : null
  } catch {
    return null
  }
}

export function cacheGuide(guide) {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(guide))
  } catch {
    /* 存不下也不影响本次会话 */
  }
}
