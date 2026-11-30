# OcuPanel 部署指南

本指南给出 Linux 单进程部署步骤。当前实际验证环境是 Windows + Python 3.13.3、Node 24.15.0 / npm 11.12.1；Linux 的 Python 3.13 安装与依赖仍需在目标机器验证，不应直接采用发行版默认 Python 并假定兼容。

整体形态：**Nginx（443/80）→ Uvicorn（127.0.0.1:8000）→ 单进程同时托管 API 与前端页面**。前端构建产物由 FastAPI 自己托管，线上只需要跑一个进程，不需要 Node 常驻。

---

## 0. 先确定五件事

| 决策项 | 建议 | 原因 |
| --- | --- | --- |
| 服务器配置 | **2 核 4G 起步**，磁盘 20G+ | 容量需在目标环境测量 |
| GPU | **不需要** | 患者版使用规则分级和固定术语说明 |
| 出网 | 患者网页可离线运行 | 离线评估使用向量检索时才下载权重 |
| 平台模型 | 一个可用的 OpenAI 兼容端点与 Key | 旧版非急症问询接口的可选说明附句 |
| 域名 | 想要 HTTPS 就需要；国内服务器还需**先备案**才能用 80/443 | 没备案可先用高位端口 + IP 访问，但浏览器会报不安全 |

患者网页通过 HTTP 流接收聊天、建议和摘要。部署验收要测量规则处理、事务并发和首次收到回复正文的耗时。

---

## 1. 服务器初始化

```bash
# 以 root 登录后
apt update && apt upgrade -y

# 安装基础工具与 Python 3.13
apt install -y git curl nginx build-essential python3.13 python3.13-venv python3.13-dev
node -v   # 需要 Node 20+ 来构建前端；也可以在本机构建后只上传 dist
```

创建运行账号：

```bash
useradd -m -s /bin/bash ocu
```

## 2. 部署代码

```bash
su - ocu
git clone https://github.com/tpTwof/OcuPanel.git
cd OcuPanel

python3.13 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install torch==2.7.0 --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r backend/requirements.txt

# 构建前端（不打算在服务器上装 Node 时，改为本地 npm run build 后上传 frontend/dist）
npm ci --prefix frontend
npm run build --prefix frontend

cp backend/.env.example backend/.env
```

## 3. 配置

编辑 `backend/.env`，至少确认下面几项：

```dotenv
PLATFORM_LLM_API_KEY=sk-...
PLATFORM_LLM_BASE_URL=https://api.deepseek.com
PLATFORM_LLM_MODEL=deepseek-flash

HOST=127.0.0.1
PORT=8000

# 国内服务器建议
HF_ENDPOINT=https://hf-mirror.com
```

