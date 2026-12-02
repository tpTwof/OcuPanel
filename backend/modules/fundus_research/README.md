# 眼底研究推理

第二层目前用于本地研发。入口是 `python -m tools.fundus_research`，运行目录为 `backend`。患者聊天继续只展示第一层结果。

## 模型资产

运行环境沿用后端的 PyTorch 2.7 和 Transformers 4.51.3。研究环境另装与对应 PyTorch 平台匹配的 torchvision 0.22.0。把下面三个文件放到同一独立目录，使用文件原名。启动推理前会检查三个文件的 SHA-256，并严格加载官方张量。推理过程不下载资产，也不发送图片。

- [FLAIR 官方 model.safetensors](https://huggingface.co/jusiro2/FLAIR/blob/5f6bdd0a068353dc41a896ba3abdd7c0f6d35938/model.safetensors)
- [Bio_ClinicalBERT config.json](https://huggingface.co/emilyalsentzer/Bio_ClinicalBERT/blob/main/config.json) 及 [vocab.txt](https://huggingface.co/emilyalsentzer/Bio_ClinicalBERT/blob/main/vocab.txt)

适配器沿用上游的 RGB 缩放、512 像素长边和右下填充。任务 `moderate_or_higher_dr` 的原始分数为固定提示对的正向 logit 减负向 logit。默认输出分数。传入明确研究阈值时，`score >= threshold` 记为达到研究阈值，结果同时记录任务和阈值配置版本。分数只用于研究比对。[上游实现](https://github.com/jusiro/FLAIR/blob/main/flair/modeling/model.py)

## 运行

本地网页研发可在后端环境中设置 `FUNDUS_RESEARCH_ASSETS` 为模型资产目录，再用聊天菜单中的「眼底分析」上传并发送照片。默认关闭网页第二层推理。第一层确认「清晰」或「可用」后，本地 FLAIR 读取同一原图。结果保存在研发数据库的 `file_fundus_research_results`，患者正文仍展示第一层结果。

从已初始化的研发数据库读取同一账号、会话、附件。输入与第一层保存的图像摘要不匹配，或者第一层结果不允许时，模型调用次数为零。第一层上线前已上传的图片没有历史放行记录，可在原会话中重新做第一层。

当研发人员确认任务所需视野缺失时，给单图命令加 `--missing-required-field`，或在数据集样本中设置对应字段。研究推理本身尚未提供自动的任务级视野标注。

```powershell
..\.venv\Scripts\python.exe -m tools.fundus_research attachment --assets "$assetsPath" --database "$researchDb" --user "$userId" --session "$sessionId" --attachment "$attachmentId"
```

独立标注集使用 `dataset`，输入是本地 JSONL 清单，由研究人员事先确认照片为单眼彩色眼底照并标注画质。每行至少包含 `sample_id`、`patient_id`、`split`、`path`、`image_sha256`、`grade`、`quality`。照片必须在清单目录下，逐张验证 SHA-256。分组为 `development`、`validation` 或 `test`，参考分级为 0–4，画质为 `good` 或 `usable`。可附 `missing_required_field`、`device`、`site` 和已人工识别的 `duplicate_group`，跨组近重复的标识必须一致。输出逐行记录状态、分数和图像摘要。

```powershell
..\.venv\Scripts\python.exe -m tools.fundus_research dataset --assets "$assetsPath" --manifest "$manifestPath" --split validation --batch-size 4 > flair-validation.jsonl
..\.venv\Scripts\python.exe -m tools.fundus_research evaluate --manifest "$manifestPath" --split test --predictions "$flairTestResults" --threshold $flairThreshold --comparison "$visionFmTestResults" --comparison-threshold $visionFmThreshold
```

`evaluate` 可独立评价 FLAIR，或使用可选对照文件。对照文件需由取得使用权的 VisionFM 运行环境导出，同样按样本给出 `sample_id`、`image_sha256`、`task`、`model_version`、`score` 与 `status`。工具要求两边对同一清单完整覆盖。阈值分别在验证集确定。敏感度与特异度以得到分数的对应阳性和阴性为分母，并报告患者级 bootstrap 置信区间。覆盖率、不可判读率与失败率以全部评价样本为分母。

[调研与验收计划](../../../docs/眼底分析/第二层视觉模型调研.md)
