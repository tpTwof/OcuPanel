"""
集中管理后端配置。所有项都可通过环境变量覆盖，代码里不出现魔法值。

患者版只保留三类配置：服务监听、平台模型（患者不需要自带 API Key）与知识检索。
旧报告流程、按用户模型配置、聊天窗口预算等设置随对应功能一并下线。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
# 显式指向 backend/.env：不依赖进程工作目录，从任何目录启动都能读到配置
load_dotenv(BASE_DIR / ".env")

# 服务监听
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
# 热重载。开发时设 RELOAD=1；默认关闭 —— 改文件名的过程中 reloader 会在
# 中间状态重启 worker（import 找不到旧模块名），直接把请求打成 500。
RELOAD = (os.getenv("RELOAD", "0") == "1")
DATABASE_PATH = (BASE_DIR.parent / (os.getenv("OCUPANEL_DB_PATH") or "backend/ocupanel.db")).resolve()

# 平台模型：患者无需自带 API Key，所有说明文字由平台统一调用。
# 留空表示未配置：行动卡仍按规则生成，只是没有模型润色（静态模板）。
PLATFORM_LLM_API_KEY = (
    (os.getenv("PLATFORM_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip() or None
)
PLATFORM_LLM_BASE_URL = (
    (os.getenv("PLATFORM_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or "").strip().rstrip("/")
    or None
)
PLATFORM_LLM_MODEL = (
    (os.getenv("PLATFORM_LLM_MODEL") or os.getenv("OPENAI_MODEL") or "").strip() or None
)

DEFAULT_MODEL = "gpt-4.1"

# 设置资产目录后，聊天眼底技能会登记第二层任务。
FUNDUS_RESEARCH_ASSETS = (os.getenv("FUNDUS_RESEARCH_ASSETS") or "").strip()
# Select the frozen linear probe for local research jobs.
FUNDUS_RESEARCH_LINEAR_PROBE = os.getenv("FUNDUS_RESEARCH_LINEAR_PROBE", "0") == "1"
FUNDUS_RESEARCH_GLAUCOMA = os.getenv("FUNDUS_RESEARCH_GLAUCOMA", "0") == "1"
# Optional per-skill allowlist (comma-separated skill IDs). Empty means enable all fundus skills.
FUNDUS_ENABLED_SKILLS = tuple(
    item.strip() for item in (os.getenv("FUNDUS_ENABLED_SKILLS") or "").split(",") if item.strip()
)
# Worker 心跳有效期（秒）；<= 0 时跳过在线存活前置拦截（用于离线单元测试）。
FUNDUS_WORKER_STALE_SECONDS = float(os.getenv("FUNDUS_WORKER_STALE_SECONDS", "30"))
# Optional deployment profile for an independently validated threshold.
FUNDUS_PATIENT_RELEASE = (os.getenv("FUNDUS_PATIENT_RELEASE") or "").strip()
FUNDUS_GLAUCOMA_PATIENT_RELEASE = (os.getenv("FUNDUS_GLAUCOMA_PATIENT_RELEASE") or "").strip()
FUNDUS_AMD_PATIENT_RELEASE = (os.getenv("FUNDUS_AMD_PATIENT_RELEASE") or "").strip()
FUNDUS_MYOPIA_PATIENT_RELEASE = (os.getenv("FUNDUS_MYOPIA_PATIENT_RELEASE") or "").strip()
FUNDUS_PERIPHERAL_PATIENT_RELEASE = (os.getenv("FUNDUS_PERIPHERAL_PATIENT_RELEASE") or "").strip()

# 单次模型调用超时（秒）与重试次数。不设上限时一个卡住的请求能拖死整条链路。
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "60"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))
# 关闭 DeepSeek 的 thinking 模式以显著提速（1=关闭，默认关闭 thinking）
LLM_DISABLE_THINKING = (os.getenv("LLM_DISABLE_THINKING", "1") != "0")

# 上下文预算（按 token 估算，见 modules/chat/budget.py）。
# 历史给大头、工具输出给小头：工具结果只活在当前轮、不进历史。
CHAT_HISTORY_TOKENS = int(os.getenv("CHAT_HISTORY_TOKENS", "48000"))
# 最近保留全文的轮数；更早的轮次压缩成摘录。
CHAT_RECENT_TURNS = int(os.getenv("CHAT_RECENT_TURNS", "8"))
# 单条用户输入上限（字符）。原来 4000，放不下粘贴的检查单。
CHAT_INPUT_MAX_CHARS = int(os.getenv("CHAT_INPUT_MAX_CHARS", "16000"))
if CHAT_INPUT_MAX_CHARS < 1:
    raise ValueError("CHAT_INPUT_MAX_CHARS must be positive")
CHAT_OUTPUT_TOKENS = int(os.getenv("CHAT_OUTPUT_TOKENS", "4096"))
# 单次工具输出与整轮工具输出的上限（token 估算）。
CHAT_TOOL_OUTPUT_TOKENS = int(os.getenv("CHAT_TOOL_OUTPUT_TOKENS", "10000"))
CHAT_TOOL_TOTAL_TOKENS = int(os.getenv("CHAT_TOOL_TOTAL_TOKENS", "12000"))
CHAT_VISION_MAX_CALLS_PER_TURN = 4
for _budget_name, _budget_value in (
    ("CHAT_HISTORY_TOKENS", CHAT_HISTORY_TOKENS),
    ("CHAT_RECENT_TURNS", CHAT_RECENT_TURNS),
    ("CHAT_INPUT_MAX_CHARS", CHAT_INPUT_MAX_CHARS),
    ("CHAT_OUTPUT_TOKENS", CHAT_OUTPUT_TOKENS),
    ("CHAT_TOOL_OUTPUT_TOKENS", CHAT_TOOL_OUTPUT_TOKENS),
    ("CHAT_TOOL_TOTAL_TOKENS", CHAT_TOOL_TOTAL_TOKENS),
):
    if _budget_value <= 0:
        raise ValueError(f"{_budget_name} must be positive")

# 只读工具瞬时故障的退避（秒）。
CHAT_RETRY_BACKOFF_SECONDS = float(os.getenv("CHAT_RETRY_BACKOFF_SECONDS", "0.5"))
# 生成中超过该时长没有心跳就视为中断，允许同一消息 ID 接管重跑。
CHAT_TURN_STALE_SECONDS = float(os.getenv("CHAT_TURN_STALE_SECONDS", str(LLM_TIMEOUT + 30)))
if CHAT_RETRY_BACKOFF_SECONDS < 0:
    raise ValueError("CHAT_RETRY_BACKOFF_SECONDS must not be negative")
if CHAT_TURN_STALE_SECONDS <= 0:
    raise ValueError("CHAT_TURN_STALE_SECONDS must be positive")

# 患者问询
# 旧版本访客会话保留天数，供启动时清理存量。
PATIENT_GUEST_RETENTION_DAYS = int(os.getenv("PATIENT_GUEST_RETENTION_DAYS", "30"))
# 儿童资料收集由部署方在完成试点准备后开启。关闭时仍能读取、导出和删除既有资料。
EYE_RECORDS_COLLECTION_ENABLED = os.getenv("EYE_RECORDS_COLLECTION_ENABLED", "0") == "1"
EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED = os.getenv("EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED", "0") == "1"
CHILD_VISION_PLAN_COLLECTION_ENABLED = os.getenv("CHILD_VISION_PLAN_COLLECTION_ENABLED", "0") == "1"
VISIT_PREP_COLLECTION_ENABLED = os.getenv("VISIT_PREP_COLLECTION_ENABLED", "0") == "1"
if PATIENT_GUEST_RETENTION_DAYS < 0:
    raise ValueError("PATIENT_GUEST_RETENTION_DAYS must not be negative")

# 知识检索（解释与科普条款）。RAG_ENABLED=0 关闭检索工具的查询结果。
RAG_ENABLED = (os.getenv("RAG_ENABLED", "1") != "0")
# 证据条数。患者解释只需少量条款，取 12 会显著拉长提示词与耗时。
RAG_TOP_K = int(os.getenv("RAG_TOP_K", "6"))
# 相对阈值：只保留得分不低于最佳命中该比例的片段（0–1）
RAG_MIN_SCORE = float(os.getenv("RAG_MIN_SCORE", "0.35"))
# 检索模式：
#   bm25   纯关键词（零依赖，中文查询查不到英文块）
#   vector 纯多语言向量（中文查询能命中英文块）
#   hybrid 两路召回 + RRF 排名融合（默认）
RAG_MODE = (os.getenv("RAG_MODE") or "hybrid").strip().lower()
# 患者聊天默认混合检索。启动时预热，单次向量调用超时后使用 BM25。
RAG_PATIENT_HYBRID_ENABLED = os.getenv("RAG_PATIENT_HYBRID_ENABLED", "1") == "1"
RAG_PATIENT_QUERY_TIMEOUT = float(os.getenv("RAG_PATIENT_QUERY_TIMEOUT", "1.0"))
if not 0 < RAG_PATIENT_QUERY_TIMEOUT < float("inf"):
    raise ValueError("RAG_PATIENT_QUERY_TIMEOUT must be finite and positive")
# 没有词面候选时，语义通道需有足够强的最佳匹配才返回条款。
RAG_PATIENT_VECTOR_ONLY_GATE = float(os.getenv("RAG_PATIENT_VECTOR_ONLY_GATE", "0.86"))
if not 0 <= RAG_PATIENT_VECTOR_ONLY_GATE <= 1:
    raise ValueError("RAG_PATIENT_VECTOR_ONLY_GATE must be between 0 and 1")
# 多语言向量模型。用 transformers 直接加载（AutoModel + mean pooling），
# 不引入 sentence-transformers。换模型只改这里。
DEFAULT_RAG_VECTOR_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_RAG_VECTOR_REVISION = "fd1525a9fd15316a2d503bf26ab031a61d056e98"
RAG_VECTOR_MODEL = (os.getenv("RAG_VECTOR_MODEL") or DEFAULT_RAG_VECTOR_MODEL).strip()
RAG_VECTOR_REVISION = os.getenv("RAG_VECTOR_REVISION") or (
    DEFAULT_RAG_VECTOR_REVISION if RAG_VECTOR_MODEL == DEFAULT_RAG_VECTOR_MODEL else "main"
)
# Chroma 持久化目录。留空表示不使用向量库，退回每次启动在内存里编码。
RAG_VECTOR_STORE_PATH = os.getenv(
    "RAG_VECTOR_STORE_PATH",
    str(Path(__file__).resolve().parents[1] / "data" / "knowledge" / ".cache" / "chroma"),
)
# 向量相似度的绝对阈值（cosine）。e5 系列的分数整体偏高，0.78 相当于"确实相关"。
RAG_VECTOR_MIN_SCORE = float(os.getenv("RAG_VECTOR_MIN_SCORE", "0.78"))
# RRF 融合常数：score = Σ 1/(k + rank)，k 越大越平缓
RAG_RRF_K = int(os.getenv("RAG_RRF_K", "60"))
# 语言配额：为每种出现的语言保留至少 k/语言数 个位置。
RAG_LANG_QUOTA = (os.getenv("RAG_LANG_QUOTA", "1") != "0")
# 配额门控：只有最佳命中的余弦 ≥ 该值时才启用语言配额。
# 实测数据（e5-small）：相关查询 best 0.918–0.939，无关查询 best 0.852–0.867。
# 0.89 是上述两组数的中性点；启动时 retrieval.selfcheck_gate() 会复核这个值。
RAG_LANG_GATE = float(os.getenv("RAG_LANG_GATE", "0.89"))
# 同一份文档最多入选几条。0=不限。
RAG_MAX_PER_SOURCE = int(os.getenv("RAG_MAX_PER_SOURCE", "2"))

# HuggingFace 模型源，国内可设为 https://hf-mirror.com
HF_ENDPOINT = os.getenv("HF_ENDPOINT") or None

# 跨域白名单。默认放行 Vite 开发服务器（5500）与同源访问；
# 生产/单服务模式下页面与 API 同源，不需要 CORS。
_cors_raw = os.getenv("CORS_ORIGINS", "http://127.0.0.1:5500,http://localhost:5500")
CORS_ORIGINS = [o.strip() for o in _cors_raw.split(",") if o.strip()]

# 前端构建产物目录。存在则 FastAPI 直接托管页面（单服务模式）；
# 不存在时自动降级为纯 API 模式。
frontend_dist = Path(os.getenv("FRONTEND_DIST") or "frontend/dist")
# 兼容旧配置模板保存的路径。其他相对路径按仓库根目录解析。
if frontend_dist == Path("../frontend/dist"):
    frontend_dist = Path("frontend/dist")
FRONTEND_DIST = (BASE_DIR.parent / frontend_dist).resolve()

# GraphRAG 知识引擎。0=关闭（默认，退化为纯 BM25/vector），1=开启图检索路。
# 患者端不提供开关：图谱只在解释环节按平台配置参与。
GRAPH_RAG_ENABLED = (os.getenv("GRAPH_RAG_ENABLED", "0") != "0")

# 图存储后端：networkx（内存图）。
GRAPH_STORE = (os.getenv("GRAPH_STORE") or "networkx").strip().lower()


def apply_hf_endpoint() -> None:
    """把 HF_ENDPOINT 写回环境变量，供 huggingface_hub 读取。"""
    if HF_ENDPOINT:
        os.environ["HF_ENDPOINT"] = HF_ENDPOINT
    # transformers/hub 在部分版本下仍会尝试 Xet 传输，直连官方源时容易卡住
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