配置说明见 [后端 README](../backend/README.md#配置)。患者版不再读取 `REPORT_*`、`VERIFY_*`、`CHAT_*`、`RETRIEVAL_*` 与单用户模式的 `OPENAI_API_KEY`；升级时把这些旧项删掉，避免误以为还在生效。

首次启动会：

1. 建表与迁移（给旧库补 `conversations.kind`）；
2. 清理过期登录态与超过 `PATIENT_GUEST_RETENTION_DAYS` 的匿名记录；
3. 患者请求使用移植到本地的规则与术语说明；向量评估按需单独运行。

## 4. systemd 服务

`/etc/systemd/system/ocupanel.service`：

```ini
[Unit]
Description=OcuPanel patient care service
After=network.target

[Service]
Type=simple
User=ocu
WorkingDirectory=/home/ocu/OcuPanel
Environment=OMP_NUM_THREADS=2
Environment=MKL_NUM_THREADS=2
ExecStart=/home/ocu/OcuPanel/.venv/bin/python -m uvicorn main:app \
  --host 127.0.0.1 --port 8000 --app-dir backend
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable --now ocupanel
systemctl status ocupanel
journalctl -u ocupanel -f
```

日志里只会出现会话 id、级别、条数等结构化信息，不写患者原文与资料内容；如果自行加了调试输出，发布前务必删掉。

## 5. Nginx 反向代理

`/etc/nginx/sites-available/ocupanel`：

```nginx
server {
    listen 80;
    server_name your.domain.com;

    client_max_body_size 2m;   # 患者版只有文本请求，不需要大 body
    proxy_read_timeout 90s;    # 一次问询最多一次模型调用，给足但不无限等

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
ln -s /etc/nginx/sites-available/ocupanel /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

证书用 `certbot --nginx -d your.domain.com` 即可。

聊天和摘要响应使用 `X-Accel-Buffering: no`。部署时让反向代理保留后端的禁缓冲设置，确保逐行响应能立即到达浏览器。

## 6. 备份与恢复

需要备份的只有三样：

| 对象 | 路径 | 说明 |
| --- | --- | --- |
| 数据库 | `backend/ocupanel.db`（含 `-wal` / `-shm`） | 账号、会话、患者问询记录 |
| 语料与检索快照 | `backend/data/knowledge/` | 语料与 `chroma` 缓存；可重建，但重建要重新编码 |
| 配置 | `backend/.env` | 平台模型与运行参数 |

```bash
# 用 sqlite 的在线备份，避免直接拷走写了一半的库
sqlite3 backend/ocupanel.db ".backup '/backup/ocupanel-$(date +%F).db'"
```

恢复时停服务、替换数据库文件、重启。`backend/data/knowledge/.cache/` 可以删掉让程序重新生成。

## 7. 发布检查

```bash
# 后端离线回归
.venv/bin/python -m unittest discover -s backend/tests

# 服务起来后的在线自检（账号隔离、匿名密钥、旧接口下线）
.venv/bin/python tools/check_isolation.py --base http://127.0.0.1:8000 --cleanup
```

人工走查一遍：首页断网时仍能看到急症清单；急症选项在未登录状态下能出卡；模型不可用时有 `degraded` 提示但行动不变。

## 8. 存量数据

改造前的数据不会被新版本自动删除，也不会再被读写。升级后按下面的顺序处理：

1. **盘点**（不删任何东西）：

   ```bash
   python tools/legacy_cleanup.py
   python tools/legacy_cleanup.py --tables --detail
   ```

2. **决策**：旧报告、原图与用户自配凭据分别处置。需要留存的先导出或归档，保存原有来源与校验状态。
3. **执行**（服务已停止、数据库已备份）：

   ```bash
   systemctl stop ocupanel
   python tools/legacy_cleanup.py --confirm --tables   # 删除旧表
   python tools/legacy_cleanup.py --confirm --files    # 删除旧影像/报告目录
   systemctl start ocupanel
   ```

4. **验证**：登录历史仍可回看（旧会话显示为只读），患者问询、急症指引、附件文字与导出都仍然可用。

`llm_configs` 里存的是用户自配的 API Key（已加密）。清理前请确认这些用户已知晓需要改为由平台提供模型服务，并同步清理备份文件中的同名字段。

## 9. 隐私与合规

- **最小化收集**：只保存分级与给出行动所必需的症状、点选、眼别、时间；不收集身份证件、人脸或与问诊无关的信息。
- **上传前说明**：粘贴检查单文字前，页面会说明用途、留存方式与"不会用于训练"；设置页集中列出收集范围与外部处理。
- **历史、导出与删除**：患者可逐条删除，也可导出整份 JSON。未登录记录默认 30 天后自动清理。
- **外部处理**：连续对话在服务端本地处理。启用旧版非急症解释时，平台模型只收到级别和固定选项。选择供应商时仍需核对其留存与数据流。
- **日志**：只记录结构化字段；不要把患者原文、资料内容或模型请求原文写进日志。
- **合规评估**：面向中国大陆部署前，核对《互联网诊疗监管细则（试行）》与《个人信息保护法》的适用要求（告知、单独同意、影响评估），并按实际功能核定对外名称与上线范围。产品内不提供确诊、处方与正式医学报告签发。
- **真实数据**：在完成上述评估前，生产环境请使用合成数据或内部测试账号。

## 10. 监控建议

| 指标 | 为什么要看 |
| --- | --- |
| 首个可用行动的耗时（P50/P95） | 患者最在意"多久能告诉我该做什么" |
| 降级率（`card.degraded`） | 旧版非急症接口的可选模型说明回退率 |
| 急症卡占比与按级别的分布 | 突然偏移通常意味着规则或信号识别出了问题 |
| 410 响应计数 | 有旧客户端仍在调用已下线的接口 |
| 数据库大小与匿名记录清理结果 | 匿名记录堆积往往意味着保留天数配置不当 |

出现严重漏分流、眼别合并错误、自动给药或跨会话泄露时，先暂停相关功能、退回静态急症指引与基础就医方向，再排查。
