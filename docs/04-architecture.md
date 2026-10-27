# 技术架构与数据契约

除 [研究接入骨架](../integrations/novel_source.py) 外，应用组件均为待实现设计。首版采用单进程任务编排或独立单 worker、本地数据库和文件存储；功能角色不要求多个自治 Agent。框架候选见 [01](01-research.md) S21–S23。

## 1. 候选技术栈与取舍

| 层 | 初始选择 | 原因与后续边界 |
| --- | --- | --- |
| 交付与界面 | Windows 桌面优先；Tauri 2 候选外壳 + TypeScript/React/Vite | M0 先验证打包/输入法/生命周期；同一界面保留开发浏览器模式，Electron 为原型失败后的备选 |
| 视觉表现 | Three.js / React Three Fiber 候选 + DOM/SVG | SceneHost 管理场景与资源，正文保持 DOM；M0 验证输入/性能/降级，见 [15](15-visual-motion-spec.md) |
| 服务 | Python + FastAPI | 适合文本处理、模型调用、检索和评估；版本在实现时锁定 |
| 编排 | 显式状态机，必要时采用 LangGraph 检查点 | 业务状态独立于框架，避免框架消息记录成为正式稿件 |
| 模型 | 自有 ProviderAdapter + ConnectionManager；订阅 OAuth 优先，API Key 可选 | 认证、扣费来源和模型能力独立；不假定通用 API 参数在订阅路线可用 |
| 数据 | SQLite WAL，外加不可变正文/报告文件 | 单作者起步；并发扩展后再评估 PostgreSQL |
| 检索 | 中文关键词/别名与元数据过滤先行，向量作为可选增量 | 先测召回，不引入必须运行的图数据库 |
| 更新流 | SSE + 可查询运行状态 | 断开界面不等于任务消失 |
| 凭据 | 系统凭据存储或开发环境变量引用 | 数据库、正文、日志不保存明文密钥 |

本地服务默认绑定回环地址，配置允许来源、认证会话和写操作校验。对外开放和多人部署属于新阶段，不以默认监听所有网卡实现。

桌面外壳管理本地引擎，不重复实现小说业务。动态端口、单实例写入、托盘/退出、数据目录和 D01–D08 验收见 [13 产品形态复核](13-desktop-delivery-review.md)；桌面技术尚未实测，不能把设计图当安装包。

总体范围与阶段以 [完整计划书](../PROJECT_PLAN.md) 为准。表现层只订阅真实业务状态；转场完成不代表任务完成，动画取消不重复发送写操作。编辑、存储与任务恢复不依赖 3D 成功加载。

## 2. 组件边界

```mermaid
flowchart TD
    UI[创作工作台] --> API[项目与任务 API]
    API --> WF[任务状态机]
    WF --> CTX[上下文组装]
    CTX --> CANON[事实与人物视角]
    CTX --> INDEX[资料检索]
    CTX --> SKILL[Skill 注册表]
    WF --> MODEL[模型适配器]
    WF --> REVIEW[事实与文风审稿]
    WF --> DETECT[外部检测适配器]
    WF --> VERSION[版本及接受事务]
    VERSION --> DB[(SQLite)]
    VERSION --> BLOBS[不可变正文与报告]
    WF --> EVENTS[事件与成本记录]
    RESEARCH[每周作品研究] --> CORPUS[候选案例与知识版本]
    CORPUS --> INDEX
    CRAWLER[独立抓取适配器] --> RESEARCH
```

职责角色：策划、场景设计、正文、事实审稿、叙述审稿、档案提取、素材研究。调度器决定步骤和预算，正文模型不能任意修改事实库。独立审稿可在固定草稿上并行，写入同一章节则串行。

应用 Skill 资产从 [skills/catalog.json](../skills/catalog.json) 起步，IR-005 实现加载/能力限制和版本锁定；当前四份指令尚未接入模型。来源审查与朱雀证据口径见 [09](09-skill-research.md)，实际实施依赖见 [10](10-development-plan.md)。

## 3. 核心数据

创作域的跨表实体包含 project_id；作品间不得因向量相似而串资料。外部研究域使用 source/platform/book/snapshot 标识，并通过显式知识版本授权供项目检索，不能混入 CanonFact。下面是逻辑模型，不是已执行 migration。

仓库中的 JSON Schema 是任务/检测的首版最小契约。来源真实性、文件 hash 是否与真实正文相符、人物外键、权限和时间过滤需由应用层另行验证。Schema 通过只说明数据结构满足约束，不能认证真实检测结果。分段检测的自动整体达标暂不支持，须保存分段计划和独立记录后再设计聚合契约。

