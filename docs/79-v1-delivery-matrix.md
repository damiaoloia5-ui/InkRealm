# V1 原规划逐项核对

核对日期：2026-10-31。基线是[开发工作分解](10-development-plan.md)的全部 45 行工作项，不新增或删减原验收门槛。本文取代历史文档顶部的“尚未实现”进度描述；历史实验结果仍以各自日期和范围解读。

“工程已实现”表示已有服务、页面或契约及对应离线验证，不代表真实服务、文学效果或完整阶段验收通过。最新运行结果见 [VERIFICATION](../VERIFICATION.md)。本表不会把合成数据变成实稿证据，也不将旧 M3 安装包视作当前代码的安装验证。

## 工作项

| 原规划条目 | 当前工程及证据入口 | 尚须核验或补齐 |
| --- | --- | --- |
| M0 / IR-020a | [桌面原型](17-m0-prototype.md)、[M3 测试包](48-m3-studio-delivery.md) | 新版原生中文输入、保存重启、真实订阅资格 |
| M0 / IR-022a | [视觉基础与交互](25-m1-visual-foundation.md) | 当前代码的真实窗口及性能复测 |
| M1 / IR-001a | 正式服务、独立数据目录、健康检查；[创作服务](47-m3-studio-services.md) | 新包干净启动验收 |
| M1 / IR-001b | 不可变原件、版本与显式迁移；[存储](18-m1-version-storage.md) | 当前 schema 17 的安装升级回归 |
| M1 / IR-001c | 作者接受/撤回、修订冲突保护；[接受事务](19-m1-author-acceptance.md) | 新包正常使用回归 |
| M1 / IR-001d | 原件 hash、迁移快照及[整工作区备份恢复](67-workspace-backup.md) | 新包恢复到新目录后实际打开 |
| M1 / IR-001e | [草稿 ACK、幂等、恢复](21-m1-draft-sessions.md)及正式编辑器接线 | 原生 IME、异常退出恢复实测 |
| M1 / IR-023a | [偏好事件及作用域存储](22-m1-preference-storage.md) | 真实作者偏好样本 |
| M1 / IR-021a | [独立文章原件及映射](23-m1-article-import.md)、[文章版本](68-article-revisions.md) | 新包文章编辑/导出回归 |
| M1 / IR-003a | [实体、来源、三时间与人物认知](24-m1-story-memory.md) | 实稿标注准确性另验 |
| M1 / IR-022b | [tokens、SceneHost、减效及资源清单](25-m1-visual-foundation.md) | V03/V05/V06 完整桌面及资源趋势实测 |
| M2 / IR-002c | [订阅连接、凭据与本地预算](26-m2-connections.md) | 真实账户授权/续期/额度验证 |
| M2 / IR-002a | [订阅流式适配与未知终态](27-m2-model-adapter.md) | 真实提供商行为；不自动转付费路线 |
| M2 / IR-005a | [注册表与固定 hash](28-m2-skill-registry.md) | 打包后逐项加载资源复验 |
| M2 / IR-005b | [角色输出契约、来源与指令隔离](29-m2-skill-outputs.md) | 真实模型输出成功率另验 |
| M2 / IR-005c | [Skill 生命周期](30-m2-skill-lifecycle.md)及[限定发布](74-scene-reading-publication.md) | 有独立阅读证据才发布为效果通过 |
| M2 / IR-021b | [文章体裁及三类 Skill](31-m2-article-skills.md) | 原意与文学效果真实评审 |
| M2 / IR-003b | [记忆候选提取与锚点校验](32-m2-memory-extraction.md) | 实稿遗漏/歧义率 |
| M2 / IR-004a | [有界上下文、来源和必需项预算](33-m2-bounded-context.md) | 实稿检索/泄漏与全部成本 |
| M2–M3 / IR-006p | [版本化规划](34-m2-story-planning.md)、[规划工作台](35-m3-planning-workspace.md) | 新包规划到正文路径回归 |
| M2–M3 / IR-024a | [冻结样本、预算及独立答案工具](62-longform-evaluation-data.md)已实现 | 两部授权实稿及独立标注尚未取得，本条实稿准备未完成 |
| M3 / IR-006a | [初稿运行](41-m3-scene-runner.md)、[声音](45-m3-scene-voice.md)、[修订](42-m3-scene-revision.md) | 真实模型完整单章闭环 |
| M3 / IR-007a | [正式工作台](48-m3-studio-delivery.md)、版本比较/接受/恢复/导出及[千章目录](80-studio-catalog-navigation.md) | 新包中文编辑实测 |
| M3 / IR-020b | 旧 M3 Windows 包、单实例及引擎管理已实现 | 当前代码重新打包、原生运行/恢复；旧包不能代替 |
| M3 / IR-008a | [引文与局部修订](42-m3-scene-revision.md)、[候选接受](43-m3-scene-candidates.md) | 真实语义/接缝回读 |
| M3 / IR-008b | [草稿新增内容反查](46-m3-scene-backcheck.md)和记忆水位门禁 | 计划外事实真实漏检率 |
| M3 / IR-008c | [dirty/epoch](36-m3-memory-invalidation.md)、[审查](37-m3-rebuild-review.md)、[重放与发布](39-m3-memory-ready.md) | 维持保守门禁，不能以影响清单直接恢复 ready |
| M3 / IR-021c | [单篇与选段精修](47-m3-studio-services.md)、[独立文章修订](68-article-revisions.md) | 新包部分接受、保护项及导出回归 |
| M3 / IR-023b | [偏好召回、冲突和撤回](44-m3-preference-recall.md) | 作者真实使用复核 |
| M3 / IR-022c | 核心书库、规划、正文与精修入口已接业务 | V01–V08 的桌面、IME、缩放仍未全部验收 |
| M4 / IR-009a | [报告原件归档](50-m4-report-archive.md)及[证据台账](52-m4-evidence-ledger.md) | 真实服务报告另验 |
| M4 / IR-016 | [多指标与证据来源契约](52-m4-evidence-ledger.md) | 真实端点字段口径；不把未测写作零 |
| M5a / IR-017a | [固定盲评](53-m5-reading-studies.md)、[默认发布](54-m5-scoped-publication.md)、[场景评估](74-scene-reading-publication.md) | 独立读者/作者实验尚未执行 |
| M5a / IR-023c | [同场景偏好对照](55-m5-preference-comparison.md) | 真实归因与误应用评价 |
| M5b / IR-017b | [预登记检测配对](56-m5-detection-pairs.md) | 真实完整报告及阅读对照 |
| M6 / IR-003c/004b/006b | [多卷/支线规划](57-m6-longform-planning.md)、[影响传播清单](60-m6-memory-impact.md)、[关系时间线](75-memory-explorer.md)、[伏笔证据](78-foreshadowing-evidence.md) | [连通块增量重放](81-incremental-memory-replay.md)已实现并通过 791 项全量；完整来源/作者审查仍必须执行，实稿语义与端到端成本另验 |
| M6 / IR-024b | [实际查询](71-longform-query-execution.md)、[阶段调用](73-longform-phase-calls.md)、[独立记忆副本](76-longform-case-memory.md)、[实际改稿影响](77-longform-observed-changes.md) | 实际已执行的是受控模拟；两部实稿 LG01–LG05 未通过 |
| M6 / IR-021d | [多章批次与结构操作](58-m6-refinement-batches.md)、[顺序模型精修](59-m6-block-model-refinement.md)、独立副本 | 长稿真实质量/成本；新包中断恢复与覆盖显示 |
| M7 / IR-013/014 | [OpenNovel 只读桥接](61-opennovel-research-intake.md)、[到期/租约/预算调度](63-m7-research-schedule.md) | 实际来源完整性和长期调度实测；未启动用户真实自动任务 |
| M7 / IR-015/018 | [案例与接受/撤回](64-m7-research-cases.md)、[分析调度](65-m7-research-analysis.md)、场景研究对照 | 真实留出作品的改善及污染检查 |
| M7 / IR-011 | [热点时效、可信度、适配](66-m7-hotspots.md) | 来源内容需作者/真实资料核验 |
| M8 / IR-002b/019 | [独立 API 连接](69-m8-api-connection.md)、[朱雀网关](70-m8-zhuque-gateway.md) | 真账号/端点/额度/结果未验，不宣传已通过检测 |
| M6–M8 / IR-022d | 规划、关系/时间/伏笔、研究、证据、设置与恢复功能入口已实现 | 原规格完整视觉、千章规模与 V09/V11 逐页复测 |
| 交付 / IR-022e | 已有分阶段浏览器检查及离线资源校验 | V01–V12、当前 Windows 安装包、DPI/原生输入/硬件性能完整验收未完成 |
| 交付 / IR-012 | 源码、分阶段说明及测试记录持续保存 | 新版交付包、干净环境全流程、当前使用手册和明确未验清单 |

## 后续工程顺序

1. 伏笔阶段已完成全量回归并提交 `26b678e`；千章主目录、版本分页及浏览器规模核验已完成。
2. 继续核对研究/规划等长列表及其实际交互，不将主目录结果套用到全部页面。
3. 核对精细重建优化范围，保持 RC 门禁：不存在完整依据时不得用“无依赖命中”证明语义无影响，也不得直接清除 dirty。
4. 运行真实页面规模、减效、错误/恢复、缩放及本机性能检查；记录硬件和测试范围。
5. 构建新的 Windows 测试包，验证打包资源及原生读写/重启/恢复，补齐当前使用手册。保留旧安装包，隔离验收数据，不迁移或覆盖用户资料来做实验。
6. 工程范围闭合后按既有顺序进入 V2；真实服务、授权实稿和独立读者实验单列为未验，不能因工程完成改写为通过。

V2 计划和完整原始参考资料继续保留，当前未开始 V2 实现。本表中的“后续工程”不是新的扩展需求，而是原规划剩余项及其验收。
