# M2 基础规划后端（IR-006p）

提供脑洞方向、读者承诺、基础总纲与近期章纲的候选 Skill、不可变版本、作者选用、局部修改与生成引用。P02 的可视化编辑页面留在 M3 接入；此阶段不是完整脑洞到正文的桌面闭环。

## 同一个规划的两种阅读方式

PlanContent 包含一至五个方向、明确目标读者、作者选择的方向 ID、最多 32 个事件弧和近期 100 个章纲、保护约束与待决定事项。方向记录前提、读者承诺、冲突及情绪代价；事件弧与章纲同时保留可读自然段和具体转折/场景动作。

`narrative_view` 从同一个结构生成，不能另存一份脱节的自然段总纲。节点 ID 唯一，章纲按位置排列，依赖只指向同包更早章纲；不自动创造全书远期依赖，M6 扩展跨卷规模与规划范围。

新 `story-planning` 候选 Skill 分两步：尚未选择方向时只提供方向候选；作者选定之后再扩展总纲和近期章纲。输出检查拒绝模型替作者选择、更换目标读者、修改已选方向/承诺或遗漏旧保护约束。叙事因果、人物情绪和真实吸引力仍需作者审阅，不以字段齐全证明质量。

## 版本、修改与事实隔离

PlanStore.save 永远保存候选，select 必须作者确认，使用规划修订/当前指针/正文修订三项核对。选择事件与版本均不可变；相同请求的相同重试返回原回执，内容变化拒绝。两个并发选用只有一个成功。撤下规划用 version_id=null，不删除历史。

revise 按路径、准确旧文本和新文本创建子版本，最多 64 项原子替换；任一原文/路径不符则不保存。不能通过文字替换改 ID、依赖或选方向，结构调整应另存完整版本。候选修改不会自动移动作者已选指针。

规划有独立修订，不推进正式正文或记忆水位，不写 CanonFact。模型版本须附 source_run_id，该标识是调用方提供的追溯信息，不凭字符串宣称已核验实际模型来源；M3 工作流再绑定正式执行回执。

generation_reference 只从作者当前选定版本取指定章纲、所属事件弧及方向，标注 planned_not_occurred、is_canon=false、generation_authorized=false。未选方向或待决定事项未解决时拒绝。引用固定版本 hash、规划修订与当前正文修订，重用须复查；正文变化使旧引用失效，但不删除整份未来规划，新调用可在新基准下重新引用。

## schema v7 与恢复

v7 仅新增 plan_versions、plan_heads、plan_selections 和历史保护触发器。现有 v1–v6 不能静默打开升级，须显式 migrate；升级前备份数据库与全部引用正文，DDL 事务失败回滚。完整备份已识别 v7 规划表及数量，恢复到新目录，旧备份保持原版本并提示迁移。M0 原型仍不自动转换成正式资料库。

```powershell
.venv/Scripts/python.exe -m engine.library_cli --directory LIBRARY migrate
.venv/Scripts/python.exe -m engine.library_cli --directory LIBRARY plan-state PROJECT BRANCH
.venv/Scripts/python.exe -m engine.library_cli --directory LIBRARY plan-save PROJECT BRANCH request.json
.venv/Scripts/python.exe -m engine.library_cli --directory LIBRARY plan-revise PROJECT BRANCH patch.json
.venv/Scripts/python.exe -m engine.library_cli --directory LIBRARY plan-select PROJECT BRANCH selection.json --confirm-author
.venv/Scripts/python.exe -m engine.library_cli --directory LIBRARY plan-reference PROJECT BRANCH reference.json
```

save 请求：version_id、parent_id（首次为 null）、expected_plan_revision、expected_manuscript_revision、content；可选 created_by/source_run_id。select 请求：version_id、expected_plan_revision、expected_current_version、expected_manuscript_revision、request_id。revise 将 content 替换为 `replacements:[{path:["chapters",0,"narrative"],old,text}]` 和 parent_id。reference 请求：version_id、expected_plan_revision、chapter_node_id。完整版本可用 plan-version，列表可用 plan-versions。

17 项专项覆盖候选/事实隔离、选择/局部修改、依赖校验、幂等/并发、旧引用、CLI、v6 失败回滚/v7 备份恢复及离线 Skill 执行。完整回归见 [验证记录](../VERIFICATION.md)。未连接真实账户或评估生成规划的文学效果。
