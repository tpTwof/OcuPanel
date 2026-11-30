# 文件与附件

`FilesPage.jsx` 提供文件选择、会话绑定、识别状态、重试和逐行文字核对。原文、机器识别文字和用户确认文字分别展示。可删除附件及其核对结果。

聊天内的批量上传由 [`AttachmentPicker.jsx`](../chat/AttachmentPicker.jsx) 提供，上传后可在会话中查看文件名。两处都使用同一后端附件服务。目前识别流程可演练，真实 OCR 待接入。

[后端文件与附件](../../../../backend/modules/files/README.md) · [文件与附件接口](../../../../docs/业务拓展/文件与附件接口.md)
