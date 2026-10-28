# M2 有界上下文（IR-004a）

`ContextBuilder` 将显式场景依赖、已有记忆查询和条件规则组装为可审查的不可变上下文。只读数据库，不增加迁移；M3 的记忆就绪/失效与最终模型请求门禁尚待接入，所以包的 `generation_ready` 仍为 false，`require_dispatch` 拒绝直接派发。

## 场景查询与信息边界

构造必须绑定当前作品、分支、正文修订和记忆修订；历史回看使用已有 memory-query。作者审查查询合并显式场景实体、原查询实体和已触发规则的声明主体，调用现有带来源/时间验证的记忆查询。关联依赖仍有 4,096 项上限，检索读取结构化元数据及相关证据章，不读取全部前文正文。

条件规则包含 id、assertion_id、when_entities、when_actions，条件全部满足才触发；空条件表示始终匹配。动作标签精确比较，不猜测自然语言同义词。规则内容只能引用已存声明，作者包须在当前有效 confirmed 客观事实中找到；人物包须在当前可见认知中找到。规则配置目前由调用方提供并固定在 request 中，尚无持久化编辑页面或自动规则抽取。

人物包只使用指定角色在故事时间、叙述位置允许的认知投影；信念保留 believed 等标签。作者旁白引文、事实分类和获取事件不进入 `model_payload`，人物包也拒绝任意原文片段。来源清单保留完整出处，仅供作者查看：**发给模型时必须使用 `pack.model_payload`，不能把整个 record 当成输入**。作者自己提供的场景目标/约束属于显式输入，其语义泄密还需要人工/后续工作流检查。

已耗尽状态、否定、限制不会因旧或低频而被预算排序丢弃。查询返回的事实、声明和认知全部是必需项。必取 ID 不可见、规则来源失效、未知时间或来源冲突会阻断组装；没有记录只表示 unknown_not_false。首次导入覆盖与所有隐含依赖的完备性不由这个查询器证明。

## 预算与来源清单

输入上限 + 输出预留 + 消息/Skill 开销 + 安全余量必须不超过显式窗口。当前 `utf8_bytes_v1` 使用完整序列化 payload 的 UTF-8 字节数作为保守本地估算，明确 `token_count_quality=estimated`、`provider_tokenizer_verified=false`。它不是模型 tokenizer、真实账单或普适上界；最终提供商请求和实际能力核对留在派发层。

必需项超限返回 `required_budget_exceeded` 和预算明细，要求拆场景或调整已核验的预算，不截断任何约束。作者可选片段按请求顺序整块加入，放不下的记录 id/原因，继续尝试后续较小片段。每条可选片段仍检查正式源版本/hash/原句；不把错误来源当作可选而静默忽略。

包记录实际查询、来源清单、略过项目、未触发规则、输入估算和完整请求 hash。构造前后修订不一致则拒绝；重用时 `recheck(pack)` 重新核对内容和来源，不信任陈旧缓存。包没有自动启用模型或接受正文的权限。

## 调用入口

```powershell
.venv/Scripts/python.exe -m engine.library_cli --directory .cache/example-library context-build PROJECT_ID BRANCH_ID context-request.json
```

context-request.json 必需字段：

- query：既有 MemoryQuery（含修订、故事时间、叙述位置、人物/作者策略）。
- scene：goal、entity_ids、actions；author_constraints 为显式作者约束数组。
- required_record_ids、rules、optional_excerpts：可为空数组；片段为 `{id,evidence}`。
- budget：window_tokens、input_tokens、output_tokens、overhead_tokens、safety_tokens。

成功返回组装记录；阻断返回 error/reason/details，退出码 1。建议保存来源清单以供审查，不等于已经完成模型生成。

19 项专项覆盖人物/未来隔离、条件召回、耗尽状态、预算阻断/整块取舍、旧版/并发变化、跨作品、来源回读、幂等构造和 CLI。完整验证见 [验证记录](../VERIFICATION.md)。未进行真实百万字召回、模型 token/成本或文学一致性验收。