| 对象 | 关键字段 |
| --- | --- |
| Project | id, title, language, genre, reader_profile_id, branch_id, active_revision |
| ReaderProfile | segment, experience_promise, pacing_preferences, source_ids, assumptions, version |
| DocumentVersion | id, parent_id, document_id, chapter_id(nullable), branch_id, content_hash, blob_path, status, created_by |
| DraftSession | draft_id, document_id, branch_id, base_accepted_revision, writer_session_id, edit_seq, ack_seq, content_hash, persisted_at；缓冲/持久化/接受分离 |
| TextDocument | id, project_id, document_kind, title, original_blob_ref, active_revision；独立文章无需章节号 |
| RefinementJob | source_revision/hash, scope, mode, goals, protected_spans, connection_id, budget, status |
| Scene | id, narrative_order, story_time_interval, pov_entity_id, plan_version, accepted_version |
| CanonFact | subject, predicate, value, evidence_version, evidence_span, story_valid_from/to, status |
| CharacterKnowledge | character_id, fact_id, mode(known/believed/suspected), acquired_event, source |
| ReaderPromise | setup_span, expected_payoff, scope, target_window, status, payoff_span |
| Entity | id, type, names/aliases, descriptions, protected_fields |
| PreferenceEvent | document_version, before/after spans/hash, action, actor, reason；事实事件不自动成为有效偏好 |
| StylePreference | event_refs, rule_text, scope/selectors, example_refs, status, confirmed_by, revision, conflicts_with |
| PreferenceRelease | id, active_preference_versions, scope, created_at；ContextManifest 固定取用快照 |
| SkillVersion | id, version, manifest_hash, instructions_hash, compatibility, examples_refs, activation_state, engineering_status, evaluation_profile/status；后四类字段待 IR-005c 迁移 |
| ContextManifest | run_id, entries_with_versions, include/exclude_reasons, budgets, hash |
| Run | id, idempotency_key, base_revision, status, stage, budget, cancellation, provider_metadata |
| ReviewIssue | document_hash, span, exact_quote, category, severity, evidence_refs, suggestion |
| DetectionRecord | text_hash, submission_hash, provider, model_version, timestamps, scope, raw_report |
| SourceRecord | URL, publisher, dates, access_scope, rights_basis, content_hash, status |
| FeedbackEvent | reader_cohort, document_version, action, position, reason, exposure_context |
| ResearchRun | schedule_id, weekly_key, attempt, lease, stage, budgets, source_failures |
| CorpusSnapshot | source_id, platform_id, book_id, snapshot_id, chapter_hashes, coverage, processing_scope |
| ResearchCase | source_snapshot, evidence_spans, mechanism, applicability, counterexample, status |
| KnowledgeRelease | accepted_case_versions, evaluator_version, accepted_at, revoked_at |
| EventDelta | event_id, scene_id, preconditions, additions, closures, affected_entities, evidence_spans |
| StateProjection | revision, story_checkpoint, entity_state, source_event_ids, extraction_watermark |
| RelationEpisode | participants, witnessed_action, perceived_meaning, unresolved_part, evidence_span |
| MemoryDependency | dependent_id, source_version_id, source_assertion_id, dependency_kind |
| MemoryRebuild | project_id, branch_id, target_revision, memory_epoch, dirty_from, checkpoint, status, unresolved_conflicts；正文接受事务同时登记待办 |

百万字记忆采用事件账本与可重建状态视图；关系、原文定位和有限关联查询先在本地关系库实现，不要求额外图数据库。写前检索和写后新增事实反查分别执行，详见 [11](11-longform-memory.md)。状态查询必须携带作品/分支/修订、故事时间、叙述位置及可见策略；作者秘密与正文上下文分离。

已有文章精修复用版本、Run、问题与接受事务；DocumentVersion 在实现时增加 document_id，独立文章 chapter_id 可为空，不伪造小说场景。块级覆盖、补丁依赖组、原意复核和一般文章/小说分流见 [14](14-existing-text-refinement.md)。当前没有数据库迁移可执行。

引用位置采用 Unicode code point 的半开区间 [start,end)，存储区间单位；前端 JavaScript UTF-16 必须转换。同时保存 exact_quote 和文本 hash。换行标准化不得偷偷改变已绑定报告的文本。

## 4. 任务状态机

`queued → preparing → generating → reviewing → awaiting_acceptance → accepted`

