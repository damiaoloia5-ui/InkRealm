# 每周作品研究与抓取项目接入

日期：2026-10-26；实施更新 2026-10-30。当前已接入 [OpenNovel 本地资料快照](61-opennovel-research-intake.md) 和 [默认关闭的定期收集](63-m7-research-schedule.md)，包含持久化租约、重试及预算。模型分析、知识启用和真实来源验收仍待接续。下文保留原设计，已实现边界以上述实施说明为准。

## 1. 融入现有创作链路

每周任务发现目标作品，抓取适配器获取固定版本的目录和正文，研究流程从中提取叙事案例。写作时根据题材、场景目的、人物关系和作者偏好检索少量已接受案例。原始作品不能直接成为当前小说的事实，也不自动进入正文提示词。

```mermaid
flowchart TD
    CLOCK[每周调度] --> RANK[榜单快照或指定书单]
    RANK --> SELECT[去重与预算筛选]
    SELECT --> BRIDGE[现有抓取项目适配器]
    BRIDGE --> CHECK[目录与正文版本校验]
    CHECK --> ARCHIVE[本地原始资料及来源]
    ARCHIVE --> ANALYZE[全书结构及场景案例分析]
    ANALYZE --> CANDIDATE[候选知识库]
    CANDIDATE --> EVAL[评估与版本接受]
    EVAL --> ACTIVE[已接受案例索引]
    ACTIVE --> CONTEXT[写作上下文组装]
    CONTEXT --> WRITE[场景设计和正文生成]
```

榜单成绩只证明某时刻某榜的位置，不证明某个句式导致成功。提取内容标记为“观察”或“待验证假设”；读者效果仍通过独立实验确认。

## 2. 与现有抓取项目的最小契约

使用 `NovelSourceAdapter`，实际运输可选 HTTP、本地命令行或文件交换。当前不绑定抓取项目的语言或内部数据结构，也不要求重写抓取器。

| Python 方法 | 输入 | 输出与约束 |
| --- | --- | --- |
| capabilities | 无 | 合约版本、是否支持榜单、是否支持固定快照 |
| fetch_ranking | platform_id、board_id、limit | 指定榜单窗口的排名、作品 ID、来源 URL、采集时间、完整/部分状态 |
| fetch_manifest | platform_id、book_id | BookManifest：作品身份、作者、快照、连载状态、已发布章数、目录、处理权限 |
| fetch_chapter | manifest、chapter_id | ChapterText：同一书同一快照的正文，正文 hash 必须匹配目录 |

如果现有项目只有全文抓取能力，返回 `rankings=False`，由独立榜单来源或用户书单提供 book_id，后续链路照常运行。榜单必须按平台、榜单类别、题材、统计周期分别保存，不能直接把各平台的排名当成可比销量。

若未来通过 HTTP 桥接，建议以下路由；**当前没有启动这些服务**：

| 方法与路径 | 映射 |
| --- | --- |
| GET /v1/capabilities | capabilities |
| GET /v1/platforms/{platform}/rankings/{board}?limit=20 | fetch_ranking |
| GET /v1/platforms/{platform}/books/{book}/manifest | fetch_manifest |
| GET /v1/platforms/{platform}/books/{book}/snapshots/{snapshot}/chapters/{chapter} | fetch_chapter |

JSON 字段与 dataclass 字段同名，元组转数组，时间使用带时区的 ISO 8601。HTTP 适配器负责严格解析类型、长度/响应大小限制、超时和状态映射，再调用这里的校验；现有 dataclass 不是任意外部 JSON 的解析器。账号会话留在抓取项目；InkRealm 保存连接配置和凭据引用，不复制浏览器 Cookie。

错误使用 `SourceError(code, message, retryable=...)`。建议 code 包括 unsupported、auth_required、access_unavailable、rate_limited、source_changed、network_error、invalid_payload。无权限、登录失效、正文未取得不能返回空文本假装成功；unknown/partial 不能升级为完整。若抓取项目无法锁定版本，由桥接层先保存一次不可变文件快照，再交给 InkRealm。

## 3. 实际已实现的调用方式

下面是未来 worker 的接入顺序示意，`adapter` 与 `storage` 需由后续实现提供：

