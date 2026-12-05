# 后端

后端提供 FastAPI 服务，负责身份与数据归属校验、业务流程、数据存储和模型接入。构建前端后，同一服务也可以托管页面。

## 本地启动

准备 Python 3.13。以下命令在仓库根目录运行，以 Windows PowerShell 和 CPU 环境为例。

```powershell
py -3.13 -m venv .venv
$projectPython = '.\.venv\Scripts\python.exe'
& $projectPython -m pip install torch==2.7.0 --index-url https://download.pytorch.org/whl/cpu
& $projectPython -m pip install -r .\backend\requirements.txt

if (-not (Test-Path .\backend\.env)) {
    Copy-Item .\backend\.env.example .\backend\.env
}

& $projectPython -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Linux 和 macOS 可用 `python3.13 -m venv .venv` 创建环境，再以 `./.venv/bin/python` 执行相同的 pip 和 Uvicorn 命令。首次配置时将 `backend/.env.example` 复制为 `backend/.env`。

服务默认监听 `127.0.0.1:8000`。启动时初始化和增量迁移 `backend/ocupanel.db`，并清理已过期登录态、旧访客会话和附件。开发时可另开终端启动 Vite。若要使用同源页面，先按前端 README 构建 `frontend/dist/`，再启动 FastAPI 并打开 [本地页面](http://127.0.0.1:8000)。[前端启动与构建](../frontend/README.md)

## 配置

服务端配置集中在 [`backend/.env.example`](.env.example)，修改本地 `backend/.env` 后重启服务。

- 平台对话由 `PLATFORM_LLM_API_KEY`、`PLATFORM_LLM_BASE_URL` 和 `PLATFORM_LLM_MODEL` 配置，使用支持流式工具调用的 OpenAI 兼容模型。平台模型不可用时，聊天显示生成错误。
- 聊天图片的类型识别、画质评估和 OCR 使用同一平台模型的视觉输入。扫描版 PDF 由 PDFium 渲染为单页图片，再交给模型识别。
- 患者科普默认先用 BM25 服务，同时在后台预热固定版本的向量索引。首次构建可能下载权重，预热未完成或向量检索失败、超时时继续使用 BM25。[知识检索](modules/knowledge/README.md)
- 语料检索、资料收集和数据保留的设置按用途列在配置模板中。真实资料收集的开关默认关闭，具体影响见各业务 README。
- 上面的 Uvicorn 命令通过 `--host` 和 `--port` 指定监听地址。前端联调时，Vite 的代理地址应指向同一后端。
- `OCUPANEL_DB_PATH` 和 `FRONTEND_DIST` 支持绝对路径及相对于仓库根目录的路径。生产环境的持久化数据库、HTTPS 网关、备份和验收见[部署与上线验收](../docs/DEPLOYMENT.md)。

## 代码分层

| 位置 | 职责 |
| --- | --- |
| [`main.py`](main.py) | 组装应用，注册中间件、路由和统一异常处理，并管理启动清理及前端静态文件托管。 |
| [`database.py`](database.py) | 编排各模块的建表及增量迁移。具体表与查询由所属模块管理。 |
| [`core/`](core/) | 加载配置，提供路径、应用异常、SQLite 连接和事务能力。 |
| [`common/`](common/) | 提供跨模块的 HTTP 依赖、账号身份解析、分页游标和运行检查。 |
| [`modules/`](modules/) | 按业务组织代码。路由负责 HTTP 绑定，`schemas.py` 描述并校验请求与响应，服务层编排用例、权限与事务，仓储层负责持久化，领域模型和判定逻辑留在所属模块。 |
| [`data/knowledge/`](data/knowledge/corpus/) | 保存知识语料和演示材料。 |
| [`tests/`](tests/README.md) · [`tools/`](tools/README.md) | 离线回归与后端维护脚本。 |

## 业务模块

| 模块 | 职责 |
| --- | --- |
| [对话与问询](modules/chat/README.md) | 在线聊天、分级、五段建议、附件读取、摘要和提醒 |
| [历史会话](modules/conversation/README.md) | 跨会话检索、整理、消息阅读与导出 |
| [账号](modules/user/README.md) | 注册、登录、个人资料及密码管理 |
| [知识检索](modules/knowledge/README.md) | 语料加载、患者科普检索及离线评估 |
| [眼健康记录](modules/eye_records/README.md) | 成长册、眼健康档案及儿童视力随访 |
| [就诊准备单](modules/visit_prep/README.md) | 准备单的账号保存、授权及版本管理 |
| [文件与附件](modules/files/README.md) | 会话附件、识别状态及逐项核对 |
| [就医导航](modules/care_nav/README.md) | 公开院区信息及纠错 |
| [门诊宣教](modules/clinic_guide/README.md) | 门店指南编辑、发布及公开阅读 |

## 检查

在仓库根目录运行离线回归。用例分组见 [测试说明](tests/README.md)。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests
```

### 平台模型自检

配置平台模型后，在 `backend/` 运行 `..\.venv\Scripts\python.exe -m common.utils`。自检向配置的端点发送合成请求，验证文本补全与结构化工具调用。

[后端约定](AGENT.md) · [架构说明](../docs/ARCHITECTURE.md) · [项目接口](../docs/API.md) · [数据对象](../docs/DATA_MODELS.md)
