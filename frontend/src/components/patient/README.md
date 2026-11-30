# 患者聊天界面

- `ConversationView.jsx` 使用普通消息显示 Agent 回复。点击「给我建议」时发送 `finish_assessment=true`，同一条助手消息展示五段建议。
- 检查资料通过聊天输入区的附件选择器上传文件或图片。用户发送请求后，Agent 在当前会话内调用工具读取附件。
- 请求失败显示错误状态。消息内「保存摘要」保存对应的建议，`SessionPanel.jsx` 提供提醒和会话删除入口。
- `ConversationView.jsx` 的对话区把原生滑块留在原处只做拖动，可见的位置指示条由圆角浅灰条呈现，位置和长度随滚动更新（与侧栏共用一个 `useScrollIndicator`）。
- 对话页尾部有「固定急症清单」折叠块：内容来自 `/api/patient/safety` 的规则表，不是模型生成的；模型或网络出错时自动展开，所以模型不可用时患者仍能看到急症清单。
- 平台登录门槛由 [ProjectShell](../ProjectShell.jsx) 处理。

[前端说明](../../../README.md) · [后端接口](../../../../docs/API.md)