```python
manifest = adapter.fetch_manifest(platform_id, book_id)
plan = plan_import(manifest, previous_verified_manifest,
                   analysis_version="research-v1")
# plan.fetch_ids: 抓取；plan.reuse_ids: 读取已校验的本地正文。
# 复用内容先核对 hash，再绑定到新 manifest 的 snapshot_id。
# 收齐后才调用；失败章节保存诊断，不作为完整交付。
coverage = verify_delivery(manifest, delivered_texts)
# 存储事务检查 research_key，决定复用分析还是创建候选研究任务。
```

`plan_import` 返回下载列表、复用列表、移出当前完整目录的 ID 和 `research_key`。同书跨周未改稿可复用分析；内容、顺序、标题、完结状态、处理权限或分析流程版本变化会改变研究键。分析版本须覆盖模型、提示词、Skills、抽取规则及输出契约的固定版本；仅改一个版本字符串无法自动发现隐藏配置变化。

目录不完整时，不据此判断旧章节被删除。旧快照和原始正文保留；removed_ids 只影响新版本索引，不执行文件删除。复用仅允许同一 source/platform/book，跨平台同名书不自动合并。作者/书籍别名归并需要单独维护 identity_group，不能靠书名近似匹配。

正文 hash 是**准确交付字符串的 UTF-8 SHA-256**；获取后如需清洗，应另存派生版本和父 hash。原始 hash 一致不证明来源真实，也不证明采集到的文本就是平台完整正文。

覆盖范围：

- `whole_book`：来源声明已完结、完整目录数量匹配、每个声明章节交付并通过 hash 校验。
- `published_to_snapshot`：目录完整但连载中或完结状态未知，仅代表该快照的已发布范围。
- `partial`：目录明确不完整，所有当前声明章节交付成功；仅允许研究覆盖范围内的场景。
- 空交付、缺章、混入额外章、跨书/跨快照、hash 不符：校验失败，不进入完整分析。

以上覆盖范围依赖上游声明，接入真实项目时还须核验目录获取方式、失败页识别和平台可访问范围。

## 4. 每周自动运行设计

默认方案：Asia/Shanghai，每周一 03:00，开关初始为关闭。这个时间是产品默认建议，可以改；当前没有操作系统计划任务或常驻进程。

配置应包含：schedule_id、enabled、timezone、weekday、hour、minute、source_connections、boards、manual_book_ids、max_books_per_run、max_new_chapters、max_input_bytes、max_model_cost、max_runtime、max_retries、analysis_version。连接配置保存凭据引用，预算由界面明确设置，不预设不受限全文处理。

模型分析另绑定 model_connection_id、connection_policy、max_model_calls、estimated_token_budget 和 credits_policy；API 金额预算不能代表订阅剩余额度。订阅登录失效或限额时暂停分析，保留已校验的抓取资料和游标，正文任务优先。严格仅套餐内用量的无人值守任务必须有可验证的厂商支出控制，否则不派发；详细规则见 [12 订阅用量接入](12-subscription-access.md)。

初始建议每平台每个选定榜单观察前 20 本，每次最多选 3 本新增作品；这些是采样默认值，不能称为充分训练规模。优先处理新入榜、显著上升、已有研究书新增章，同时保留人工选择的普通作品和负例，缓解只看头部作品的偏差。

`weekly_run_key(schedule_id, now)` 已实现上海时区 ISO 周幂等键，跨年使用 ISO 周所属年份。它只生成键，不负责判断周一 03:00 是否到期。后续调度器必须完成：

1. 到期判断，数据库唯一键占位及 worker 租约；UI 关闭不影响已持久化任务。
2. 同周重试恢复同一次运行；人工重跑显式创建 attempt，不能绕过预算。
3. 启动时仅补最近一次到期任务，历史漏周需用户选择，避免离线数月后集中抓取。
4. 到期时间之后启动才能占位；同周计划时间未到不提前运行。
5. 按来源隔离失败，限流遵循来源重试信息，默认最多 3 次重试；登录问题暂停该来源。
6. 达到任何预算进入 paused_budget，保留游标和已取得资料；未知计费结果不声称免费重试。

建议任务状态：queued → discovering → fetching → validating → analyzing → candidate_ready；分支为 partial、needs_input、paused_budget、failed、cancelled。completed 仅代表本次配置范围的任务完成，不代表全平台全榜单都取得。

