# OcuPanel

## 项目简介

OcuPanel 是一个眼科工具工作台。项目首页提供面向普通人的 **24 小时 AI 医生**。患者用自己的话描述情况，助手在聊天中收集和核对信息。患者点击或发送「给出建议」，助手根据当前规则评估整理出**现在做什么、最晚何时做、能自己做什么、什么变化要尽快就医**。建议随对话保留，可生成就医摘要并保存到个人记录。

从聊天侧栏底部「⋯ → 就医工具」可打开 **儿童视力成长册** 和 **就诊准备单** 等业务。左侧切换工具，右侧显示所选内容。成长册默认开放虚构样例，家长可按孩子查看、追加和打印学校筛查与门诊记录。准备单无需登录，可填写就诊安排、物品和问题，并在当前浏览器保存多份。准备单页的「我的准备单」可查看、编辑、复制、删除和打印已有记录。部署开启账号保存后，本人或受托填写成年家属准备单的用户可确认授权后跨设备找回。[业务接口](docs/业务拓展/README.md)

**眼健康档案**可按人整理检查单、定位原文、对照两次记录并打印。打开「就医工具」后可直接用虚构样例演练。完成试点准备并开启资料收集后，可用账号保存本人资料，并复用已建立的儿童档案。[眼健康档案接口](docs/业务拓展/眼健康档案接口.md)

- **平台内全程自助。** 问询、风险判断、行动建议和复评都由软件完成；不提供人工接诊、病例派单、人工审核或人工签发。需要现场检查时，AI 直接给出就医方向，由患者自行联系平台外的医疗机构。
- **入口对所有人开放，按能力交付。** 任何人都能看到急症指引并完成问询。儿童、孕产期、近期眼部手术等场景走保守的就医指引，不套用成人自护规则。
- **服务身份始终可见。** 会话、行动卡与摘要都标记为 AI 生成，24 小时指自动服务可用。产品内关闭独立确诊、处方与正式医学报告签发。



读完首屏，患者应能说清紧急程度、第一步、最晚何时做、可自行采取的措施，以及出现哪些变化要升级行动。风险未定时，患者也能看到当下可做的事。

> 本项目仅供研究和开发参考，不是医疗机构，不开展互联网诊疗。面向中国大陆部署前，需要按下文「合规边界」核对适用的监管要求。

## 安装指南

以下命令以 Windows PowerShell 和 CPU 环境为例。准备 Git、Python 3.13 和 Node.js（含 npm）。Linux 服务器安装见 [部署指南](docs/DEPLOY.md)。

1. 克隆仓库并进入项目目录。

   ```powershell
   git clone https://github.com/tpTwof/OcuPanel.git
   Set-Location OcuPanel
   ```

2. 创建 Python 虚拟环境，先安装 CPU 版 PyTorch，再安装后端依赖。

   ```powershell
   py -3.13 -m venv .venv
   $projectPython = '.\.venv\Scripts\python.exe'
   & $projectPython -m pip install torch==2.7.0 --index-url https://download.pytorch.org/whl/cpu
   & $projectPython -m pip install -r .\backend\requirements.txt
   ```

   PyTorch 只用于知识检索的多语言向量（`intfloat/multilingual-e5-small`），首次检索时会下载模型。

3. 按锁文件安装前端依赖、构建页面，并初始化后端配置。

   ```powershell
   npm.cmd --prefix frontend ci
   npm.cmd --prefix frontend run build
   if (-not (Test-Path .\backend\.env)) {
       Copy-Item .\backend\.env.example .\backend\.env
   }
   ```

4. 在 `backend/.env` 配置平台模型以启用自由聊天。患者可以直接聊天、切换话题和追问上一轮的内容。LangChain Agent 根据本轮诉求决定是否唤出一项追问。网页聊天需要模型端点支持流式工具调用。

   ```dotenv
   PLATFORM_LLM_API_KEY=sk-...
   PLATFORM_LLM_BASE_URL=https://api.deepseek.com
   PLATFORM_LLM_MODEL=deepseek-flash
   ```

   Agent 使用当前消息、本窗口按本轮话题选取的历史聊天、术语解释与症状追问原话或摘录、已识别的信号和回答、规则级别、待答题与候选问题，选择直接回复、补问或交付已请求的规则建议。未配置模型时，患者仍可使用规则问询与行动卡。急症提示由本地规则直接生成。

## 使用说明

