# M1：手工故事记忆与历史查询

2026-10-28，IR-003a。本地 MemoryStore/CLI 实现最小记忆账本，承接 [长篇记忆设计](11-longform-memory.md) 和 [作者接受事务](19-m1-author-acceptance.md)。不含模型抽取、正文上下文装包、自动审稿或桌面入口。

## 存储与写入

schema v6 新增 memory_batches、memory_records、memory_links、memory_heads。五类逻辑记录通过 kind 区分并由 [类型契约](../engine/memory_contract.py) 校验；引用边另存，绑定作品、分支和目标记录。实体不靠名字合并，记录 ID 为 32 位小写十六进制。

| kind | 内容与额外字段 |
| --- | --- |
| entity | entity_type=character/object/place/organization/event/other、name；作者手工建立稳定身份，不自动断言此人已在某时出现 |
| alias | entity_id、name、speaker_id（可空），另带时间/来源；重名与同一称呼可返回多个候选 |
| assertion | subject_id、predicate、value、object_id（可空）、qualifiers、polarity、claim_mode、review_status |
| event | description、affected_entities、preconditions、additions、closures、after_events，后五项均为引用 ID 列表 |
| knowledge | character_id、assertion_id、mode、acquired_event、transmission_source（可空） |

每次 apply_delta 须携带 request_id、当前 base_revision、expected_memory_revision 和 records，并通过独立 author_confirmed/CLI --confirm-author 确认。整批最多 256 项，引用列表最多 64 项。确认是受信任本地调用意图，不是身份认证；未来模型/HTTP 入口不得自行伪造此参数。

全部对象与引用先校验，再在同一事务写入批次、记录、边和记忆修订号。一项错误或提交故障回滚整批。正文和记忆修订独立；写记忆不接受正文，也不推进小说正式修订。相同请求 ID 和相同内容返回原历史回执，不能用旧回执证明当前状态；更换内容或使用旧基准拒绝。

批次、记录和引用边不可原地修改/删除。结束事实或认知通过新事件 closures 表达；实体重命名、别名纠错和记录提议转正尚无专门编辑 UI/API，不应直接改数据库。当前只接受项目已有 branch_id，其他分支拒绝；分支创建、复制与切换尚未开放。

## 来源与事实分类

除手工实体身份外，每条记录都必须有 evidence：chapter_id、version_id、text_hash、start/end、exact_quote。坐标为 UTF-8 章节解码后的 Unicode 码点半开区间，保留 BOM 和 CR/LF，不套用独立文章的规范化坐标。检查作品/章节/版本、文件 hash、原句和跨度；narrative.chapter 必须等于该章节位置，scene 是作者指定的场景序号，当前没有场景目录可自动复核。

confirmed 声明、别名、事件和认知的来源必须是 base_revision 时实际生效的正式章节版本；proposed 声明可引用候选正文。独立文章和外部案例不能直接作为本书记忆来源。author_setting 首版也要求已接受章节证据；独立设定文档来源适配尚未实现。

claim_mode 区分 objective、author_setting、reported、belief、inference、plan。仅 confirmed 的 objective/author_setting 进入作者查询的 facts；其余进入带分类的 claims。inference/plan 强制 proposed，作者批次确认也不会自动把它们升格。即使某条人物信念已确认被正确记录，也仍是信念。

程序核验“引文确实存在”，不能证明“引文的抽取解释正确”。将“他声称城门已封”人工误标为 objective，仍需人工/后续语义复核发现，不能声称此存储层自动理解了说谎。相同主语/谓词的矛盾记录并存，不按最后写入覆盖；当前不会自动判断多值属性与真正冲突。

## 三个时间轴

- story：axis、start、end、label。start/end 使用作者明确指定的相对顺序整数；有效区间为 `[start,end)`，end=null 表示未指定结束。axis/start 同时为 null 时保持未知，不推造日期；不同轴不可直接比较。
- narrative：chapter、scene。它表示读者在哪里看到记录，不代替故事发生时间。
- 版本：批次绑定正文 base_revision 和独立 memory_revision，保留提交时间；查询两者都必须指定，旧快照按当时正式指针复核来源。

事件 after_events 只引用之前记忆修订中的事件，保存部分先后关系，拒绝明显倒序或本批循环；不会将部分有序关系推算为精确日期。preconditions/additions 是可追踪关系，尚不自动推理前提已满足，也不把所引用 proposed 声明转正。声明生效依其自身 story 区间；additions 不代替该区间。

closures 只能结束既有 assertion/knowledge。事件发生后，查询把目标视为结束，但原记录保留，查询过去仍可得到旧状态。结束时间未知、不可比或结束事件来源失效时，相关目标进入 unresolved；不会猜测其仍有效。明确在未来发生的结束事件不影响此前状态。关闭客观事实不会让所有人物同步知道，人物认知需独立结束或新增。

## 查询与人物认知

