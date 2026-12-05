# 开发工具

| 脚本 | 用途 |
| --- | --- |
| [`check_isolation.py`](check_isolation.py) | 账号隔离验收：登录门槛、跨账号读写、历史与导出范围、旧接口是否真的下线 |
| [`backup_db.py`](backup_db.py) | 在线创建一致的 SQLite 副本并校验完整性，恢复步骤见[部署与上线验收](../docs/DEPLOYMENT.md) |
| [`legacy_cleanup.py`](legacy_cleanup.py) | 旧功能存量数据的盘点与清理（默认只盘点） |
| [`shot.py`](shot.py) | 用无头 Chrome + CDP 截图，检查页面状态 |
| [`live_samples.py`](live_samples.py) | 真实模型验收：按 L1–L8 跑一遍聊天、建议、追问续接与摘要 |

## 账号隔离检查

支持两种运行方式，退出码 0 表示全部通过（无需配置或调用真实模型）：

```powershell
# 1) 一键临时服务（推荐）：自动使用临时 SQLite + 离线服务夹具 + 127.0.0.1 系统随机端口，结束后自动停服并清理临时目录
.\.venv\Scripts\python.exe tools\check_isolation.py --spawn --cleanup

# 2) 针对已启动的本地后端（需自行确保使用临时或测试库）
.\.venv\Scripts\python.exe tools\check_isolation.py --base http://127.0.0.1:8000
.\.venv\Scripts\python.exe tools\check_isolation.py --cleanup   # 顺带删除本次创建的记录
```

它会新建两个带时间戳的账号并各自建立一条问询，然后逐项验证：

- B 读不到、改不了、删不掉 A 的记录（一律 404）；
- 未登录、过期令牌和旧访客凭据均返回 401；
- 历史与导出只包含自己的记录；
- `/api/chat/*`、`/api/report-jobs`、`/api/screening/*`、`/api/account/llm*` 返回 410。

账号本身没有删除接口，`--cleanup` 只清理问询记录；测试账号名为 `iso-a-<时间戳>` / `iso-b-<时间戳>`，方便辨认。

## 真实模型样例

不联网也能跑的部分在 `backend/tests/`；这里跑的是**真实模型**（读 `backend/.env` 的 `PLATFORM_LLM_*`）：

```powershell
.\.venv\Scripts\python.exe tools\live_samples.py              # 全量 L1–L8
.\.venv\Scripts\python.exe tools\live_samples.py --only L2,L4 # 只跑指定样例
```

临时库 + 临时附件目录，不动 `backend/ocupanel.db`；退出码 0 全过、1 有失败、2 未配置模型。
每轮的完整对话会写到 `tmp/live_samples/<时间戳>.md`，供人读文案。

## 存量数据清理

```powershell
.\.venv\Scripts\python.exe tools\legacy_cleanup.py                 # 盘点库里的旧表与旧目录
.\.venv\Scripts\python.exe tools\legacy_cleanup.py --tables --detail
.\.venv\Scripts\python.exe tools\legacy_cleanup.py --confirm --tables   # 真的删
```

默认绝不删除任何东西。执行前先停服务、备份数据库，并确认旧报告与原图是否需要归档。账号、会话与患者问询记录不在清理范围内。

## 截图

```powershell
.\.venv\Scripts\python.exe tools\shot.py http://127.0.0.1:8000/ shot.png --width 1440 --height 900
.\.venv\Scripts\python.exe tools\shot.py http://127.0.0.1:8000/ card.png --click-text "我可能有急症"
```

依赖本机 Chrome（默认 `C:\Program Files\Google\Chrome\Application\chrome.exe`）。`--auto-confirm` 把 `confirm()`/`alert()` 换成自动通过，否则截图会卡在弹窗上。

[项目 README](../README.md)
