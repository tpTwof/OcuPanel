# files（文件与附件）

患者主动上传资料的文字抽取与逐项确认；**不诊断、不填检查值、不改分级**。

- 契约：[文件与附件接口](../../../docs/业务拓展/文件与附件接口.md) / [OpenAPI](../../../docs/业务拓展/文件与附件.openapi.yaml)
- 路由前缀：`/api/files`（5 个端点；不复用草案 `/api/patient/sessions/{id}/attachments`）
  - `POST /attachments`（202，Bearer 或 X-Patient-Key）
  - `GET /attachments/{attachment_id}`
  - `POST /attachments/{attachment_id}/retry`（202）
  - `POST /attachments/{attachment_id}/confirm`（200）
  - `DELETE /attachments/{attachment_id}`（204）
- 归属：Bearer（账号会话）与 X-Patient-Key（匿名会话）二选一，同时出现 422、都缺失 401，Bearer 失效/过期 401 `登录已过期，请重新登录`（前端清 token 后改用 X-Patient-Key 重发即按匿名口径认领）；上传绑定既有 `care_sessions`，按 `user_id` 或 `guest_key_hash` 校验。对象级越权、不存在、只持匿名 key 访问账号附件一律 404 `附件不存在`，不回显归属信息。
- 开关：文件功能无独立开关；急症入口始终独立可用，仍走 `GET /api/patient/safety`。
- 清理策略：匿名附件 30 天、账号附件最长 365 天，`service.purge_expired()` 在启动时调用（无需后台定时任务）；`DELETE` 立即删除原始文件字节、识别结果与确认记录，均不可恢复。到期与主动删除不写文件名/文字。
- 安全边界：10 MiB / PDF 30 页 / 仅 PDF、JPEG、PNG（按魔数校验，超限 413、类型 415、损坏或加密 422）；原文（`original_pages`）、机器识别结果（`recognized_pages`）、确认文字（`file_confirmations`）分字段保存，固定标注「机器识别，需人工核对」。`model_input_lines()` 是下游模型/规则的唯一入口，只返回逐项确认过的文字，未确认行永不进入模型或分级流程。响应不含 `level`/`decision`/`card`/`window`；日志与错误体只记 ID、状态码、字节数与耗时，不回显文件内容。
- 表：`file_attachments`（关联 `care_sessions` / `users`，均 `ON DELETE CASCADE`）、`file_confirmations`（关联附件级联）。
- 占位实现：识别器为纯函数 `placeholder_recognize()`，不解析 PDF/图片内容、不做真 OCR，返回每页空行与 `pending_review`（库中映射为 `needs_confirmation`）。**OCR 供应商待接入**；接入时必须保持原文/识别结果分存、未确认不入模型的约束。会话归档端点、机构账号开通与真实 OCR 均不在本轮范围。
