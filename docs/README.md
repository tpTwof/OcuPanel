# 文档索引

| 文档 | 内容 |
| --- | --- |
| [项目接口](API.md) | 会话、行动卡、附件、历史管理与导出 |
| [就诊准备单接口](业务拓展/就诊准备单接口.md) | 已实现的账号接口、存量本机记录迁移和交互契约 |
| [儿童视力成长册接口](业务拓展/儿童视力成长册接口.md) | 成长册本轮增量的编辑、复诊摘要、多孩子总览与趋势口径 |
| [儿童视力规划接口](业务拓展/儿童视力规划接口.md) · [OpenAPI](业务拓展/儿童视力规划.openapi.yaml) | 随访计划的状态、提醒与打印 |
| [眼健康档案接口](业务拓展/眼健康档案接口.md) · [实现与验收](业务拓展/眼健康档案实现与验收.md) | 本人和儿童档案契约、成长册记录复用及验收用例 |
| [项目 README](../README.md) | 安装、启动、患者流程与合规边界 |
| [架构说明](ARCHITECTURE.md) | 模块边界、请求流程和设计取舍 |
| [数据对象](DATA_MODELS.md) | `PatientFact` / `CareDecision` / `PatientAction` 与存储表 |
| [患者行动卡规则](患者行动卡规则.md) | 规则 ID、版本、来源、分级顺序与发布检查清单 |
| [部署指南](DEPLOY.md) | Linux 部署、反向代理、存量数据、隐私与合规 |
| [语料覆盖矩阵](语料覆盖矩阵.md) | 可检索条款的覆盖与缺口，由脚本生成 |
| [后端 README](../backend/README.md) | API、配置、检索与后端模块索引 |
| [前端 README](../frontend/README.md) | React 页面、可访问性与开发模式 |
| [示例数据](../samples/README.md) | 可粘贴的检查单文字示例 |
| [开发工具](../tools/README.md) | 账号隔离检查、存量数据清理与截图 |

功能变更时同步维护对应模块的 README。

其他业务见[接口索引](业务拓展/README.md)。

## 引用

```bibtex
@inproceedings{liu2025medchat,
  title     = {{MedChat}: A Multi-Agent Framework for Multimodal Diagnosis with Large Language Models},
  author    = {Liu, Philip R. and Bansal, Sparsh and Dinh, Jimmy and Pawar, Aditya and Satishkumar, Ramani and Desai, Shail and Gupta, Neeraj and Wang, Xin and Hu, Shu},
  booktitle = {2025 IEEE 8th International Conference on Multimedia Information Processing and Retrieval (MIPR)},
  year      = {2025},
  pages     = {456--462},
  doi       = {10.1109/MIPR67560.2025.00078}
}
```
