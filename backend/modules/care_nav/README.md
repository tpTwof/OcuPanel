# care_nav（就医导航）

匿名可查的院区事实导航：哪个院区、从哪进、官方预约渠道、地址电话。

- 契约：[就医导航接口](../../../docs/业务拓展/就医导航接口.md) / [OpenAPI](../../../docs/业务拓展/就医导航.openapi.yaml)
- 路由前缀：`/api/care-nav`（4 个端点，全部匿名，无登录门槛）
  - `GET /cities`：覆盖城市、医院数与数据版本
  - `GET /campuses`：按城市与关键词搜索院区
  - `GET /campuses/{campus_id}`：逐项事实、出处、核实日期与有效期
  - `POST /corrections`：匿名提交字段纠错（202，只记待核实内容）
- 归属：无账号归属；院区事实由运营内容维护人维护，纠错进入维护人待办。不存在「患者列表」或私人字段。
- 开关：无业务开关。急症入口始终独立可用，仍走 `GET /api/patient/safety`，本模块不代理、不改写。
- 清理策略：纠错记录为待核实工单，当前无自动清理；院区撤下用 `status=withdrawn`（读取返回 404 `院区不存在`），不物理删除历史。令牌/随机 ID 不含患者身份。
- 安全边界：响应不含分级、时限、去向、评分、距离字段；每条公开字段带 `source_label` / `verified_at` / `valid_until` / `verification_state`，`expired` / `withdrawn` / `pending_review` 的值一律 `null`。外跳只含公开页面标识，响应同时返回 `target_org` 与 `url`，跳转前由前端展示；`disclaimer` 写明预约状态以官方渠道为准。纠错只写待核实内容，不修改公开值。
- 限流：`POST /corrections` 按客户端来源每小时至多 20 次，超出 429；进程内计数，重启即重置。
- 表：`care_nav_campuses`、`care_nav_fields`、`care_nav_links`、`care_nav_phones`、`care_nav_accessibility`、`care_nav_corrections`（后五张均外键关联院区，`ON DELETE CASCADE`）。
- 占位实现：院区建档/复核/撤下的运营维护端未在契约范围，`init_schema()` 中的院区仅为联调演示数据（只 `INSERT OR IGNORE`，不覆盖运营维护结果）；纠错受理队列 `pending_corrections()` 尚无维护端界面。
