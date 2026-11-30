# 开发工具

| 脚本 | 用途 |
| --- | --- |
| [`check_isolation.py`](check_isolation.py) | 账号隔离验收：跨账号读写、匿名密钥、历史与导出范围、旧接口是否真的下线 |
| [`legacy_cleanup.py`](legacy_cleanup.py) | 旧功能存量数据的盘点与清理（默认只盘点） |
| [`shot.py`](shot.py) | 用无头 Chrome + CDP 截图，检查页面状态 |

## 账号隔离检查

服务运行时执行，退出码 0 表示全部通过：

```powershell
.\.venv\Scripts\python.exe tools\check_isolation.py --base http://127.0.0.1:8000
.\.venv\Scripts\python.exe tools\check_isolation.py --cleanup   # 顺带删除本次创建的记录
```

它会新建两个带时间戳的账号并各自建立一条问询，然后逐项验证：

- B 读不到、改不了、删不掉 A 的记录（一律 404）；
- 匿名记录没有密钥读不到、密钥不对读不到、本人密钥能读回；
- 历史与导出只包含自己的记录；
- `/api/chat/*`、`/api/report-jobs`、`/api/screening/*`、`/api/account/llm*` 返回 410。

账号本身没有删除接口，`--cleanup` 只清理问询记录；测试账号名为 `iso-a-<时间戳>` / `iso-b-<时间戳>`，方便辨认。

## 存量数据清理

```powershell
.\.venv\Scripts\python.exe tools\legacy_cleanup.py                 # 盘点库里的旧表与旧目录
.\.venv\Scripts\python.exe tools\legacy_cleanup.py --tables --detail
.\.venv\Scripts\python.exe tools\legacy_cleanup.py --confirm --tables   # 真的删
```

默认绝不删除任何东西。执行前先停服务、备份数据库，并按[部署指南](../docs/DEPLOY.md#存量数据)确认旧报告与原图是否需要归档。账号、会话与患者问询记录不在清理范围内。

## 截图

```powershell
.\.venv\Scripts\python.exe tools\shot.py http://127.0.0.1:8000/ shot.png --width 1440 --height 900
.\.venv\Scripts\python.exe tools\shot.py http://127.0.0.1:8000/ card.png --click-text "我可能有急症"
```

依赖本机 Chrome（默认 `C:\Program Files\Google\Chrome\Application\chrome.exe`）。`--auto-confirm` 把 `confirm()`/`alert()` 换成自动通过，否则截图会卡在弹窗上。

[项目 README](../README.md)
