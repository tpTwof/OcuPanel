# clinic_guide（门诊宣教与复查服务）

机构按门店维护的公开指南 + 患者匿名扫码只读服务。

- 契约：[门诊宣教与复查服务接口](../../../docs/业务拓展/门诊宣教与复查服务接口.md) / [OpenAPI](../../../docs/业务拓展/门诊宣教与复查服务.openapi.yaml)
- 路由前缀：`/api/clinic-guide`（7 个端点）
  - 机构侧 Bearer：`POST /stores/{store_id}/guides`、`PATCH /guides/{guide_id}`、`POST /guides/{guide_id}/publish`、`POST /guides/{guide_id}/withdraw`、`GET /guides/{guide_id}/versions`、`GET /stores/{store_id}/stats`
  - 患者侧匿名：`GET /public/{guide_code}`（不声明鉴权依赖，携带失效令牌也不返回 401）
- 归属：门店 `store_id` 与机构账号绑定（`bind_store`，入驻预置）；跨店对象与不存在对象一律 404 `指南不存在`，扫码侧 404 `指南未找到`。机构侧没有患者列表端点，也没有姓名/联系方式/问诊原文/检查数值/备注字段。
- 开关：门店 `status=ended` 时机构侧状态 `ended`，扫码侧 404；撤回后无可用版本时患者侧 `status=paused` 并显示经核实的门店联系方式。急症入口不受影响，仍走 `GET /api/patient/safety`。
- 清理策略：发布/撤回只改版本状态，旧版本永不物理删除，可追溯；`clinic_guide_events` 为审计用四元组，随门店删除级联清理。
- 安全边界：草稿与发布版分表保存，改草稿不影响已发布版；撤回恢复「仍有效且已核准」的最近版本，无历史则 `paused`。统计与事件只记 `store_id + version + result + time`（`result` ∈ `view`/`print`/`official_link_open`），没有患者身份或自由文本；患者自抄复查医嘱只留本机，机构侧不可见不可统计；不返回 `paid`/`tier`/`vip` 等付费分级字段。
- 表：`clinic_guide_stores`（关联账号 `ON DELETE CASCADE`）、`clinic_guide_guides`（关联门店级联）、`clinic_guide_versions`（关联指南级联，旧版本可追溯）、`clinic_guide_events`（关联门店级联，四元组）。
- 占位实现：机构账号开通/门店绑定流程未在契约范围，现仅提供 `service.bind_store(store_id, owner_user_id)` 供入驻预置与测试；`print` / `official_link_open` 事件没有独立端点，由 `service.record_event()` 服务内调用预留（扫码只读会自动记 `view`）。打印准备单/日历沿用现有本机流程，本模块只提供可带走的已发布有效条目。
