# M3 旧记忆撤回

日期：2026-10-28。对应 IR-008c 修复入口，接续 [重建审查](37-m3-rebuild-review.md)。

`MemoryRetirement.preview` 从明确指定的 1–128 个记录出发，沿反向依赖收集受影响记录，包括事件前提、人物认知、别名和后继事件。返回完整影响清单、出处、传播路径、正文/记忆修订与 epoch，以及预览哈希。最多扫描 50000 项记忆、确认 4096 项影响；超限阻断，不做部分撤回。

作者必须确认预览哈希与理由。`withdraw` 在同一事务内增加记忆批次、不可变撤回条目、记忆修订和 dirty 待办；失败整体回滚。预览后增加依赖或修改正文会使确认失效。请求重试返回原回执，不重复撤回；历史回执不代表当前就绪状态。

原始记录与小说正文保留。历史查询只应用其指定正文/记忆修订内的撤回；当前查询、提取上下文和新记忆依赖排除已撤回记录。`memory-record` 可查看原文及 withdrawal 修订/理由。替代内容须另用新 ID 经来源校验和作者确认，不自动重用旧人物认知。撤回事件可能使其旧关闭效果不再生效，这是作者撤回事件的版本含义，不代表系统自行推断事实。

schema v10 新增 memory_retirements。升级须显式 migrate，先完整备份；备份恢复保留撤回历史。本轮不自动升级运行资料，不重新打包。

CLI 均使用 `python -m engine.library_cli --directory <正式资料目录>`：

```text
memory-withdraw-preview <project> <branch> <roots.json>
memory-withdraw <project> <branch> <request.json> --confirm-author
```

roots.json 是记录 ID 数组。确认请求包含 request_id、epoch、base_revision、expected_memory_revision、roots、preview_hash、reason。工具不会调用模型或删除用户数据。

验证涵盖传递依赖、旧查询不变、错误来源修复、新引用拒绝、预览过期、重试、事务回滚、备份/迁移与 CLI。撤回会使当前审查批次过期，必须重新审查；ready 发布和事件重放按下一阶段实施。
