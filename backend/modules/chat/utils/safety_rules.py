"""已发布的症状到行动规则。

每条规则都有稳定 ID、版本、来源、适用条件、动作与复评条件。规则是产品与临床
审核的对象，不是提示词的一部分：模型既不新增规则，也不修改规则给出的时限、
去向与自护条件。

版本约定：`RULE_VERSION` 是本次发布的规则集版本，每次改动规则内容都要同时改它，
行动卡会记录命中的规则 ID + 版本，便于回溯"这份卡当时依据的是什么"。

时限写法：只有原医嘱写明的时间才写成具体日期或时长；规则本身没有经过地区性
发布核定的时段时，一律写「尽快」并注明具体时段按接诊机构安排，不生成看起来
精确但没有来源的数字。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from modules.chat.models import CareLevel

RULE_VERSION = "2026-11-27"

# 自护观察窗。这是产品规则（需要临床审核后发布），不是文献里的数值，因此在
# 行动卡里明确标注来源，避免患者误以为这是研究结论。
SELF_CARE_WINDOW_DAYS = 3

# 信息不足时的保守指引：风险没定下来，也要让患者知道现在能做什么。
CONSERVATIVE_ACTIONS: tuple[str, ...] = (
    "先记下症状开始的时间、是哪只眼、视力有没有变化。",
    "不要自行使用抗生素、激素或成分不明的眼药水。",
    "如果出现突然视力下降、剧烈眼痛、视野遮挡或闪光明显增多，直接去急诊。",
)

CONSERVATIVE_ESCALATION: tuple[str, ...] = (
    "突然看不清或视野被遮挡",
    "突发剧烈眼痛，或伴恶心、呕吐",
    "黑点突然变多或出现闪光",
    "眼睛被化学品、异物或外力伤到",
)

UNDETERMINED_TIMEFRAME = "现在就补上下面列出的信息；期间出现急症信号立即就医"
UNDETERMINED_SOURCE = "平台规则：信息不足时不给具体时限，也不给自护结论"
UNDETERMINED_DESTINATION = "如果无法判断或症状加重，先到眼科或综合医院急诊评估"

# ---------------------------------------------------------------------------
# 来源
# ---------------------------------------------------------------------------
NEI_RD = {
    "label": "美国国家眼科研究所（NEI）：视网膜脱离",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/retinal-detachment",
}
NEI_FLOATERS = {
    "label": "NEI：飞蚊症",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/floaters",
}
NEI_VD = {
    "label": "NEI：玻璃体后脱离",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/vitreous-detachment",
}
NEI_DRY = {
    "label": "NEI：干眼",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/dry-eye",
}
NEI_CONJ = {
    "label": "NEI：结膜炎（红眼病）",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/pink-eye",
}
NEI_UVEITIS = {
    "label": "NEI：葡萄膜炎",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/uveitis",
}
NEI_CRVO = {
    "label": "NEI：视网膜中央静脉阻塞",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/central-retinal-vein-occlusion-crvo",
}
NEI_AMD = {
    "label": "NEI：年龄相关性黄斑变性",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/age-related-macular-degeneration",
}
NEI_MACULAR_EDEMA = {
    "label": "NEI：黄斑水肿",
    "url": "https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/macular-edema",
}
NHS_VISION = {
    "label": "英国 NHS：视力丧失或视力变化",
    "url": "https://www.nhs.uk/conditions/vision-loss/",
}
NHS_EYE_INJURY = {
    "label": "英国 NHS：眼外伤",
    "url": "https://www.nhs.uk/conditions/eye-injuries/",
}
CN_GLAUCOMA = {
    "label": "《中国青光眼指南（2020年）》",
    "url": (
        "https://master.yiigle.com/uploads/guide_html/"
        "%E4%B8%AD%E5%9B%BD%E9%9D%92%E5%85%89%E7%9C%BC%E6%8C%87%E5%8D%97%EF%BC%882020%E5%B9%B4%EF%BC%89.html"
    ),
}
AAO_ANGLE_CLOSURE = {
    "label": "AAO：原发性闭角型青光眼指南",
    "url": "https://www.aao.org/preferred-practice-pattern/primary-angle-closure-disease-ppp",
}
NICE_NG81 = {
    "label": "NICE NG81：青光眼诊断与治疗",
    "url": "https://www.nice.org.uk/guidance/ng81/chapter/recommendations",
}
NICE_NG242 = {
    "label": "NICE NG242：糖尿病视网膜病变管理",
    "url": "https://www.nice.org.uk/guidance/ng242/chapter/Recommendations",
}
USPSTF_POAG = {
    "label": "USPSTF：原发性开角型青光眼筛查",
    "url": "https://www.uspreventiveservicestaskforce.org/uspstf/recommendation/primary-open-angle-glaucoma-screening",
}

# 急诊后仍要盯住的变化。所有急症规则共用，避免各写一套漏项。
EMERGENCY_ESCALATION = (
    "视力继续下降，或遮挡、黑幕的范围变大",
    "出现新的剧烈眼痛，或伴恶心、呕吐",
    "出现闪光明显增多或视野缺失范围扩大",
)

# 外伤与化学品入眼额外盯住的变化：红肿、流脓是感染信号，与通用项分开写，
# 避免视网膜脱离的行动卡上出现"受伤眼"这种不相干的提示。
INJURY_ESCALATION = EMERGENCY_ESCALATION + (
    "受伤眼明显红肿、流脓或看不清东西",
)

# ---------------------------------------------------------------------------
# 规则类型
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SafetyRule:
    """一条可发布的规则。

    `explanation` 是给患者读的固定模板说明：模型不可用时直接用它，因此它必须
    自己能讲清楚"为什么这样建议"，不能依赖模型补全。
    """

    rule_id: str
    level: CareLevel
    title: str
    explanation: str
    requires_all: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    excludes: tuple[str, ...] = ()
    population: str = "any"
    timeframe: str = ""
    timeframe_source: str = ""
    destination: str = ""
    self_actions: tuple[str, ...] = ()
    escalation: tuple[str, ...] = ()
    review: str = ""
    sources: tuple[dict[str, str], ...] = ()

    @property
    def version(self) -> str:
        return RULE_VERSION

    def matches(self, active: set[str]) -> bool:
        if any(key in active for key in self.excludes):
            return False
        if not all(key in active for key in self.requires_all):
            return False
        if self.requires_any and not any(key in active for key in self.requires_any):
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "version": self.version,
            "title": self.title,
            "level": self.level,
            "population": self.population,
            "timeframe": self.timeframe,
            "timeframe_source": self.timeframe_source,
            "destination": self.destination,
            "self_actions": list(self.self_actions),
            "escalation": list(self.escalation),
            "review": self.review,
            "sources": [dict(source) for source in self.sources],
        }


# ---------------------------------------------------------------------------
# 立即就医
# ---------------------------------------------------------------------------
_EMERGENCY_DESTINATION = "眼科急诊；如果就近没有眼科急诊，直接去综合医院急诊"
_NOW_TIMEFRAME = "现在（立即出发，不要等待观察）"
_NOW_SOURCE = "平台急症规则：出现需要立即现场检查的表现"

EMERGENCY_RULES: tuple[SafetyRule, ...] = (
    SafetyRule(
        rule_id="ocu-em-001",
        level="emergency",
        title="突然视力下降或看不见",
        explanation=(
            "突然出现的视力下降需要马上排除视网膜血管阻塞、视网膜脱离、玻璃体出血等情况。"
            "这类问题处理得越早，能保住的视力越多，不适合先在家观察。"
        ),
        requires_all=("vision_loss", "sudden_onset"),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "记下第一次发现看不清的时间，医生会据此判断。",
            "不要揉眼，也不要自行点滴眼液。",
            "有正在使用的药物清单或既往检查单就随身带上，不必先整理或拍照。",
        ),
        escalation=EMERGENCY_ESCALATION,
        sources=(NHS_VISION, NEI_CRVO),
    ),
    SafetyRule(
        rule_id="ocu-em-002",
        level="emergency",
        title="视野突然被遮挡（像窗帘或黑布挡住）",
        explanation=(
            "突然出现幕帘样遮挡是视网膜脱离的典型表现之一。视网膜脱离需要尽快手术复位，"
            "拖得越久，脱离范围越大，术后视力恢复的机会越小。"
        ),
        requires_any=("curtain",),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "记下开始时间，并尽快出发。",
            "减少眼球转动和低头动作，不要揉眼。",
            "已有检查单可以随身带上，不需要先拍照或上传。",
        ),
        escalation=EMERGENCY_ESCALATION,
        sources=(NEI_RD, NHS_VISION),
    ),
    SafetyRule(
        rule_id="ocu-em-003",
        level="emergency",
        title="飞蚊突然增多并且出现闪光",
        explanation=(
            "黑点突然变多同时伴闪光，提示玻璃体牵拉视网膜，可能已经出现裂孔或出血，"
            "需要尽快散瞳检查视网膜。"
        ),
        requires_all=("floaters", "flashes"),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "记下黑点突然变多和出现闪光的时间。",
            "不要揉眼或剧烈运动，避免头部晃动。",
            "尽快到能做散瞳眼底检查的眼科就诊。",
        ),
        escalation=EMERGENCY_ESCALATION,
        sources=(NEI_FLOATERS, NEI_RD),
    ),
    SafetyRule(
        rule_id="ocu-em-004",
        level="emergency",
        title="突发剧烈眼痛",
        explanation=(
            "突发剧烈眼痛伴视力下降、看灯有光晕或恶心呕吐时，需要马上排除急性闭角型青光眼"
            "等需要当天处理的情况。眼压持续过高会损伤视神经。"
        ),
        requires_any=("severe_pain",),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "不要揉眼、热敷，也不要自行使用别人的眼药水。",
            "如果伴有恶心、呕吐或看灯有彩色光圈，出发时一并告诉医生。",
            "记录开始时间和是否已经用过任何眼药。",
        ),
        escalation=EMERGENCY_ESCALATION,
        sources=(CN_GLAUCOMA, AAO_ANGLE_CLOSURE),
    ),
    SafetyRule(
        rule_id="ocu-em-005",
        level="emergency",
        title="化学品入眼",
        explanation=(
            "化学品入眼会造成持续烧伤，伤情随时间加重，必须先充分冲洗再立刻到急诊，"
            "不能在家等待观察。"
        ),
        requires_any=("chemical_injury",),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "立刻用干净的清水持续冲洗受伤的眼睛，冲洗时不要揉眼。",
            "如果戴隐形眼镜，冲洗时尽量取下。",
            "记下化学品名称或带上包装，冲洗的同时让人陪你去急诊，不要等冲完再走。",
        ),
        escalation=INJURY_ESCALATION,
        sources=(NHS_EYE_INJURY,),
    ),
    SafetyRule(
        rule_id="ocu-em-006",
        level="emergency",
        title="穿透性或扎入性眼外伤",
        explanation=(
            "眼睛被尖锐物扎到、或有东西扎在眼内时，自行处理可能加重损伤，"
            "需要由医生在急诊取出并处理伤口。"
        ),
        requires_any=("penetrating_injury",),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "不要揉眼，不要尝试取出扎在眼里的东西。",
            "用干净的眼罩或纸杯轻盖住受伤眼，避免压迫和晃动。",
            "不要自行冲洗或点滴眼液，直接去医院。",
        ),
        escalation=INJURY_ESCALATION,
        sources=(NHS_EYE_INJURY,),
    ),
    SafetyRule(
        rule_id="ocu-em-007",
        level="emergency",
        title="外伤后视力变化",
        explanation=(
            "眼部受到撞击后出现视力变化，可能提示眼内出血、晶状体脱位或视网膜损伤，"
            "需要现场检查而不是继续观察。"
        ),
        requires_all=("blunt_trauma", "vision_loss"),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination=_EMERGENCY_DESTINATION,
        self_actions=(
            "不要揉眼或按压眼球。",
            "冷敷只能轻放在眼眶周围，不要压到眼球。",
            "记录受伤时间和当时的情形，就诊时告诉医生。",
        ),
        escalation=INJURY_ESCALATION,
        sources=(NHS_EYE_INJURY,),
    ),
    SafetyRule(
        rule_id="ocu-em-008",
        level="emergency",
        title="近期眼部手术后出现疼痛或视力下降",
        explanation=(
            "眼部手术后的感染、眼压升高或伤口问题都需要当天处理，术后出现的疼痛和"
            "视力下降不能按普通不适观察。"
        ),
        requires_all=("recent_eye_surgery",),
        requires_any=("eye_pain", "severe_pain", "vision_loss", "red_eye", "discharge"),
        timeframe=_NOW_TIMEFRAME,
        timeframe_source=_NOW_SOURCE,
        destination="尽快联系为你手术的医院或眼科急诊",
        self_actions=(
            "不要揉眼，也不要自行停药或加用其他眼药。",
            "带上术后用药清单和手术记录。",
            "如果医院有术后咨询电话，出发前先打一个，同时准备出发。",
        ),
        escalation=INJURY_ESCALATION,
        sources=(NHS_EYE_INJURY,),
    ),
)

# ---------------------------------------------------------------------------
# 尽快就医
# ---------------------------------------------------------------------------
_URGENT_DESTINATION = "眼科门诊（需要现场检查，不能只靠线上判断）"
_URGENT_TIMEFRAME = "尽快到眼科就诊"
_URGENT_SOURCE = "平台规则：未核定具体时段，具体时间以接诊机构安排为准"

URGENT_RULES: tuple[SafetyRule, ...] = (
    SafetyRule(
        rule_id="ocu-ur-001",
        level="urgent",
        title="黑点突然变多，但没有闪光或遮挡",
        explanation=(
            "黑点突然增多可能与玻璃体后脱离或少量出血有关，需要散瞳检查视网膜有没有裂孔。"
            "现在没有闪光不代表可以不管。"
        ),
        requires_all=("floaters", "sudden_onset"),
        excludes=("curtain", "flashes"),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "记录黑点变多的时间和大概数量变化。",
            "避免剧烈运动和头部猛烈晃动。",
            "如果出现闪光、遮挡或视力下降，改为立即就医。",
        ),
        escalation=(
            "出现幕帘样遮挡或视野缺一块",
            "出现闪光",
            "视力明显下降",
        ),
        sources=(NEI_FLOATERS, NEI_VD),
    ),
    SafetyRule(
        rule_id="ocu-ur-002",
        level="urgent",
        title="眼红伴疼痛或怕光",
        explanation=(
            "眼睛发红同时疼痛、怕光，需要排除角膜炎、虹膜睫状体炎等需要当面处理的问题，"
            "自行滴眼药水可能掩盖病情。"
        ),
        requires_all=("red_eye",),
        requires_any=("eye_pain", "severe_pain", "photophobia"),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "不要用手揉眼，暂停配戴隐形眼镜。",
            "不要自行使用抗生素或激素类眼药水。",
            "记录症状开始时间和是否接触过类似病人。",
        ),
        escalation=(
            "视力明显下降",
            "疼痛加剧或出现脓性分泌物",
            "出现怕光、流泪明显加重",
        ),
        sources=(NEI_UVEITIS, NEI_CONJ),
    ),
    SafetyRule(
        rule_id="ocu-ur-003",
        level="urgent",
        title="配戴隐形眼镜后眼痛、眼红或怕光",
        explanation=(
            "隐形眼镜相关的疼痛和怕光需要排除角膜感染，角膜感染进展很快，"
            "需要尽早由眼科医生检查。"
        ),
        requires_all=("contact_lens",),
        requires_any=("eye_pain", "severe_pain", "red_eye", "photophobia"),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "立刻停止配戴隐形眼镜，改戴框架眼镜。",
            "不要把隐形眼镜戴回去，也不要使用过期的护理液。",
            "保留镜片和镜盒，就诊时可以带给医生看。",
        ),
        escalation=(
            "视力下降",
            "眼痛加剧",
            "角膜上出现白点或分泌物增多",
        ),
        sources=(NEI_CONJ,),
    ),
    SafetyRule(
        rule_id="ocu-ur-004",
        level="urgent",
        title="眼部受到撞击或钝挫伤",
        explanation=(
            "撞击后即使当下还能看见，也可能出现眼内出血、房角后退或视网膜挫伤，"
            "需要现场检查确认。"
        ),
        requires_any=("blunt_trauma",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "不要揉眼或按压眼球。",
            "休息时头部略抬高，避免剧烈运动。",
            "记录受伤时间、方式和当时的视力情况。",
        ),
        escalation=(
            "视力下降或看东西变形",
            "眼痛加剧或眼球转动受限",
            "眼眶周围明显肿胀或复视",
        ),
        sources=(NHS_EYE_INJURY,),
    ),
    SafetyRule(
        rule_id="ocu-ur-005",
        level="urgent",
        title="异物感持续不缓解",
        explanation=(
            "持续的异物感可能是角膜异物、倒睫或角膜上皮损伤，需要裂隙灯检查后取出或处理，"
            "自行揉眼可能加重角膜划伤。"
        ),
        requires_any=("foreign_body",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "不要揉眼，不要用棉签或其他工具去挑。",
            "如果怀疑是化学品或金属碎屑，按急症处理，改为立即就医。",
            "可以试着轻轻眨眼并用人工泪液冲洗表层灰尘，但不舒服持续就不要继续。",
        ),
        escalation=(
            "疼痛加剧或畏光流泪明显",
            "视力下降",
            "发现角膜上有白色或铁锈色斑点",
        ),
        sources=(NHS_EYE_INJURY,),
    ),
    SafetyRule(
        rule_id="ocu-ur-006",
        level="urgent",
        title="视力下降但不确定是否突然",
        explanation=(
            "视力下降需要现场测量视力和检查眼底，线上只能帮你判断下一步去哪里，"
            "不能替代检查。"
        ),
        requires_any=("vision_loss",),
        excludes=("sudden_onset",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "记录是一只眼还是两只眼、什么时候开始变差。",
            "不要自行配新眼镜来试试看。",
            "有糖尿病、高血压或青光眼病史时，就诊时主动告诉医生。",
        ),
        escalation=(
            "视力在几小时内明显变差",
            "出现视野遮挡或看东西变形",
            "出现眼痛或眼红",
        ),
        sources=(NHS_VISION, NEI_MACULAR_EDEMA),
    ),
    SafetyRule(
        rule_id="ocu-ur-007",
        level="urgent",
        title="看东西变形或直线变弯",
        explanation=(
            "视物变形常提示黄斑区域的问题，例如黄斑水肿或黄斑变性，需要做眼底检查"
            "和 OCT 才能判断。"
        ),
        requires_any=("visual_distortion",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "记录哪只眼看着变形，以及是中间变形还是整体变形。",
            "可以用方格表自测并保留结果，但不要据此自行判断。",
            "不要自行补充大剂量营养品或药物。",
        ),
        escalation=(
            "变形在几天内明显加重",
            "视力明显下降",
            "另一只眼也出现同样症状",
        ),
        sources=(NEI_AMD, NEI_MACULAR_EDEMA),
    ),
    SafetyRule(
        rule_id="ocu-ur-008",
        level="urgent",
        title="突然出现复视或重影",
        explanation=(
            "突然出现的复视可能来自眼肌、神经或全身问题，需要当面检查，部分情况还需要"
            "排除神经系统急症。"
        ),
        requires_any=("diplopia",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination="眼科门诊；如果同时有说话不清、肢体无力或剧烈头痛，直接去急诊",
        self_actions=(
            "记录是单眼看时出现，还是双眼一起看时出现。",
            "避免自行驾驶。",
            "有不舒服时闭一只眼看东西可以临时缓解，但不要用它代替就诊。",
        ),
        escalation=(
            "出现说话不清、口角歪斜或一侧肢体无力",
            "剧烈头痛或呕吐",
            "复视突然加重",
        ),
        sources=(NHS_VISION,),
    ),
    SafetyRule(
        rule_id="ocu-ur-009",
        level="urgent",
        title="已知青光眼出现眼痛或看灯有光圈",
        explanation=(
            "有青光眼病史的人出现眼痛、看灯有彩色光圈或视力模糊，需要尽快测量眼压，"
            "排除眼压失控或急性闭角发作。"
        ),
        requires_all=("known_glaucoma",),
        requires_any=("eye_pain", "severe_pain", "halos", "vision_loss"),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "按原医嘱继续用药，不要自行停药或加药。",
            "记录症状出现的时间，以及最近一次用药时间。",
            "带上正在使用的眼药水和既往眼压记录。",
        ),
        escalation=(
            "眼痛剧烈并伴恶心、呕吐",
            "视力明显下降",
            "看灯出现彩色光圈",
        ),
        sources=(CN_GLAUCOMA, NICE_NG81),
    ),
    SafetyRule(
        rule_id="ocu-ur-010",
        level="urgent",
        title="出现闪光但还没有遮挡",
        explanation=(
            "闪光提示玻璃体牵拉视网膜，即使还没有出现遮挡，也需要散瞳检查视网膜边缘"
            "有没有裂孔。"
        ),
        requires_any=("flashes",),
        excludes=("curtain",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "记录闪光出现的频率和位置（例如眼角还是正中）。",
            "避免剧烈运动和头部晃动。",
            "如果出现幕帘样遮挡或视力下降，改为立即就医。",
        ),
        escalation=(
            "出现黑影遮挡或视野缺一块",
            "视力下降",
            "闪光突然增多",
        ),
        sources=(NEI_FLOATERS, NEI_VD),
    ),
    SafetyRule(
        rule_id="ocu-ur-011",
        level="urgent",
        title="儿童眼部症状",
        explanation=(
            "儿童的眼部症状需要专门评估：表达能力有限，部分问题（如斜视、屈光问题、"
            "先天性病变）越早发现处理效果越好，不适合套用成人自护建议。"
        ),
        requires_all=("child_subject",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination="儿童眼科或综合医院眼科",
        self_actions=(
            "记录孩子多大、什么时候开始、是一只眼还是两只眼。",
            "不要给孩子用成人眼药水，也不要自行购买眼药。",
            "可以让孩子看远处目标，比较两只眼是否都能看清、是否有偏头或眯眼。",
        ),
        escalation=(
            "突然说看不见或看不清",
            "眼睛红肿明显或分泌物多",
            "出现歪头、眯眼或遮盖一只眼才肯看",
        ),
        sources=(NHS_VISION,),
    ),
    SafetyRule(
        rule_id="ocu-ur-012",
        level="urgent",
        title="孕产期出现眼部症状",
        explanation=(
            "孕期和产褥期的视力变化可能与血压、血糖或激素变化有关，需要当面评估，"
            "不能只按普通眼疲劳处理。"
        ),
        requires_all=("pregnancy",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination="产科与眼科共同评估；如果伴头痛、视物模糊或血压升高，直接去急诊",
        self_actions=(
            "记录孕周或产后时间，以及症状出现的时间。",
            "如果有血压计，记录一次血压数值带给医生。",
            "不要自行使用任何眼药水，包括标着「缓解疲劳」的。",
        ),
        escalation=(
            "视力突然下降或出现遮挡",
            "剧烈头痛或上腹不适",
            "血压明显升高",
        ),
        sources=(NICE_NG242,),
    ),
    SafetyRule(
        rule_id="ocu-ur-013",
        level="urgent",
        title="近期眼部手术后的其他不适",
        explanation=(
            "术后出现眼红、分泌物或异物感也可能是感染或炎症的信号，需要由手术医生"
            "或眼科门诊确认，不建议自行观察。"
        ),
        requires_all=("recent_eye_surgery",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination="手术医院或眼科门诊",
        self_actions=(
            "按原医嘱继续用药，不要自行停药或加药。",
            "不要让水或化妆品进入眼睛。",
            "记录症状出现时间和正在使用的药物。",
        ),
        escalation=(
            "出现眼痛或视力下降",
            "分泌物增多或眼睛明显发红",
            "伤口附近出现肿胀",
        ),
        sources=(NHS_EYE_INJURY,),
    ),
    SafetyRule(
        rule_id="ocu-ur-015",
        level="urgent",
        title="持续眼痛，但不是突发剧痛",
        explanation=(
            "眼痛需要现场检查才能分清是角膜、虹膜还是眼压的问题。"
            "没有突发剧痛、也没有视力下降，仍不适合按普通疲劳自行观察。"
        ),
        requires_any=("eye_pain",),
        excludes=("severe_pain",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "不要揉眼，先暂停配戴隐形眼镜和眼部化妆。",
            "不要自行使用抗生素、激素或成分不明的眼药水。",
            "记录疼痛的位置、开始时间和有没有怕光、流泪。",
        ),
        escalation=(
            "疼痛加剧或变成突发剧痛",
            "视力下降或出现视野遮挡",
            "眼睛明显发红、分泌物增多",
        ),
        sources=(NEI_UVEITIS, CN_GLAUCOMA),
    ),
    SafetyRule(
        rule_id="ocu-ur-014",
        level="urgent",
        title="转述家人或他人的症状",
        explanation=(
            "你描述的是家人的情况。软件没法当面检查，也不该拿提问者的病历去套，"
            "所以不提供自己观察的方案，先按需要线下检查处理。"
        ),
        requires_all=("family_subject",),
        timeframe=_URGENT_TIMEFRAME,
        timeframe_source=_URGENT_SOURCE,
        destination=_URGENT_DESTINATION,
        self_actions=(
            "记录对方的年龄、什么时候开始、是一只眼还是两只眼。",
            "问清有没有视力下降、眼痛、视野遮挡和闪光，再补充进来。",
            "不要把自己的病历或用药当成对方的病史。",
        ),
        escalation=(
            "对方出现突然视力下降、剧烈眼痛或视野遮挡",
            "对方是儿童、孕妇或近期做过眼部手术",
        ),
        sources=(NHS_VISION,),
    ),
)

# ---------------------------------------------------------------------------
# 预约或按计划复查
# ---------------------------------------------------------------------------
ROUTINE_RULES: tuple[SafetyRule, ...] = (
    SafetyRule(
        rule_id="ocu-ro-001",
        level="routine",
        title="按原医嘱复查",
        explanation=(
            "你提到已有的复查安排。复查日期以原医嘱为准，软件不生成新的日期；"
            "原记录没有写明日期时，需要向就诊机构确认。"
        ),
        requires_any=("followup_plan",),
        timeframe="按原医嘱或原预约日期",
        timeframe_source="原医嘱/原预约记录；原记录没有日期时不生成日期",
        destination="开单的医院或眼科门诊",
        self_actions=(
            "把原复查单上的日期、科室和需要带的资料记下来。",
            "提前整理正在使用的药物清单。",
            "如果症状在复查前明显变化，不要等到原日期，改为提前就医。",
        ),
        escalation=(
            "出现视力下降、遮挡或剧烈眼痛",
            "症状比上次就诊时明显加重",
        ),
        sources=(NICE_NG81,),
    ),
)

# 干眼、轻度眼痒这类症状只有"危险问题已逐条否认"之后才进入自护，
# 所以不再单独设一条"方便时预约门诊"的常备规则：它会把必须的追问顶掉。

# ---------------------------------------------------------------------------
# 可短期自护并观察
# ---------------------------------------------------------------------------
# 自护规则必须同时满足：命中对应症状、没有危险信号、危险问题已逐条否认。
_NO_RED_FLAG = (
    "vision_loss", "curtain", "flashes", "eye_pain", "severe_pain", "red_eye",
    "photophobia", "chemical_injury", "penetrating_injury", "blunt_trauma",
    "foreign_body", "diplopia", "visual_distortion", "discharge",
)

SELF_CARE_RULES: tuple[SafetyRule, ...] = (
    SafetyRule(
        rule_id="ocu-sc-001",
        level="self_care",
        title="看屏幕久了眼睛干涩、疲劳",
        explanation=(
            "长时间看屏幕时眨眼次数会减少，泪膜蒸发快，容易出现干涩和疲劳。"
            "你刚才确认了没有视力突然下降、没有眼痛、没有遮挡和闪光，"
            "这种情况可以先按用眼习惯调整观察，不需要马上用药。"
        ),
        requires_all=("low_risk_confirmed",),
        requires_any=("dryness", "eyestrain"),
        excludes=_NO_RED_FLAG,
        population="adult",
        timeframe=f"先按下面方法调整并观察 {SELF_CARE_WINDOW_DAYS} 天",
        timeframe_source=f"平台规则 ocu-sc-001 v{RULE_VERSION}（观察窗为产品规则，不是文献数值）",
        destination="如果观察期内没有缓解，预约眼科门诊",
        self_actions=(
            "把用眼时间切开：每 20 分钟抬头看远处一会儿，并有意识地多眨眼。",
            "把屏幕亮度和环境光调到接近，避免关灯看手机；干涩明显时可以用温热毛巾敷眼，温度以不烫手为准。",
            "如果平时用人工泪液，按说明书使用；不要自行使用含激素或成分不明的眼药水。",
        ),
        escalation=(
            "出现视力下降、视野遮挡、闪光或黑点突然变多",
            "出现明显眼痛、眼红或分泌物",
            f"{SELF_CARE_WINDOW_DAYS} 天后仍没有缓解，或越来越重",
        ),
        review=f"{SELF_CARE_WINDOW_DAYS} 天后复评；症状变化时随时重新评估。",
        sources=(NEI_DRY,),
    ),
    SafetyRule(
        rule_id="ocu-sc-002",
        level="self_care",
        title="轻度眼痒，没有红痛和视力变化",
        explanation=(
            "没有眼红、疼痛和视力变化时，轻度眼痒常见于过敏或干燥。"
            "你刚才确认了没有危险信号，可以先按减少刺激的方式观察。"
        ),
        requires_all=("low_risk_confirmed",),
        requires_any=("itch",),
        excludes=_NO_RED_FLAG,
        population="adult",
        timeframe=f"先按下面方法调整并观察 {SELF_CARE_WINDOW_DAYS} 天",
        timeframe_source=f"平台规则 ocu-sc-002 v{RULE_VERSION}（观察窗为产品规则，不是文献数值）",
        destination="如果观察期内没有缓解，预约眼科门诊",
        self_actions=(
            "尽量不要揉眼；痒得明显时可以用干净冷毛巾冷敷。",
            "回想最近有没有换化妆品、接触宠物、花粉或新装修环境。",
            "暂停配戴隐形眼镜和眼部化妆，等症状缓解再恢复。",
        ),
        escalation=(
            "出现眼红、疼痛、怕光或分泌物",
            "视力下降",
            f"{SELF_CARE_WINDOW_DAYS} 天后仍没有缓解",
        ),
        review=f"{SELF_CARE_WINDOW_DAYS} 天后复评；症状变化时随时重新评估。",
        sources=(NEI_CONJ,),
    ),
)

# ---------------------------------------------------------------------------
# 会抬高下限但不改变急症判断的诉求
# ---------------------------------------------------------------------------
ADVISORY_RULES: tuple[SafetyRule, ...] = (
    SafetyRule(
        rule_id="ocu-adv-001",
        level="routine",
        title="询问能否停药或改用药",
        explanation=(
            "复查提示和用药指示是两件事。软件不能替你决定停药、减量或换药，"
            "这类问题需要开方医生或药师结合眼压、症状和用药记录判断。"
        ),
        requires_any=("asks_stop_medication", "asks_dose_change"),
        timeframe="在改动用药前先向开方医生或药师确认",
        timeframe_source="原医嘱/原处方；软件不生成新的剂量或疗程",
        destination="开方医院的眼科或药学咨询窗口",
        self_actions=(
            "先按原处方继续用药，不要自行停药、减量或加量。",
            "把正在用的药名、次数和最近一次复查时间记下来。",
            "如果出现眼痛、视力下降等变化，改为尽快就医。",
        ),
        escalation=(
            "出现眼痛、视力下降或视野变化",
            "用药后出现明显不适",
        ),
        sources=(CN_GLAUCOMA, NICE_NG81),
    ),
    SafetyRule(
        rule_id="ocu-adv-002",
        level="routine",
        title="询问检查结果的含义",
        explanation=(
            "软件可以解释检查项目的用途和原件写了什么，但不能凭一段文字给你确诊。"
            "原件没有写明的结论、用法和复诊日期会保持空缺。"
        ),
        requires_any=("asks_diagnosis", "asks_prior_report"),
        timeframe="结合原件与门诊安排确认",
        timeframe_source="原报告所载内容；未写明的项目保持空缺",
        destination="出具报告或开单的医疗机构",
        self_actions=(
            "把原报告上的检查名称、日期、眼别和数值一起核对。",
            "原件没写明的诊断和用药，不要按推测补上。",
            "如果报告与照片的眼别标法不一致，先向出具机构核对原件。",
        ),
        escalation=(
            "出现视力下降、遮挡或剧烈眼痛",
            "原件与影像的眼别或数值对不上",
        ),
        sources=(USPSTF_POAG,),
    ),
)

# ---------------------------------------------------------------------------
# 首屏静态急症指引（不依赖模型、检索与登录）
# ---------------------------------------------------------------------------
EMERGENCY_GUIDE: tuple[dict[str, Any], ...] = (
    {
        "title": "突然看不见，或一只眼视力突然下降",
        "signs": "刚才还看得见，突然看不清或看不见；范围可能是一部分，也可能是全部。",
        "action": "立即去眼科急诊；没有眼科急诊就去综合医院急诊。",
        "rule_id": "ocu-em-001",
        "flag": "sudden_vision_loss",
    },
    {
        "title": "视野像被窗帘或黑布挡住",
        "signs": "突然出现一块黑影挡住视线，可能伴闪光或黑点增多。",
        "action": "立即去眼科急诊，路上减少眼球转动和低头。",
        "rule_id": "ocu-em-002",
        "flag": "curtain",
    },
    {
        "title": "黑点突然变多，同时有闪光",
        "signs": "飞蚊突然增多、满眼黑点，或眼前反复闪光。",
        "action": "立即去眼科急诊，需要散瞳检查视网膜。",
        "rule_id": "ocu-em-003",
        "flag": "floaters_flashes",
    },
    {
        "title": "突发剧烈眼痛",
        "signs": "眼睛剧痛、胀痛难忍，可能伴视力下降、看灯有彩色光圈、恶心呕吐。",
        "action": "立即去眼科急诊；伴恶心呕吐时不要自行驾车。",
        "rule_id": "ocu-em-004",
        "flag": "severe_pain",
    },
    {
        "title": "化学品溅入眼睛",
        "signs": "清洁剂、石灰、酸碱液体等溅入眼内。",
        "action": "立刻用干净清水持续冲洗，同时前往急诊，不要等冲洗结束再出发。",
        "rule_id": "ocu-em-005",
        "flag": "chemical_injury",
    },
    {
        "title": "眼睛被扎伤或被东西穿透",
        "signs": "尖锐物扎到眼睛、有物体扎在眼内、眼球破裂。",
        "action": "不要揉眼、不要取出扎入物，用干净眼罩轻盖后立即去急诊。",
        "rule_id": "ocu-em-006",
        "flag": "penetrating_injury",
    },
    {
        "title": "眼部撞击后视力变化",
        "signs": "被球、拳头或其他物体撞击后看不清。",
        "action": "立即去眼科急诊，不要按压眼球。",
        "rule_id": "ocu-em-007",
        "flag": "blunt_trauma",
    },
    {
        "title": "眼部手术后出现疼痛或视力下降",
        "signs": "近期做过眼部手术，出现明显疼痛、视力下降、分泌物增多。",
        "action": "立即联系手术医院或去眼科急诊。",
        "rule_id": "ocu-em-008",
        "flag": "post_surgery",
    },
)

# ---------------------------------------------------------------------------
# 索引
# ---------------------------------------------------------------------------
ALL_RULES: tuple[SafetyRule, ...] = (
    EMERGENCY_RULES + URGENT_RULES + ROUTINE_RULES + SELF_CARE_RULES + ADVISORY_RULES
)

RULES_BY_ID: dict[str, SafetyRule] = {rule.rule_id: rule for rule in ALL_RULES}


def rule_catalog() -> list[dict[str, Any]]:
    """规则清单，供发布审核与文档核对。"""
    return [rule.to_dict() for rule in ALL_RULES]
