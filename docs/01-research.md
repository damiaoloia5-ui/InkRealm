# 网站调研与证据

检索日期：2026-10-26。范围为代表性产品和阅读平台，不是穷尽全网。功能文档证明厂商如何描述功能，不能证明文学效果、用户规模或稳定通过检测。

证据分级：A＝官方产品/开发者文档；B＝论文，受其样本和实验条件约束；C＝第三方体验，只作线索；D＝本项目设计假设。A 不等于独立实测。

## 1. 写作工具比较

| 产品 | 一手可见特点 | InkRealm 的取舍 | 证据边界 |
| --- | --- | --- | --- |
| 星月写作 | 多模型、共享提示词、写作/续写/润色、拆书、人设和大纲等入口；另有词条卡、工作流教程 | 学习任务入口与可复用经验；个人反馈要进入 Skill 版本 | 官网首页在此前同日调查中实看；内部页超时；教程页面检索不等于完整观看；知识库实现不明 [S01–S03] |
| Novelcrafter | Codex 按名称/别名触发上下文，可设始终加入或不加入；Progressions 与场景关联 | 建立可解释资料选择、按场景生效事实和别名管理 | 功能文档明确，未实测中文长篇；不能据此保证零幻觉 [S04–S05] |
| Sudowrite | Story Bible 整理脑洞、梗概、纲要与场景；Muse 提供小说写作和风格样本入口 | 分层规划和风格示例可借鉴；模型质量单独做中文盲评 | Muse 去套路等优势属于厂商声明；未验证中文效果 [S06–S07] |
| NovelAI | Lorebook 按触发条件插入资料；上下文查看器显示资料组成和预算 | 上下文清单、触发理由、预算管理纳入 P0 | 某些设置依模型不同；不照搬所有模型的参数支持 [S08–S09] |
| 马良写作 | 公开说明规划、正文、档案整理、诊断分工，支持段落对比和模型分开选择 | 借鉴职责分离、出处化档案、逐段接受；撤销采用新修订保护手工编辑 | 官方功能描述，未实测；不用其竞品比较当中立评价 [S10] |
| 蛙蛙写作 | 官方入口可访问标题，动态应用正文未成功提取 | 保留为后续登录体验对象 | 本轮不依据导航站补全其能力，也不认定批量质量已验证 [S11] |

共同启示：资料的选择方式、任务产物、作者修改权和失败恢复，比“接入多少模型”更能构成可用的创作工作台。差异化必须来自中文写作样本、偏好数据和效果证据。

## 2. 阅读平台：观察与策略必须分开

| 平台 | 本轮可核实事实 | 我们的策略假设（D，待读者验证） | 不应推导的结论 |
| --- | --- | --- | --- |
| 番茄 | 官方榜单说明区分类别，按在读数据排榜；新书与阅读榜有不同条件 [S12] | 降低开篇理解负担，及早兑现标题/简介承诺；按题材实验事件与关系节奏 | 在读不是新增人数、销量或收入；不能从榜单反推推荐算法 |
| 起点 | 官方应用介绍包含原创网文、书友互动和书单等体验 [S13]；榜单网页本轮未成功读取 | 长篇关注能力边界、长期目标、关系成长和阶段兑现 | 不把某类升级文写法当所有频道的唯一偏好；不猜付费转化率 |
| 晋江 | 官网月榜可见类型、进度、字数与作品积分等字段 [S14] | 对选定关系向题材，重点测人物主体性、关系变化、承诺兑现与标签准确性 | 作品积分不等于阅读人数；不把全站概括为同一种情感模板 |
| 盐言故事 | 开发者应用介绍覆盖短篇和长篇、多类型、榜单与互动；强调较短时间内的完整阅读体验 [S15] | 短篇优先检查核心问题、信息递进、反转因果、结尾闭合 | 不虚构固定字数门槛、过稿率、收益和“内部渠道” |

平台配置必须是可覆盖的版本化配置，不是刻板印象。至少包含目标题材、目标读者、篇幅、阅读场景、允许的慢节奏、兑现预期、来源与更新时间。作者可以选择不追热点。

本轮没有获得各平台实时推荐权重、后台留存、作者真实收入或全量投稿政策。上线前再核对作者后台。番茄可检索到整治大规模量产低质内容的官方公告，本轮正文抽取不完整，只确认标题与日期，不扩写具体处罚条款。[S16]

## 3. 如何开展后续榜单研究

初始研究每个目标题材可抽取约 20 个公开样本作为探索规模，包含新书、成熟连载、完结及非头部作品；不得宣称统计代表全站。只读公开或已授权内容，保留来源与可见范围。分析书名/简介时不能声称读过全文。

逐项记录：榜单种类、采集日期、题材、作品阶段、可见篇幅、故事承诺、开篇事件、人物目标、关系冲突、兑现方式和反例。不同榜单数值不合并；明星作者、曝光、存续时间和推广会造成偏差。排名相关性不能解释为某个句式导致成功。

