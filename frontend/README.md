# 前端

React 和 Vite 构建的浏览器客户端。首页承载 AI 眼科问询，站点外壳和工作区组织登录、历史、设置以及就医工具。

## 本地启动

准备 Node.js 22 或更新版本及 npm，按 [后端启动说明](../backend/README.md#本地启动) 启动 FastAPI。在另一个 PowerShell 终端从仓库根目录运行：

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev
```

默认打开 [Vite 开发页面](http://127.0.0.1:5500)，实际端口以终端输出为准。Vite 将同源的 API 请求代理到 `http://127.0.0.1:8000`。后端端口有调整时，在启动 Vite 的终端设置代理地址，例如 `$env:API_PROXY_TARGET = 'http://127.0.0.1:8001'`。Linux 或 macOS 使用 `npm`。

在仓库根目录运行 `npm.cmd --prefix frontend run build` 生成 `frontend/dist/`。构建完成后启动 FastAPI，即可由后端同源托管页面与 API。需要把浏览器请求发往独立后端时，可按 [`.env.example`](.env.example) 配置 `VITE_API_BASE_URL`，并在后端配置允许的前端来源。

公开部署在构建前配置 `VITE_PRIVACY_POLICY_URL`，登录注册页与设置会提供指向本站 HTTPS 隐私政策的入口。浏览器冒烟包括长文本超限、首轮停止和续跑重试。

## 代码分层

| 位置 | 职责 |
| --- | --- |
| [`src/index.jsx`](src/index.jsx) | 挂载 React 应用并载入全局样式。 |
| [`src/routes.js`](src/routes.js) · [`ProjectShell.jsx`](src/components/ProjectShell.jsx) | 定义路径与页面标题，处理站点导航、登录校验和回跳。 |
| [`src/App.jsx`](src/App.jsx) | 管理问询草稿、当前会话与历史切换，协调请求进度、错误恢复以及账号状态。 |
| [`src/api.js`](src/api.js) | 统一处理请求凭据、错误和流式响应，页面组件通过这里与后端通信。错误文案只在这里翻译一次。 |
| [`src/markdown.js`](src/markdown.js) · [`src/components/Markdown.jsx`](src/components/Markdown.jsx) | 把消息与摘要按 Markdown 呈现：标题、列表、引用、代码块和粗体/斜体/行内代码。只渲染成 React 元素，输入里的标签当文字，不认 HTML 和链接。 |
| [`src/uploads.js`](src/uploads.js) | 附件数量、大小上限与聊天入口接受的文件类型。 |
| [`src/useScrollIndicator.js`](src/useScrollIndicator.js) | 会话列表与对话区共用的滚动位置指示条：原生滑块只做拖动，可见部分是圆角指示条。 |
| [`src/components/`](src/components/) | 负责页面和交互。工作区、侧栏及填写浮层提供通用布局，业务组件负责各自的表单、状态和展示。 |
| [`src/patient/`](src/patient/) · [`src/visitPrep/`](src/visitPrep/) | 存放业务辅助逻辑，例如历史建议、摘要文本、保存提示、时间格式、文件下载、日历文件生成、历史分组和准备单本机存储。 |
| [`src/base.css`](src/base.css) · [`src/tokens.css`](src/tokens.css) · [`src/styles.css`](src/styles.css) · [`src/tools.css`](src/tools.css) | 管理基础样式、主题变量、聊天与工具布局，并支持窄屏和打印。 |

页面按后端结果呈现紧急程度、行动和时限。紧急程度使用清晰的文字，颜色作为辅助。页面支持键盘操作，填写浮层统一处理焦点与关闭交互。[前端约定](AGENT.md)

「设置 → 外观／语言」由 `SettingsView.jsx` 和 `DisplaySettings.jsx` 提供。`preferences.js` 管理浏览器偏好，`tokens.css` 提供浅色和深色变量，`i18n.js` 与 `locales/en.js` 提供界面文案。新增固定文案时在渲染处使用 `t()`，并将英文加入文案表。用户内容、已保存的 AI 正文和未收录的服务端文本按原文展示。[功能与验收说明](../docs/外观与界面语言设置.md)

会话列表初次打开时从顶部开始。滚动时右侧显示位置指示，停止滚动后自动隐藏。对话区可滚动时右侧显示同款圆角浅灰指示条，停止在最新消息处时贴在底边。系统强制配色模式下使用原生滚动条。

## 业务视图

| 模块 | 职责 |
| --- | --- |
| [患者问询](src/components/patient/README.md) | 在线聊天、五段建议、附件、摘要和提醒 |
| [登录与账号](src/components/account/README.md) | 登录回跳、个人资料和密码设置 |
| [眼健康记录](src/components/eyeRecords/README.md) | 眼健康档案、儿童视力成长册与随访计划 |
| [就诊准备单](src/components/visitPrep/README.md) | 表单、授权、本机和账号存档、打印 |
| [就医导航](src/components/careNav/README.md) | 城市与院区查找、事实详情、外链确认、纠错 |
| [门诊宣教](src/components/clinicGuide/README.md) | 机构指南编辑与发布、公众指南阅读 |

## 构建与检查

在仓库根目录运行：

```powershell
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run smoke   # 需本机已安装 Chrome/Chromium，可用 CHROME_PATH 或 --browser 覆盖
```

如需同时运行后端离线回归，可在仓库根目录执行（与 [后端回归测试](../backend/tests/README.md) 一致）：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

浏览器联调时检查登录门槛、回跳、会话切换、失败重试以及窄屏和打印。接口契约见 [项目接口](../docs/API.md) 与 [业务接口索引](../docs/业务拓展/README.md)。
