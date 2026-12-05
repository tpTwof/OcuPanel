# 部署与上线验收

## 构建与启动

使用 Python 3.13 和 Node.js 22。按[后端依赖安装](../backend/README.md#本地启动)为目标系统建立新环境，先安装 CPU 版 PyTorch，再安装后端依赖。从仓库根目录执行 `npm --prefix frontend ci`，设置 `VITE_PRIVACY_POLICY_URL` 为本站已发布的 HTTPS 隐私政策地址，再执行 `npm --prefix frontend run build`。同源部署使用默认的 API 路径。

在服务进程的环境中设置以下参数。密钥通过部署平台注入。

| 配置 | 上线值 |
| --- | --- |
| `OCUPANEL_DB_PATH` | 持久、可写且有访问控制的本地磁盘路径，并预先创建父目录 |
| `FRONTEND_DIST` | 默认 `frontend/dist`，自定义可用绝对路径或相对仓库根目录的路径 |
| `PLATFORM_LLM_API_KEY`、`PLATFORM_LLM_BASE_URL`、`PLATFORM_LLM_MODEL` | 本次验收的模型凭据、端点和具体型号。文本使用流式工具调用，OCR 和图片读取还需要视觉输入 |
| `RAG_PATIENT_HYBRID_ENABLED` | 默认后台预热，索引就绪前使用 BM25。若本次只验收了 BM25，设置为 `0` |
| `FUNDUS_RESEARCH_ASSETS` | 公开环境保持为空，研究评分单独通过目标用户群的标注集验收后再开放 |

以一个应用进程运行。SQLite 和停止信号的恢复逻辑按单个应用进程部署，眼底研究 worker 属于单独的可选流程。

```bash
python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000 --workers 1
```

使用 HTTPS 反向代理接入域名，仅由代理访问应用端口。代理对登录、注册及模型请求配置限流和配额，对上传设置可容纳 25 MiB 文件总量及表单开销的请求体上限。保留 NDJSON 流式传输，关掉流响应缓冲和私有 API 缓存。访问日志与告警只保留状态、耗时和请求量，排除凭据和内容。用 `GET /healthz` 探测进程就绪，另用合成问询监测模型可用性。

## 备份与恢复

聊天附件和业务记录随 SQLite 备份。向受访问控制的目录创建新备份文件，保留加密的异地副本。脚本读取已提交的 WAL 数据并校验副本的 SQLite 完整性。

```bash
python tools/backup_db.py /var/lib/ocupanel/ocupanel.db /var/backups/ocupanel/ocupanel-2026-12-05.db
```

先在隔离环境把备份复制到一个全新的可写路径，用 `OCUPANEL_DB_PATH` 指向副本。复查账号登录、自有会话和附件、跨账号 404、导出。正式恢复时暂停写入，保留故障时的原数据库，切换配置到已验证的恢复副本后再开放流量。版本回滚时同时核对应用与数据库版本，避免旧程序读写不兼容的数据库。

## 放行条件

1. 在目标系统的干净环境安装依赖并通过[离线质量门](../backend/tests/README.md#离线质量门前后端统一命令)。在真实反向代理后用合成账号跑登录、长文本、附件、流式停止与续跑、越权 404、导出与恢复。
2. 使用目标模型和目标检索配置跑[合成评测](../backend/tools/README.md#聊天质量对照评测)。对紧急症状、附件事实和用药边界做独立用例与专业复核，另外模拟模型不可用并检查错误及重试。自动契约检查用于核对软件行为。
3. 运营方核实模型供应商对文字、工具结果和图像的数据保留与训练设置，在实际站点的隐私政策中写明处理方、用途、保留及删除方式。测试登录页可在提交个人资料前打开该政策。
