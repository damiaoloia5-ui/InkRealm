# Skills 设计与执行契约

状态：四份项目内指令包和候选注册表已编写，其余仍为规格；未安装到全局 Agent，未完成真实模型行为评估。组织方式参考 [Agent Skills](https://www.anthropic.com/research/equipping-agents-for-the-real-world-with-agent-skills)；实际执行由待实现的 InkRealm 应用层管理。

本轮资产见 [catalog.json](../skills/catalog.json)，来源和取舍见 [09](09-skill-research.md)，加载与验收计划见 [10](10-development-plan.md)。本文件的完整示例用于解释；运行时以注册表指向的 SKILL.md 为准，避免示例与实际指令同时重复加载。当前集中 catalog 承担包元数据，暂不重复建立每包 manifest.json；IR-005 后续补上下文预算、冲突声明和输出 Schema。

## 1. Skill 的组成

每个技能包包含 manifest.json（元数据、输入输出、兼容性和版本）、SKILL.md（步骤和边界）、examples（正反例及解释）、可选 checks（受控脚本）和 evaluation_cases（评估场景）。脚本只获得应用分配的文件/网络能力，下载的 Skill 不默认获准任意执行。

元数据至少包括 id、version、description、trigger、required_inputs、outputs、compatible_roles、required_capabilities、allowed_tools、context_dependencies、conflicts_with、review_rules、max_calls、examples_license。运行时保存完整版本 hash，不能在后台更新 Skill 后把旧结果当新版本结果。

加载顺序：先查看元数据，按任务选相关 Skill，再加载步骤与必要样本。开始默认 1–3 个，发现明确依赖时补充；不一次塞入所有写作规则。

冲突处理：作者当前指令与保护事实优先；两个同级风格要求冲突时指出范围并选择局部规则或请求决定。Skill 自称“绝对最高优先级”不改变应用授权。

### 工程验证、实验使用与默认发布

IR-005c 为每个不可变 Skill 版本/hash 定义 candidate → experimental → default，另可停用为 disabled。candidate 不派发；experimental 要先通过结构、路径、权限和反例检查，再进入作者选定的有界实验配置，可用于 M3 和 M5a；default 需要职责匹配的真实评价证据。证据核验技能测版本/报告正确性，不以文学偏好或降分作唯一门槛。停用或新 hash 不继承旧授权，已接受稿不自动回滚。

engineering_status、evaluation_status 与运行时是否实现独立记录。M2/M3 实验能运行不代表效果 passed；M5a 才决定默认发布，解除“先评估才能运行、不能运行又无法评估”的循环。完整状态/迁移及 SK01–SK05 见 [审核补齐](16-plan-review-closure.md#skills)。本轮 catalog/Schema 不改，四份包依旧 candidate/not_implemented/not_run。

## 2. 首批技能目录

| ID | 输入 | 输出 | 关键边界 |
| --- | --- | --- | --- |
| premise-explore | 脑洞、题材、作者底线 | 方向候选、故事承诺、待定项 | 不擅自确定人物死亡或结局 |
| reader-promise | 目标读者、故事方向 | 期待与兑现假设 | 不冒充真实读者反馈 |
| outline-build | 选定方向、事实 | 总纲/近期章纲及因果 | 不把计划当已发生事件 |
| scene-design | 章纲、前文、人物状态 | 场景任务与信息释放 | 不预写每句情绪和措辞 |
| character-voice | 人物关系、压力、样本 | 对话与注意力约束 | 口吻不是固定口头禅 |
| prose-draft | 场景任务、参考清单 | 完整正文候选 | 不输出后台说明，不改保护事实 |
| continuity-review | 正文、事实、视角 | 有证据的冲突问题 | 区分谎言、误解、客观事实 |
| narrative-review | 正文、认可样本、作者意见 | 节奏/解释/声音问题 | 不把所有长短句和标点当错误 |
| local-revision | 锚定问题、保护区间 | 最小修改、影响说明 | 不整章洗稿，不顺带新增设定 |
| canon-propose | 已选正文、旧状态 | 候选档案变更 | 只提议，接受事务才入正式库 |
| trend-adapt | 核验素材、世界设定 | 转化方案、拒绝理由 | 无合适方案可以全部拒绝 |
| feedback-learn | 作者接受/拒绝记录 | 有范围的偏好候选 | 单次偏好不自动升级全局 |
| corpus-research | 固定版本的外部作品、研究问题与处理范围 | 有证据的结构/场景案例候选 | 不改正文或全局 Skill，部分资料不推断全书 |
| detection-evidence-review | 被测文本、服务口径、原始报告 | 版本/范围/字段证据审查 | 不上传，不以人工标签或退出码宣称零分 |
| article-review（待编写） | 原文版本、体裁、观点/论据图、作者目标 | 有锚点的表达/衔接问题与保留项 | 不强加小说情节，不把原稿陈述当核实事实 |
| article-local-revision（待编写） | 已选问题、原文锚点、保护项与邻接段落 | 局部候选和语义变化说明 | 保留立场、限定条件、数据与引文；不得编造经历 |
| meaning-preservation-review（待编写） | 修改前后文本、主张/事实与保护项 | 否定/数量/因果/归因/语气强度风险及出处 | 只给证据，不声明自动证明语义完全等价 |

新增三项是 [已有文章精修](14-existing-text-refinement.md) 的 Skill 规格，尚未加入 catalog。现有四份资产版本不变；一般文章不能直接冒用小说专用输入，体裁路由和新包验收列入 IR-021b。

`corpus-research` 由每周研究流程调用，来源抽取、评估和知识版本接受见 [08 每周作品研究](08-weekly-research.md)。它提取外部案例；`feedback-learn` 提取作者个人偏好，二者分别存储和评估。目前均是技能规格，尚无实际模型执行器。

## 3. 完整示例：场景设计 Skill

名称：scene-design，版本：0.1.0，角色：planner；不需要网络或正文写入权限。

目的：将章纲转为可写场景，明确动作因果、对话意图、心理转折和接缝，保留正文措辞空间。

必需输入：当前作者要求；前章结尾；本章目标；出场人物当时的状态与知识；不可改事实；已接受关系变化。缺失前文时可以起草独立场景，但标记衔接未验证。

步骤：

1. 写出视角人物此刻具体想办成的事，不先套成长主题。
2. 找到对手/同伴各自想办成的事；冲突也可能来自环境或无恶意的误会。
3. 确定场景开始与结束的实际差别，可是事情、信息、关系或感受变化。
4. 列出动作和反应链，每项说明为什么导致下一项。
5. 指出至少一个对话中的目的或回避；若是独处场景则不强制对白。
6. 确定哪些事实可给人物、哪些只能给读者、哪些此时不能透露。
7. 选择叙述节奏和接缝；安静场景允许持续体验，不强加危机。
8. 对照前文检查能力、时间与人物行为，输出待定问题。

输出字段：scene_id、pov、time、place、goals、obstacles、stakes、causal_actions、dialogue_intentions、knowledge_limits、state_changes、reader_promise_refs、protected_facts、transition、open_questions。

失败示例：“主角遭羞辱—冷静讲道理—众人认错—升华主题”。问题：人物目的和代价抽象，回应自动正确，旁人仅用于证明主角。

较具体的设计示例：主角要取回师弟的考核牌；执事不愿承认登记有误；师弟以为主角又要替他认错，抢先把牌摔在桌上；主角先拦住他，随后发现登记簿上同一伤者被记在两支队伍名下。场景以能申请复核但仍未拿回资格结束。此例不要求正文出现某个固定句式。

检查：行为可由当前知识支撑；变化有行动证据；场景目标与读者承诺相关；细纲没有替正文写满总结句。模型检查通过仍需正文验证。

## 4. 完整示例：叙述诊断 Skill

名称：narrative-review，版本：0.1.0，角色：reviewer；只读。

输入：固定正文 hash、相邻正文、角色声音样本、作者意见、程序统计候选。输出 issues，字段含 codepoint_span、exact_quote、problem、why_here、effect、suggested_scope、confidence、counterexample。

步骤：先读完整场景理解情绪目标；逐项检查候选是否确有问题；提供必要的前后证据；说明可保留的例外；按影响排序，优先少量高价值问题。没有问题时输出空清单，不能为了完成任务制造固定数量问题。

禁止仅以“更高级”“更有文学性”“AI 味重”作为理由。不得直接执行改写。对于同一句既有优点又有问题时，要说明需保护的作用。

示例问题：“连续三次在对白后解释人物真正的意思，使读者没有推断空间；但第二处提供了此前未知的信息，应保留或转为合适动作。”这比“删除所有心理描写”更可执行。

## 5. 完整示例：局部修订 Skill

名称：local-revision，版本：0.1.0，角色：editor。

输入：base_hash、指定问题、原文锚点、邻接段落、保护区间、故事状态；输出 patch、change_reason、fact_effects、voice_effects、unresolved_issues。只有应用层验证后才可保存候选。

步骤：确认锚点匹配当前版本；判断问题来自句子还是场景；选择最小范围；保留有效细节与情绪；生成补丁；回读接缝；检查新增事实；解释没有解决的部分。场景问题超出选区时返回 needs_scene_revision，不偷偷重写整章。

拒绝修改并不是失败：若原句已有作用、诊断证据不足，应解释并保留。修订循环有上限，不能以检测分数为唯一奖励无限重写。

## 6. 个性化与训练路线

P0 对应 IR-023a（M1 偏好事件与作用域）和 IR-023b（M3 确认、按场景检索、冲突与撤回）；IR-023c 在 M5a 做固定偏好有/无对照。作者只接受一次修改不自动激活规则；明确选择“记为偏好”并确认范围才 active，模型推断保持 proposed。用户自己的明确偏好无需等待盲评批准；自动提议用的 feedback-learn 仍需遵循 Skill 生命周期。P2 在数据足够且存在稳定改善证据时再探索微调/偏好优化。

运行锁 PreferenceRelease 与实际取用样例，跨人物/作品先过滤再排名，默认不跨作品，撤回使新检索与受影响未接受候选失效。详细字段和 PF01–PF06 见 [偏好闭环](16-plan-review-closure.md#preferences)。训练、测试按作品或场景隔离，不能把评估稿/答案送入风格示例与调参库；真实长稿测试正常建立被测作品记忆是必要输入，答案标注单独隔离。

反馈必须区分作者接受、作者手改、模型建议和读者评论。删除偏好样本后重建活跃索引、撤回后续检索影响；历史 ContextManifest 可能仍保留原样例，要说明保留范围，不能称全部历史已删除。模型训练过的数据能否撤回须另行说明，不能假装删除文件等于消除模型记忆。

首版不建设提示词交易市场。首先让少量 Skills 可解释、可回滚、可评估，再考虑分享和授权。
