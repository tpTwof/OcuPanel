# 眼底研究推理

本地查询入口是 `python -m tools.fundus_research`，运行目录为 `backend`。聊天在等待后台任务时可展示流式进展。开发阶段，患者聊天和本地 `status` 使用同一个后台任务的实际分数和对应阈值。

## 模型资产

运行环境沿用后端的 PyTorch 2.7 和 Transformers 4.51.3。研究环境另装与对应 PyTorch 平台匹配的 torchvision 0.22.0。把下面三个文件放到同一独立目录，使用文件原名。启动推理前会检查三个文件的 SHA-256，并严格加载官方张量。推理过程不下载资产，也不发送图片。

- [FLAIR 官方 model.safetensors](https://huggingface.co/jusiro2/FLAIR/blob/5f6bdd0a068353dc41a896ba3abdd7c0f6d35938/model.safetensors)
- [Bio_ClinicalBERT config.json](https://huggingface.co/emilyalsentzer/Bio_ClinicalBERT/blob/main/config.json) 及 [vocab.txt](https://huggingface.co/emilyalsentzer/Bio_ClinicalBERT/blob/main/vocab.txt)

适配器沿用上游的 RGB 缩放、512 像素长边和右下填充。任务 `moderate_or_higher_dr` 的原始分数为固定提示对的正向 logit 减负向 logit。默认输出分数。传入明确研究阈值时，`score >= threshold` 记为达到研究阈值，结果同时记录任务和阈值配置版本。分数只用于研究比对。[上游实现](https://github.com/jusiro/FLAIR/blob/main/flair/modeling/model.py)

## 运行

### 后台任务

本地网页研发可在后端环境中设置 `FUNDUS_RESEARCH_ASSETS` 为模型资产目录。启用后，聊天菜单中的「眼底分析」在第一层放行原图时登记第二层任务，当轮最多等待后台任务 70 秒，再由 Agent 生成最终回复。先启动后端完成数据库初始化或升级，再在另一个终端启动本地 worker，指向网页所用的同一数据库。网页自动登记默认关闭。

```powershell
..\.venv\Scripts\python.exe -m tools.fundus_research worker --assets "$assetsPath" --database "$researchDb"
..\.venv\Scripts\python.exe -m tools.fundus_research status --database "$researchDb" --user "$userId" --session "$sessionId" --attachment "$attachmentId"
..\.venv\Scripts\python.exe -m tools.fundus_research submit --database "$researchDb" --user "$userId" --session "$sessionId" --attachment "$attachmentId"
```

- `submit` 手动登记或复用任务。首次手动提交时可加 `--missing-required-field`，直接记录不可判读。任务级视野的自动判断仍需验证。启用网页自动登记的环境，研究人员可用下节的单图命令独立记录这类样本。
- `status` 输出当前放行及当前模型配置对应的任务，包含原图摘要、任务与权重版本、预处理版本、状态、尝试次数以及成功时的原始分数。`signal` 与聊天元数据统一使用一套规范枚举：`signal_detected`、`signal_not_detected`、`trial_review_suggested`、`trial_inconclusive`、`threshold_pending`。命令限具备本地研发数据库访问权的运行人员使用。
- `worker` 默认常驻进程运行，在空闲与推理期间持续刷新版本心跳。每个子进程只加载一次 FLAIR 权重，同一附件登记多项任务时按批领取并共享一次图像特征计算。单次超时会终止卡住的子进程并自动重建。聊天登记前默认检查最近 30 秒内的兼容 worker 心跳，缺席或版本不匹配时结束评分等待。可用 `FUNDUS_WORKER_STALE_SECONDS` 调整时限，设为 0 关闭核验。
- `dataset` 和 `attachment` 的成功评分同样使用 `threshold_pending`、`trial_review_suggested` 或 `trial_inconclusive`。冻结线性分类器的参数校验和评分计算在 CLI 与 worker 间共用。
- 网页对成功评分的项目显示原始分数、阈值状态及评分说明，采用与本地 `status` 相同的实际分数。已移除 `FUNDUS_PATIENT_VISIBILITY`。`FUNDUS_ENABLED_SKILLS` 可按需指定技能白名单。
- 任务与放行记录及第一层 `vision_model` 关联。平台切换视觉模型、新的第一层检查取代放行后，或原附件、会话被删除或清理后，旧放行或对应任务不再被新模型误用。已有 `file_fundus_research_results` 保留为历史研发记录，新任务记录在 `fundus_research_jobs`。

### 第三轮冻结分类器

在后端、worker 和本地查询终端同时设置 `FUNDUS_RESEARCH_LINEAR_PROBE=1`，在后台任务中使用冻结的 FLAIR 线性分类器 `flair-dr-linear-probe-v1`。默认值为 `0`，后台运行原始提示词打分。独立的 `attachment` 与 `dataset` 命令可通过 `--scorer linear_probe` 离线复现与线上完全一致的线性分类器评分。

线性分类器在同一 FLAIR 图像特征上应用仓库内固化并校验的参数。冻结阈值为 `0.2282363966360309`。达到阈值时，`status` 与聊天的 `signal` 统一为 `trial_review_suggested`，阈值以下为 `trial_inconclusive`，无法判读或失败时为空。第 2、3 轮阈值脚本与冻结报告已归档在 `backend/tools/fundus_validation/`，可运行 `python -m tools.fundus_validation.round3_cross_source verify` 校验权重与报告一致性。[跨来源实测](../../../docs/眼底分析/第二层模型检查.md#第三轮实测与发布状态)

### 独立单图与数据集验证

从已初始化的研发数据库读取同一账号、会话、附件。输入与第一层保存的图像摘要不匹配，或者第一层结果不允许时，模型调用次数为零。第一层上线前已上传的图片没有历史放行记录，可在原会话中重新做第一层。

当研发人员确认任务所需视野缺失时，给单图命令加 `--missing-required-field`，或在数据集样本中设置对应字段。研究推理本身尚未提供自动的任务级视野标注。

```powershell
..\.venv\Scripts\python.exe -m tools.fundus_research attachment --assets "$assetsPath" --database "$researchDb" --user "$userId" --session "$sessionId" --attachment "$attachmentId"
```

独立标注集使用 `dataset`，输入是本地 JSONL 清单，由研究人员事先确认照片为单眼彩色眼底照并标注画质。支持全部 5 个专病任务（`--task moderate_or_higher_dr | glaucoma_optic_disc | amd_macular_findings | pathologic_myopia_fundus | retinitis_pigmentosa_fundus`）及 `--scorer {prompt,linear_probe}`。每行至少包含 `sample_id`、`patient_id`、`split`、`path`、`image_sha256`、`quality`，以及参考分级 `grade`（糖网 0–4）或二元参考标签 `label`（0/1 或布尔值）。可附 `task`、`eye`（`OD`/`OS` 等）、`missing_required_field`、`device`、`site` 和 `duplicate_group`。`evaluate` 额外报告患者级 AUROC 95% 区间，传入 `--low-threshold` 时输出双阈值三态拒识统计；`multi-evaluate` 用于计算同图多项目联合评估时「至少出现一项误提示」的比例。

```powershell
..\.venv\Scripts\python.exe -m tools.fundus_research dataset --assets "$assetsPath" --manifest "$manifestPath" --split validation --batch-size 4 > flair-validation.jsonl
..\.venv\Scripts\python.exe -m tools.fundus_research calibrate --manifest "$manifestPath" --predictions flair-validation.jsonl --target-sensitivity $validationSensitivity > flair-calibration.json
..\.venv\Scripts\python.exe -m tools.fundus_research evaluate --manifest "$manifestPath" --split test --predictions "$flairTestResults" --threshold $flairThreshold --comparison "$visionFmTestResults" --comparison-threshold $visionFmThreshold
```

`evaluate` 可独立评价 FLAIR，或使用可选对照文件。对照文件需由取得使用权的 VisionFM 运行环境导出，同样按样本给出 `sample_id`、`image_sha256`、`task`、`model_version`、`score` 与 `status`。工具要求两边对同一清单完整覆盖。阈值分别在验证集确定。敏感度与特异度以得到分数的对应阳性和阴性为分母，并报告患者级 bootstrap 置信区间。覆盖率、不可判读率与失败率以全部评价样本为分母。

`calibrate` 只接收验证集的预测，按事先给定的目标敏感度选取满足目标的最高分界，分数等于分界的样本计为达到。使用生成报告中的固定阈值评价测试集。缺少患者分组的公开数据可使用 `dataset --split test --image-only` 和 `evaluate --split test --image-only` 做图像级探索评估。此模式允许 `patient_id: null` 和 `quality: "unknown"`，患者数和患者级置信区间留空。这类数据只进入测试分组。

[调研与验收计划](../../../docs/眼底分析/第二层视觉模型调研.md)

### 可选阈值档案

在独立标注集验证当前单图工作流后，可设置 `FUNDUS_PATIENT_RELEASE` 指向对应的阈值档案。变量沿用现有名称。空值时，冻结糖网分类器仍使用自身的试用阈值。原始提示词分数显示「复核阈值待定」。档案包含以下字段：

| 字段 | 内容 |
| --- | --- |
| `release_id`、`validation_reference` | 固定发布标识和本项目对应的验收报告引用 |
| `task`、`task_version` | `moderate_or_higher_dr`、`flair-dr-logit-margin-v1` |
| `model_revision`、`preprocess_version` | FLAIR 固定权重提交、`rgb-long-side-512-bottom-right-pad-v1` |
| `view_check_version`、`vision_model` | `fundus-required-views-v1`、经验收的图像类型、画质和视野检查模型 ID |
| `required_views` | 验收定义的必要区域，从 `macula`、`optic_disc` 中选择 |
| `threshold` | 在验证集冻结、通过独立测试集验收的有限数值 |

第一层放行并确认任务所需视野后，服务等待同一原图的推理结果。发送回复前复核原图和任务评分。应用阈值档案时，服务同时核对版本与指纹，并把标识保存在消息中。撤回可选档案后，新请求仍显示实际评分，回到项目自身的阈值状态。

### 糖网冻结分类器的阈值档案

网页后端与 worker 都设置 `FUNDUS_RESEARCH_LINEAR_PROBE=1`。如需记录额外的阈值档案标识，网页后端的 `FUNDUS_PATIENT_RELEASE` 可指向 JSON，沿用上表的字段，填写以下值：

| 字段 | 试用值 |
| --- | --- |
| `release_id` | 如 `flair-linear-probe-trial-v1` |
| `validation_reference` | 本项目第三轮跨来源实测的报告引用 |
| `task_version` | `flair-dr-linear-probe-v1` |
| `model_revision` | `5f6bdd0a068353dc41a896ba3abdd7c0f6d35938` |
| `required_views` | `["macula", "optic_disc"]` |
| `threshold` | `0.2282363966360309` |

`vision_model` 填当前环境用于类型、画质和视野检查的模型 ID。试用文案显示评分与阈值，并说明「达到复核阈值，提示值得眼科医生复核」或「未达到复核阈值，本次仍无法据此排除相关病变」。消息状态分别为 `trial_review_suggested` 和 `trial_inconclusive`。

### 青光眼相关视盘影像

选择「视盘与视神经分析」后，聊天为视盘清楚可见且通过第一层的原图登记独立任务 `glaucoma_optic_disc`，版本为 `flair-glaucoma-logit-margin-v1`。原变量 `FUNDUS_RESEARCH_GLAUCOMA=1` 继续控制兼容入口是否也包含该项。分数来自固定 FLAIR 权重下，视杯凹陷伴神经网膜缘变薄的描述与正常视盘描述的相似度差。本地 `submit` 和 `status` 支持 `--task glaucoma_optic_disc`。手动登记时需确认视盘可见；缺失时加 `--missing-required-field`。

青光眼当前没有内置阈值。未配置 `FUNDUS_GLAUCOMA_PATIENT_RELEASE` 时，患者聊天和本地查询都显示分数，结果状态为 `threshold_pending`。通过独立验证后，可用该变量指向阈值档案，`task`、`task_version` 填上述值，`required_views` 填 `["optic_disc"]`，其他字段沿用前文格式。糖网和青光眼可在同一条回复里显示。某项所需视野不足时，仍可返回其他项目的结果。

### 年龄相关黄斑变性影像

「黄斑分析」只登记 `amd_macular_findings`，要求黄斑清楚可见。版本 `flair-amd-logit-margin-v1` 使用原始彩照，对比包含玻璃膜疣、视网膜色素变化的描述与对照描述，输出两者的 FLAIR 分数差。本地 `submit` 和 `status` 支持 `--task amd_macular_findings`。当前只展示影像评分和「复核阈值待定」，尚无独立阈值验证。

### 病理性近视相关眼底改变

「近视相关眼底分析」只登记 `pathologic_myopia_fundus`，要求黄斑和视盘清楚可见。版本 `flair-pathologic-myopia-logit-margin-v1` 对比后极部斑片状脉络膜视网膜萎缩与对照描述。本地 `submit` 和 `status` 支持 `--task pathologic_myopia_fundus`。网页显示评分及「复核阈值待定」。[PALM 原始数据论文](https://www.nature.com/articles/s41597-024-02911-2)

### 视网膜色素变性相关影像

「周边视网膜分析」只登记 `retinitis_pigmentosa_fundus`，要求可辨认后极部以外的中周边视网膜和血管。中央彩照在周边视野检查时拦截。版本 `flair-retinitis-pigmentosa-logit-margin-v1` 对比中周边骨细胞样色素沉积、视网膜血管变细与对照描述。本地 `submit` 和 `status` 支持 `--task retinitis_pigmentosa_fundus`。网页显示评分及「复核阈值待定」。[NEI 视网膜色素变性检查说明](https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/retinitis-pigmentosa)
