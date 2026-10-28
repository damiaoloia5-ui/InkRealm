# M2 增量记忆提取（IR-003b）

本阶段提供单章/选区提取服务、候选 Skill、来源检查与作者接受入口。它不读取全部前文，也没有证明模型能正确理解任意长篇。正式桌面创作工作流与 M3 记忆就绪水位仍待接入。

## 输入与来源

`MemoryExtractor.prepare` 固定作品、分支、正文修订、记忆修订、章节版本、hash 和选区。每次至多 32 个有序选区、共 30,000 个 Unicode 码点；目标章至多 200,000 码点，最多显式选择 128 条旧记忆。超限报错，请调用方缩小范围，不静默截断。

本地保留整章用于校验绝对坐标；发给模型的 `extraction_request` 只有选区和所选旧记忆。来源验证可能回读所选旧记忆的证据章，并复用已读正文缓存；不会为每章重新读取全书。Skill 执行快照包含本地校验范围，独立运行库有正文隐私内容，尚不在小说备份范围内。

新增 `canon-propose` 候选包，允许实体、别名、声明、事件差量和人物认知。所有声明只能 `proposed`，每条非实体记录必须有准确原句/坐标/版本，新实体另外提供 `entity_sources`。候选不能覆盖旧记录，引用只能指向输入中的旧记忆或同一候选的新记录。传闻、信念、推断、计划不能充当 `known` 客观事实。

## 检查与接受

输出检查列出新实体、认知变化、关闭旧状态和待确认客观声明等高影响项，始终 `acceptance_allowed=false`、`semantic_status=not_verified`。来源准确只说明确有这段文字，不证明模型解释正确。

作者另行选择 `selected_ids`，以 `confirm_assertion_ids` 逐项确认声明，并显式 `author_confirmed=True`。歧义未解决、漏选依赖、来源未接受、正文/记忆修订变化均拒绝；推断和计划不能升级。写入复用既有原子差量事务，失败不留半批记录。相同 proposal_id 的完全相同重试只返回原回执，改动内容则拒绝。

实体的证据保存在提议/执行记录中，schema v6 的实体表本身仍无证据字段。直接使用服务/CLI 时必须保存 prepare 的快照及候选，不能丢弃后宣称有完整实体出处。此阶段不增加 schema，也不改变现有 `generation_ready=false`；M3 再实现正式就绪/失效门禁。

## 命令行

使用隔离的正式版本库目录，不会迁移 M0 草稿：

```powershell
.venv/Scripts/python.exe -m engine.library_cli --directory .cache/example-library extraction-prepare prepare.json
.venv/Scripts/python.exe -m engine.library_cli --directory .cache/example-library extraction-check check.json
.venv/Scripts/python.exe -m engine.library_cli --directory .cache/example-library extraction-accept accept.json --confirm-author
```

- prepare.json：`project_id / branch_id / chapter_id / version_id`，可选 `ranges:[{start,end}]`、`existing_ids`。
- prepare 输出 `scope` 与 `model_inputs`；仅后者发给模型。scope 保留在本地。
- check.json：`scope` 和 `output`，output 是包含 `memory_candidate` 的原始结构对象。
- accept.json：同上，加 `selected_ids` 和可选 `confirm_assertion_ids`；JSON 内不能代替命令行作者确认。

17 项专项涵盖定向读取、选区隔离、实体来源、人物信念、版本过期、接受幂等、CLI 和离线 Skill 执行。完整回归及构建结果见 [验证记录](../VERIFICATION.md)。没有真实模型、百万字稿件或文学语义验收。
