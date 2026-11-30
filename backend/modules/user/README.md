# user

账号注册、登录、登出、个人资料和密码管理。

- `router.py`：`/api/account/*` 的 HTTP 绑定，个人资料响应禁用缓存。
- `service.py`：按当前登录身份处理昵称、头像、密码和问询概览，`me` 同时返回平台模型是否已配置。
- `repository.py`：认证后签发登录令牌、读写个人资料，以及在同一事务内更新密码哈希并吊销该账号其余令牌。
- `avatars.py`：验证图片格式、大小与像素数，统一缩放并编码为 WebP，头像数据随账号资料返回。
- `models.py` / `schemas.py`：用户身份与请求结构。

患者不再自带模型凭据：`llm_probe.py`、`/api/account/llm*` 与 `llm_configs` 表随改造下线。旧的 `llm_configs` 表若仍存在，本模块不再读写，清理见 [`tools/legacy_cleanup.py`](../../../tools/legacy_cleanup.py)。

[账号与登录接口](../../../docs/业务拓展/账号与登录接口.md) · [后端说明](../../README.md) · [离线测试](../../tests/README.md)