查询包含 memory_revision、base_revision、story_axis、story_at、narrative、policy、character_id 和 entity_ids。它是本地检查接口，始终返回 generation_ready=false；不能将检查结果直接当成已通过上下文预算/失效门禁的模型输入。

author_audit 要求非空 entity_ids（最多 64 个）和 character_id=null，只返回这些实体作为主语的事实/声明，以及这些角色的认知。它允许查看故事早期已成立但后文才揭示的作者真相，因此不以当前叙述位置过滤事实；该输出不能交给正文写作者。

character 要求指定角色、entity_ids=[]。仅返回该人物在指定故事时点与叙述位置已获取的认知；facts/claims 为空，不附带作者层引文、事件原文或真假分类。mode 保留 known/believed/suspected/heard，供后续写作器区分“事实”与“人物认定”。人物认知不是自动同步的世界真相；mode 描述当时登记的认知方式，不承诺它永远正确。

known 只允许引用 confirmed 的 objective/author_setting；获取事件不得晚于认知记录，已知时间不能早于事实成立时间或擅自比较未知时间。对未来情况的预测只能登记为 believed/suspected 等。transmission_source 只表示记录的信息来源，不自动把同场人物都标为知情。未知时间和缺失/旧来源进入 unresolved；无结果表示不知道，不表示从未发生。

别名查询为作者检查用途：限定实体候选集合、故事时点、叙述位置，必要时指定 speaker_id；同名不合并，未提供必要说话人时不选定实体。返回 resolved/ambiguous/unknown，仅代表给定候选范围。没有角色身份知识授权前，别名检查结果不能作为人物可知信息。

查询先选择相关记录、依赖及结束事件，再校验它们的正文证据；一次查询中相同正文 hash 只读一次，未相关正文不读。关联超过 4,096 项时拒绝并要求缩小范围，不静默截断。首版仍扫描所选历史修订内的结构化记录元数据，尚无生产规模延迟基准；M2 的索引查询、分层检索和 token 预算不因此算完成。

## 最小 CLI 示例

先从 projects 获取作品和 branch_id，使用真实 ID 替换占位符。delta.json/ query.json 为 UTF-8 JSON；以下为字段示例，不是现成用户资料。

```json
{"schema_version":"0.1.0","request_id":"<请求ID>","base_revision":1,"expected_memory_revision":0,"records":[{"id":"<角色ID>","kind":"entity","entity_type":"character","name":"甲"}]}
```

新增声明时，在 records 中填写以下对象。所有 story/narrative/evidence 字段也适用于 alias/event/knowledge；实际原句跨度必须与固定章节版本一致。

```json
{"id":"<声明ID>","kind":"assertion","subject_id":"<角色ID>","predicate":"父亲生死","value":"父亲已死","object_id":null,"qualifiers":[],"polarity":"positive","claim_mode":"belief","review_status":"confirmed","story":{"axis":"main","start":1,"end":null,"label":"开篇时点"},"narrative":{"chapter":1,"scene":1},"evidence":{"chapter_id":"<章节ID>","version_id":"<版本ID>","text_hash":"<正文hash>","start":0,"end":8,"exact_quote":"他以为父亲死了。"}}
```

```json
{"memory_revision":2,"base_revision":1,"story_axis":"main","story_at":1,"narrative":{"chapter":1,"scene":1},"policy":"author_audit","character_id":null,"entity_ids":["<角色ID>"]}
```

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library memory-state <project> <branch>
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library memory-apply <project> <branch> delta.json --confirm-author
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library memory-query <project> <branch> query.json
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library memory-record <project> <branch> <record_id>
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library memory-alias <project> <branch> query.json --name "师父" --speaker <角色ID>
```

memory-record 是作者原始记录检查入口，不做人物视角过滤；JSON 中不能暗藏 author_confirmed，只有独立 CLI 参数可确认写入。查询不写数据，不产生模型调用。

## 来源改动、备份与下一步

正文接受/撤回后，查询按指定正文修订重新检查相关来源及显式依赖；旧来源不当前时排除并提示未知。历史查询仍可指定旧正文/记忆修订。这是读取时的局部保护，不是 M3 IR-008c 的全分支 dirty/epoch、重建队列、覆盖水位或派发/接受双门禁；不宣称已具备 retcon 全链路。

新库为 schema v6，v1–v5 需完整快照后显式 migrate；旧 DDL 不变，升级失败回滚。备份支持 schema v1–v6，新增记忆记录/批次数量；正文来源已由版本库引用集合覆盖，无额外明文目录。未迁移用户真实资料，未执行硬件断电实验。

[专项测试](../tests/test_story_memory.py) 为合成场景；完整结果见 [验证记录](../VERIFICATION.md)。尚未执行百万字实稿、文学效果或模型禁泄漏实验。按工作分解，下一项为 IR-022b：设计 tokens、资产协议、SceneHost 与焦点/动效/减效基础。