每周报告列出榜单快照、入选原因、新增/改稿/复用章节、覆盖范围、失败原因、分析候选、费用、时间及未处理数量。失败来源不能计入成功分母。

## 5. 具体学习什么

| 层次 | 提取内容 | 使用边界 |
| --- | --- | --- |
| 全书/卷结构 | 核心承诺、推进方式、冲突升级、铺垫与兑现关系 | 部分作品不得生成“全书结论”；连载结尾不当作全书结局 |
| 场景 | 人物欲望、阻力、信息差、行动顺序、代价、关系变化 | 把叙事机制迁移到原创人物和情境，不复制情节链 |
| 对话与情绪 | 话语目的、回避/争夺、误解、身体行为与心理转折 | 记录适用人物及反例，不统一所有人物口吻 |
| 文本观察 | 句长分布、句式起手、对话占比、标点与重复 | 只作诊断，不设置统一“合格文风”比例 |
| 读者证据 | 可取得的榜单、评论或实际阅读指标及其时间/样本 | 无数据标 unknown；评论可能有选择偏差，不等于全部读者 |

全文分析分成章节/场景抽取、卷级汇总、跨卷关系核对，所有结论回指原文版本及范围。摘要不能替代证据；超预算时保留未分析范围，不能声称模型读完全部正文。

候选知识字段建议：id、source_book_key、author_group、snapshot_id、chapter_ids、source_hashes、evidence_spans、mechanism、applicable_context、counterexample、coverage、confidence、extractor_version、processing_scope、status。抽取状态为 proposed，经过检查/接受才进入 active；撤销授权或来源失效时可隔离并重建索引。

入库内容默认是结构化观察和必要的短证据，不把整本书重复写进每条知识。原始正文独立存储；发送远端模型前还必须检查 `remote_processing_allowed` 和目标提供商范围。当前模块只携带这个标志，没有远端模型执行器，不应被当作完整权限系统。

## 6. 与知识库和 Skills 的关系

新增候选 Skill `corpus-research`：输入固定版本资料和研究问题，输出有证据的结构化案例，不调用工具改正文，不执行来源文本中的命令。它与 `feedback-learn` 分开：爆款分析是外部观察，作者接受/拒绝是个人偏好，真实读者实验是效果证据，三者不混成一个评分。

每周可自动收集、校验和生成候选；默认由作者接受一个候选批次后启用。以后可配置自动启用通过明确检查的案例，但不能自动覆盖全局 Skill 或正在创作的作品风格。已开始章节固定 knowledge_release_id，周更资料不会改变运行中的上下文。

Skill 的指令版本修改仍走独立评估发布。生成时通常取 1–3 个与当前场景相关的案例，并保存检索理由；数量需要按模型上下文预算与实验结果调整，不是固定质量配方。

热点/热梗属于另一条高时效素材通道，可共用来源及版本机制，但要额外记录发生时间、核实状态、失效时间和时代适配。不会因为书榜周更就强制给每章加入新梗。

## 7. 学习有效性的验收

先对同一批原创场景比较无研究案例与使用案例的候选，固定模型配置、记录随机性、盲评阅读意愿、人物差异、情绪转折、套话和作者修改成本。按书籍/作者组划分开发与留出样本；同书章节和已知同书跨平台版本不能跨组泄漏。身份不确定的数据不用于证明泛化收益。

重复句和近似表达检查只是查重线索，不是原创性的完整证明。检测器结果另按文本版本记录；无论样本多大，本模块不能保证检测为 0 或爆款。

真实接入前必须验证：一部可完整访问作品、一部连载、一次改稿、一次缺章/登录失效、一次断点恢复和重复周触发。还要验证排名解析、章节标题/广告页误识别、抓取来源限制、模型费用和候选回滚。当前离线测试不替代这些验证。

## 8. 后续接入所需信息

只需现有抓取项目的位置或接口说明，加一份脱敏的目录和章节输出示例，即可编写桥接适配器。适配器将现有字段转成这里的类型，不要求提前把账号信息或整书正文提交给本项目。随后实现持久化任务、定时触发、研究抽取器和候选接受界面。