在仓库根目录启动服务，然后打开 [本地页面](http://127.0.0.1:8000)。FastAPI 同时托管前端和 API。

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --app-dir backend
```

1. 打开 [AI 医生](http://127.0.0.1:8000/)，在聊天输入框里描述症状。输入区下沿的「我有急症」可立即在当前对话展开危险信号，无需登录。
2. 每轮聊天先检查危险信号，再按需要追问或核对信息。命中急症时，助手在普通回复里立即给出就医提示和当下措施。
3. 想看完整建议时，点击输入区下沿的「给出建议」，或直接发送这句话。助手会把当前规则评估整理为回复中的建议正文。尚未描述眼部情况时，助手会先请你说明情况。已有可评估的信息但仍有缺项时，助手可以先给建议，也可以先问一项会影响下一步的问题。
4. 从聊天输入框旁的附件按钮多选上传文档或图片，在「管理本次对话」中可粘贴检查单原文，也可在聊天里询问检查术语。聊天会显示模型生成及核对进度，正文在保存后显示。点击建议下方的「生成并保存摘要」，可在侧栏底部「⋯ → 摘要与日历」查看和下载对应版本。
5. 用「新建对话」开始另一问题，或从历史回到原窗口。已登录会话可跨设备查看并导出。匿名会话凭本机密钥恢复，默认保留 30 天，在服务启动时清理过期记录。
6. 从侧栏底部「⋯」登录或注册，在「设置与隐私 → 账号」修改昵称、头像和密码。改密需要核对当前密码，其他登录会话随后需要重新登录。

患者侧没有模式切换、没有模型参数、没有调试面板，也没有按病种选择影像模型的入口——这些都不该由患者来管。

## 配置

服务端配置位于 [`backend/.env.example`](backend/.env.example) 对应的本地 `backend/.env`，修改后重启服务。

| 配置项 | 示例 | 用途 |
| --- | --- | --- |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 后端监听地址 |
| `PLATFORM_LLM_API_KEY` | `sk-...` | 平台模型凭据。留空时，按本地规则生成建议与说明 |
| `PLATFORM_LLM_BASE_URL` / `PLATFORM_LLM_MODEL` | `https://api.deepseek.com` / `deepseek-flash` | OpenAI 兼容端点与模型名 |
| `PATIENT_MAX_QUESTIONS` | `3` | 规则评估返回的候选问题上限，聊天每轮最多展示一道 |
| `PATIENT_GUEST_RETENTION_DAYS` | `30` | 未登录记录保留天数 |
| `VISIT_PREP_COLLECTION_ENABLED` | `0` | 设为 `1` 后允许新增和更新账号就诊准备单 |
| `EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED` | `0` | 设为 `1` 后允许保存本人眼健康档案。儿童写入同时需要 `EYE_RECORDS_COLLECTION_ENABLED=1` |
| `RAG_ENABLED` / `RAG_TOP_K` | `1` / `6` | 患者病因科普与离线评估的检索开关和条数 |
| `HF_ENDPOINT` / `HF_HOME` | 按下载源和缓存位置填写 | 向量模型下载地址与本地缓存根目录 |

完整配置见 [后端 README](backend/README.md#配置)。升级到患者版时，旧版本的 `REPORT_*`、`VERIFY_*`、`CHAT_*`、`RETRIEVAL_*`、`OPENAI_API_KEY`（单用户模式）等设置不再生效；存量数据的盘点与清理见 [部署指南](docs/DEPLOY.md#存量数据)。

## 目录与文档

| 目录 | 内容 |
| --- | --- |
| [`backend/`](backend/README.md) | FastAPI、账号、患者问询与行动卡、知识检索 |
| [`frontend/`](frontend/README.md) | React 患者首页、行动卡、历史与设置 |
| [`docs/`](docs/README.md) | 架构、数据对象、部署、规则清单与验收 |
| [`samples/`](samples/README.md) | 可粘贴的检查单文字示例 |
| [`tools/`](tools/README.md) | 账号隔离检查、存量数据清理与截图工具 |

关键文档：

- [当前架构](docs/ARCHITECTURE.md)与[项目接口](docs/API.md)覆盖模块边界、请求流向和接口契约
- [数据对象](docs/DATA_MODELS.md)：`PatientFact` / `CareDecision` / `PatientAction` 与存储表
- [患者行动卡规则](docs/患者行动卡规则.md)：规则 ID、版本、来源与放行条件

## 贡献指南

1. Fork 项目并克隆自己的 Fork。
2. 从最新的 `main` 创建分支，例如 `git switch -c feature/your-change`。
3. 修改代码和相关模块 README，按改动范围运行后端测试或前端构建。

   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s backend/tests
   npm.cmd --prefix frontend run build
   ```

4. 涉及分级、行动内容或时限的改动，必须同时更新 `docs/患者行动卡规则.md` 里的规则版本与来源，并补充固定回归用例。
5. 使用 `git add` 暂存本次变更，然后执行 `git commit -m "feat: ..."`，向上游 `main` 提交 Pull Request。

接口、架构和部署说明见[文档索引](docs/README.md)。

## 合规边界

面向中国大陆部署时，建议对外使用「AI 眼科助手／24 小时眼科自助指引」并按实际功能核定上线范围。《互联网诊疗监管细则（试行）》对医疗机构开展互联网诊疗有明确要求，第十三条禁止 AI 冒用或替代医师本人提供诊疗服务，第二十一条禁止 AI 自动生成处方。产品内因此关闭独立确诊、处方和正式医学报告签发。[国家卫健委《互联网诊疗监管细则（试行）》](https://www.nhc.gov.cn/wjw/c100395/202206/262eb1058d3c4274927f67a28660e502/files/1733795761985_78363.pdf)

涉及个人信息处理时按目的最小化收集，上传前交代用途、留存与外部处理，并提供历史查看、导出与删除入口。真实数据启用前核对适用的处理依据、告知、单独同意和影响评估要求。[《个人信息保护法》第二十八至三十条、第五十五条](https://www.samr.gov.cn/zw/zfxxgk/fdzdgknr/bgt/art/2023/art_f374e8245320413181742e6d1baf4366.html)

## 许可证

本项目采用 MIT 许可证。[LICENSE](LICENSE) 保留了上游 M2-Lab@Purdue 的版权声明。

## 上游项目与致谢

OcuPanel 最初 fork 自 Purdue M2 Lab 的 MedChat。患者的自助问询、行动卡与安全分流是在本仓库后续改造中新增的；旧的报告生成、人工工作台与研究性影像分析已随本次整改退出患者主线，代码保留在版本历史中。感谢 MedChat 作者及贡献者公开原始实现。 [上游仓库](https://github.com/Purdue-M2/MedChat) · [原始论文](https://doi.org/10.1109/MIPR67560.2025.00078) · [引用方式](docs/README.md#引用)

## 联系方式

- 邮箱 <tptwo06@gmail.com>
- GitHub [@tpTwof](https://github.com/tpTwof)
- 问题反馈 [OcuPanel Issues](https://github.com/tpTwof/OcuPanel/issues)