输出题材观察卡、读者期待假设和可验证的写作实验。提炼叙事方法时不复用原文、专有设定或独特情节组合；授权样本和自有作品优先用于风格库。

## 4. 研究与检测依据

Re3 和 DOC 支持“规划—带状态生成—筛选/修订”的研究方向；实验篇幅和语言不等于百万字中文连载。[S17–S18]

检测可靠性研究表明检测结果有条件限制，不是作者身份鉴定。[S19] 腾讯云已提供朱雀检测接入文档，列出文本分类、鉴权及同步/异步方式；可作为未来官方适配入口。[S20] 未创建网关或开通服务，未验证账户权限、价格、长度限制、返回字段和网页/API结果一致性。

## 5. 来源登记

以下均为直接来源；除 S01 同日上轮浏览器观察外，其余在本轮打开或取得搜索正文。链接可供复核，产品内容会变化。

- S01 [星月官网](https://xingyuexiezuo.com/#/welcome)：A；任务入口、提示词和模型展示；未验证内部实现。
- S02 [星月词条卡教程页面](https://www.bilibili.com/list/3546695700842954?bvid=BV1mJ29YQE86&oid=113292529900074)：A 类产品教程线索；仅页面信息。
- S03 [星月工作流教程页面](https://www.bilibili.com/list/2663774?bvid=BV19DFUzkEqg&oid=116045453005185)：同上；不以标题证明长篇质量。
- S04 [Novelcrafter Codex Tracking](https://www.novelcrafter.com/help/docs/codex/codex-tracking)：A；触发与上下文控制。
- S05 [Novelcrafter Progressions](https://www.novelcrafter.com/help/docs/codex/progressions-additions)：A；变化在关联场景及之后加入上下文。
- S06 [Sudowrite Story Bible](https://docs.sudowrite.com/using-sudowrite/1ow1qkGqof9rtcyGnrWUBS/what-is-story-bible/jmWepHcQdJetNrE991fjJC)：A；故事组织与规划。
- S07 [Sudowrite Muse](https://docs.sudowrite.com/using-sudowrite/1ow1qkGqof9rtcyGnrWUBS/sudowrite-muse/4k9bFDMSyic6mFPkYFHrkZ)：A；小说模型和风格示例入口；效果为厂商声明。
- S08 [NovelAI Lorebook](https://docs.novelai.net/en/text/lorebook/)：A；资料激活与模型差异。
- S09 [NovelAI Context Viewer](https://docs.novelai.net/en/text/editor/advancedsettings/)：A；上下文组成与预算查看。
- S10 [马良智能体协作](https://maliangwriter.com/features/multi-agent-system)：A；职责分工与作者介入。
- S11 [蛙蛙官方应用](https://wawawriter.com/app/)：A；只取得入口标题，功能待实测。
- S12 [番茄排行榜](https://fanqienovel.com/rank)：A；榜单解释，不摘录榜单作品正文。
- S13 [起点读书开发者介绍](https://apps.apple.com/app/id534174796)：A；功能介绍，不采信用户评论为规则。
- S14 [晋江月榜](https://www.jjwxc.net/topten.php?orderstr=5)：A；栏目和展示字段。
- S15 [盐言故事开发者介绍](https://apps.apple.com/cn/app/id6444362523)：A；阅读产品定位，投稿后台未进入。
- S16 [番茄低质量产公告](https://fanqienovel.com/writer/zone/article/7602950185735438398)：A；本轮仅标题与 2026-02-04 日期可读。
- S17 [Re3](https://aclanthology.org/2022.emnlp-main.296/)：B；规划、状态与修订。
- S18 [DOC](https://aclanthology.org/2023.acl-long.190/)：B；细纲和生成控制。
- S19 [Can AI-Generated Text be Reliably Detected?](https://arxiv.org/abs/2303.11156)：B；检测边界，不推导朱雀小说分数。
- S20 [腾讯云朱雀调用文档](https://intl.cloud.tencent.com/zh/document/product/1145/82374)：A；接入候选，未调用。
- S21 [LiteLLM Router](https://docs.litellm.ai/docs/routing)：A；上轮已查的模型适配候选，开发时锁定版本再核对。
- S22 [LangGraph Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)：A；上轮已查的持久化候选，开发时再核对。
- S23 [Agent Skills 说明](https://www.anthropic.com/research/equipping-agents-for-the-real-world-with-agent-skills)：A；按需加载指令、脚本与资源的组织方式。

## 6. 没有采纳的说法

导航站的夸张提升比例、作者收益截图、竞品互评、短视频标题、模型自评和匿名“过检”故事都不进入效果证据。没有一项本轮材料证明 InkRealm 能生成稳定检测为 0 或保证读者喜欢的小说。