任一运行阶段可进入 `failed / cancelled / paused_budget / needs_input / stale`。检测是绑定版本的子任务，状态为 `not_run / queued / running / completed / failed / unsupported / stale`，不能与创作接受状态混同。

已有文章精修使用任务类型对应的阶段顺序，诊断和复核均属 reviewing 但 stage 不同；仅诊断或无修改必要的任务可 completed，正文版本不改变。不能要求无修改任务伪造候选并接受，详见 [14](14-existing-text-refinement.md)。

关键规则：

- 只有完整生成结果可进入审稿。网络中断的半稿标记 incomplete。
- 同一基准修订仅允许一个接受事务成功；版本变化返回冲突，不覆写。
- 重试使用幂等键，结果保存与任务阶段推进可恢复。远端可能已经计费但响应丢失时记为 outcome_unknown，不声称不会重复计费。
- 取消是协作式；阻止后续节点与正式接受，保留部分草稿和已发生费用。
- 默认最多两轮修订，达到调用数、成本或耗时预算即暂停，不无限循环追分。
- 修改旧章后相关运行基准过期，等待重新取资料。

M3 / IR-008c 已承担最低失效策略：接受旧章/设定变更时原子标 dirty 并递增 epoch；早期保守暂停同分支全部正式记忆依赖任务。ready 水位必须经覆盖/冲突检查并条件更新，旧重建不能清除新 dirty。手写/草稿保存独立可用。M6 只优化依赖精度，详见 [RC 契约](16-plan-review-closure.md#retcon)。

Skill 派发校验 activation_state：candidate/disabled 拒绝，experimental 需固定 hash 的范围授权，default 需适用评估记录。工程检查与效果状态分离，M3 可以执行实验而不伪造效果通过，见 [SK 契约](16-plan-review-closure.md#skills)。

## 5. 正式接受与文件一致性

正文以内容 hash 命名的不可变文件保存，SQLite 保存版本引用、差异和事实。先写临时文件，校验 hash 后原子重命名，再数据库事务插入版本和状态变更。崩溃产生的未引用文件列入恢复检查，不自动删除用户原件。

接受必须带 base_revision、candidate_hash、审查结果和 expected_current_version。事务内核对并更新正式指针。用户手工编辑形成新候选版本，异步模型结果留在旧基准分支。

IR-001e 在同一引擎中实现独立草稿保存：按 draft/session/seq/hash 幂等提交，返回实际已持久化的 ACK；前端不能因旧序号确认就显示新缓冲已保存。750 ms 防抖、连续编辑 3 秒派发与 2 秒确认是待测健康环境目标；IME 组合态不作为已提交文本。离线/记忆 dirty 不妨碍保存，切章/退出失败保留缓冲。协议、存储耐久验证与 DR01–DR06 见 [草稿契约](16-plan-review-closure.md#drafts)。

撤销创建一个恢复修订，明确恢复正文和哪些派生状态。若之后有手动编辑，先显示差异冲突，不能用“撤销模型”顺便丢掉作者新写的段落。

版本记录之外增加整库恢复点：数据库一致快照 + 快照引用的不可变文件 + hash 清单；排除凭据，暂停备份期间的文件清理。恢复到新目录验证后切换；升级前备份与 schema 兼容检查纳入 M1。具体备份/恢复流程见 [13](13-desktop-delivery-review.md)。

## 6. 模型适配契约

ProviderAdapter：list_models(), capabilities(), generate(), stream(), estimate_tokens(), normalize_usage(), classify_error()。能力包含 tools、json_schema、context_limit、output_limit、temperature_support、seed_support 和 token_count_quality，按接入路线/账户/模型分别确认。供应商模型版本未返回时记录 unknown，不自造版本号。

ConnectionManager 管理 OAuth/API Key 连接、续期和注销；UsagePolicy 管理派发预算。role → model_profile → connection_id，Run 固定连接版本、认证方式及 billing_route。订阅限额暂停，不自动切换按量 API；严格不动 credits 的保证需可验证的厂商控制，不能凭本地开关承诺。官方依据、接入限制、字段及 S01–S10 验收见 [12 订阅用量接入](12-subscription-access.md)。

任务配置 role → model_profile，并固定 prompt/Skill/上下文版本。规划可以使用结构化输出能力较强的模型，正文通过中文盲评选择，审稿可配置不同模型。模型参数没有跨厂商通用最优值。

错误类别：认证、限流、服务不可用、上下文溢出、输出截断、结构格式错误、策略限制。退避和重试有上限；不把策略限制当网络错误反复转发。切换模型记录原因，重生完整场景或等待用户选择，不能混接残稿。

缓存键包含作品版本、上下文 hash、Skill版本、模型/参数与任务。缓存主要用于抽取、摘要、检索；创作候选重复请求必须区分“取上次结果”与“生成新候选”。

## 7. 拟定 API

| 方法与路径 | 功能与约束 |
| --- | --- |
| POST /projects | 创建作品，不调用外部模型 |
| POST /projects/{id}/imports/preview | 返回编码/章节切分预览，原文件保留 |
| POST /projects/{id}/documents | 导入独立文章并保留原件/转换记录 |
| PUT /documents/{id}/drafts/{draft_id} | 按 writer_session_id、序号、基准、hash 保存草稿并返回持久化 ACK；旧基准保留候选并标冲突，不自动接受 |
| GET /documents/{id}/drafts/{draft_id} | 查询最后已确认序号/hash/内容与恢复基准；重连不凭 UI 缓存猜保存成功 |
| POST /projects/{id}/preference-events | 保存有版本出处和 actor 的接受/拒绝/手改事件，不自动激活规则 |
| POST /projects/{id}/preferences/{id}/confirm | 作者确认规则/作用域和 expected_revision，产生新的偏好快照 |
| POST /projects/{id}/preferences/{id}/revoke | 按版本撤回，失效相关缓存/待运行引用，保留历史正文 |
| POST /documents/{id}/refinement-runs | 指定体裁、范围、档位、保护项和预算创建精修任务 |
| GET /runs/{id}/refinement | 返回精修候选、差异、依赖组和处理覆盖 |
| POST /documents/{id}/accept-refinement | 带基准版本和候选 hash 接受选中修改组，复核组合后接缝 |
| POST /projects/{id}/runs | 指定 task、base_revision、Skill、模型配置及预算 |
| GET /runs/{id}/events | SSE；事件 ID 支持断线续读 |
| POST /runs/{id}/cancel | 设置取消请求并返回当前状态 |
| GET /runs/{id}/context | 查看发送资料和来源；凭据不返回 |
| POST /chapters/{id}/revisions | 保存手工或模型候选，不自动接受 |
| POST /chapters/{id}/accept | 乐观锁和事务接受，返回新 revision |
| POST /versions/{id}/reviews | 固定版本审稿，结果带引文锚点 |
| POST /versions/{id}/detections | 校验目的地授权和预算，返回检测任务 |
| POST /detections/import | 导入原始报告，核对文本版本；不匹配标 unlinked |
| POST /projects/{id}/exports | 导出指定接受版本和可选证据，不自动发布 |

错误响应统一为 code、message、retryable、run_id；不能把失败包装成空成功。接口未实现，不向用户暗示已可调用。

IR-023a/b 定义偏好事件、规则提议/编辑、列表与快照查询的完整请求 Schema，以上仅列关键边界；用户接受一次补丁不是自动确认风格。现有小说库与研究库仍隔离，偏好不会写 CanonFact。跨作品复用、冲突及撤回规则见 [PF 契约](16-plan-review-closure.md#preferences)。

## 8. 检测与外部搜索

检测适配器先实现报告导入，后接官方接口。[腾讯文档](https://intl.cloud.tencent.com/zh/document/product/1145/82374) 是候选，不在设计中固定未经实测的响应结构。保存原始结果和适配器版本后再映射，网页/API不预设同分。

外传授权按服务、作品、范围和操作保存；已授权范围内不重复确认。新增提供商或超范围文本需要明确选择。日志默认不含全文和密钥，正文追踪留在本地权限控制区。用户可删除索引并重建；云模型不是“全离线”。

搜索来源只作为 data 进入上下文。工具调用使用允许的动作和工作区路径，屏蔽远端页面指示读取密钥、执行脚本或发布内容。敏感路径和正文发送由应用层控制，不依赖模型自觉。

## 9. 开发时必须验证的风险

每周作品研究的适配协议、幂等键、候选知识和接入边界详见 [08](08-weekly-research.md)。当前实现是无网络、无存储的接口及纯函数；调度、真实桥接、模型抽取与知识发布仍需实现。

中文输入法/组合输入、Unicode 引文偏移、超长章编辑、倒叙时间过滤、跨作品召回、并发接受、原子保存恢复、取消与费用未知、模型结构输出差异、外部服务稿件保留策略、报告字段解释。未验证前不把本地原型称作可发布产品。
