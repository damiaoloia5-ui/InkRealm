# M3 重建审查证据（IR-008c 第二部分）

日期：2026-10-28。接续 [失效基础](36-m3-memory-invalidation.md)，提供作者审查证据与确定性来源失效报告；不是完整语义重建器。

## 选区与回执

`RebuildReview.prepare` 绑定当前 epoch、正文/记忆修订、章节版本及全文哈希，返回一个明确选区。每次最多 30000 Unicode code point，单章最多 200000 字符，读取前还有 800000 字节文件上限。只读取指定章节，并使用现有 blob 完整性校验，不读取整部小说。偏移保留 BOM/CRLF 的原始 code point 位置。

`submit` 必须显式作者确认，重新校验来源及选区哈希后保存不可变回执。回执包含记忆检查、连续性检查、作者说明和精确选区内的未解决问题。它记录作者的判断，不证明作者实际阅读行为或模型语义正确率。模型输出不能自动提交，也不能写入 ready。

同一选区再次审查必须引用其当前回执 `supersedes`；原回执有未解决问题时还须填写处置说明。所有历史保留。重叠选区不会隐藏别处的冲突，解决记录也不会撤回事实、修正文稿或修复自动发现的来源失效。

重复请求只在内容一致时返回原回执，包括目标后来过期时。回执明确 `current_status_not_asserted=true`；当前状态应重新查询，不能把历史成功响应当作新目标已审查。

## 覆盖与冲突报告

`report` 在一致的数据库读快照内计算：

- 每个当前已接受章节的选区覆盖、缺口及当前回执数量。未接受草稿不进入范围；没有任何已接受章节时不宣布覆盖完成。
- 原记忆来源的版本/hash 是否仍为当前接受版本，以及显式依赖图上的下游失效。每项带原证据、记录 ID 和直接失效前驱，可沿链定位旧断言与后文事件。
- 作者尚未处理的问题，以及当前有效回执清单哈希。

报告只读取结构化记录和源版本元数据，不重读正文，不调用模型，不做 token 消耗。固定上限为 10000 个已接受章节、50000 项记忆、100000 份本批次审查回执；超限直接阻断，不截断必需依赖。覆盖按章节分组、区间合并，依赖通过队列传播。

状态为 `coverage_incomplete`、`blocked` 或 `reviewed_not_ready`。三个状态都保持 `generation_ready=false`，并明确 `source_integrity_checked=false`、`semantic_consistency_verified=false`。报告中的 hash 比对不是当次 blob 回读校验；具体选区准备/提交才执行正文完整性检查。

## 本地 CLI

以下命令均以 `python -m engine.library_cli --directory <正式资料目录>` 开头：

```text
rebuild-state <project> <branch>
rebuild-jobs <project> <branch>
rebuild-report <project> <branch> --epoch 1
rebuild-history <project> <branch> --epoch 1
rebuild-prepare <project> <branch> <chapter> --epoch 1 --start 0 --end 1000
rebuild-review <project> <branch> <request.json> --confirm-author
```

review 请求字段为 `request_id`、prepare 返回的 `scope`、`supersedes`（首次 null）、`memory_review`（checked/no_relevant_memory）、`continuity_review`（checked）、`note`、`unresolved` 数组及 `resolution_note`。问题项包含 start/end/exact_quote/description。没有通用可执行代码或模型调用入口。历史查询可以查看已过期批次；当前报告不能使用旧 epoch。

## 迁移与验证边界

schema v9 仅新增不可变审查表、约束和索引；显式迁移前完整备份，失败回滚，保留 v8 待办与检查点。备份恢复包含回执；没有自动升级用户运行目录。现有规划预览包仍是 schema v7，本轮没有重打安装包。

13 项专项覆盖有界读取、区间缺口、精确引文、作者确认、重试/并发、历史回执、旧章改稿导致后章依赖失效、备份恢复、迁移失败回滚和 CLI。完整回归及构建记录见 [验证记录](../VERIFICATION.md)。

下一步仍需实现旧断言撤回、结构化事件重放和覆盖结论的最终审查，才能发布 ready 水位并接入正式生成/接受事务。本阶段未实现自动识别没有显式依赖边的语义矛盾，也没有让每写一章就重读全书。
