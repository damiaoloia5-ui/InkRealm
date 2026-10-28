# M2 Skill 生命周期与实验执行：IR-005c

2026-10-28。`engine/skill_runtime.py` 和 `engine/skill_runtime_cli.py` 实现独立实验授权/预算账本；`engine/skill_execution.py` 已连接模型适配与输出校验。目前是本地服务与管理 CLI，尚未接入桌面写作工作流；离线角色调用成功不等于真实账户或文学效果通过。

## 存储与旧资产

指定目录中创建 skill-runtime.sqlite3，使用独立 application_id 和 schema v1。SQLite BEGIN IMMEDIATE 串行化状态/预算变更，synchronous=FULL；生命周期事件禁止更新和删除。连接管理阶段只保存状态；执行桥接现在会把本次完整输入上下文、原始回复片段及校验结果写入事件记录，其中可能包含作者正文，仍不保存模型令牌。

不迁移小说 library.sqlite3；小说备份当前也不包含该独立运行库，实验授权不可当作随书自动恢复。未知库、陌生版本拒绝打开，不清空重建。运行对象发现文件丢失会报错。数据库受本机文件权限保护，不能抵抗已控制当前用户的程序篡改。

原 catalog 0.1.0 只读导入：每个指令/权限 bundle + 输出契约 hash + 运行协议版本生成独立版本键。导入只获得 candidate、passed_static_checks、not_run；不会改原 catalog 或伪造效果已评。重复导入不清除 disabled，内容变更产生新 candidate，不继承旧授权。

## 实验状态与预算

作者显式确认一次实验配置，固定作品、任务、模型、Skill 版本、总调用/估算输入预算和空工具列表。该范围内可复用，不逐次要求确认。首次纳入配置才变 experimental，evaluation 始终 not_run。

预留和派发都检查当前配置与 Skill epoch。禁止超范围、旧 hash、停用包；同一实验最多一个未结束请求。除了实验总额度，也按作品/run/Skill 计算每轮上限，创建另一个实验配置不能绕过同轮限制。

派发前取消可释放本地预留；派发后的失败/取消/未知仍消耗调用计数，实际输入高于估算会计入后续预算。请求键幂等，输入变更拒绝；重复派发拒绝；中断需要显式确认，用量未知不补零、不重发。

停用增加 epoch，在途调用仍可记录结束，但结果资格检查返回不可用。恢复需重新检查并确认，先回 candidate，再创建新实验授权；旧配置不能复活。结果资格仅表示当前实验授权仍有效，**不表示可以接受为正式正文**，还需输出/事实/版本及作者接受检查。

default 发布入口保持拒绝，待 M5a 接入适用评价证据和发布校验器；传入 passed、自评分或低检测分都不能绕过。此项仍是完整 IR-005c/M5a 的未完成部分。

## 使用

```powershell
.venv\Scripts\python.exe -m engine.skill_runtime_cli --directory .cache/skill-runtime register
.venv\Scripts\python.exe -m engine.skill_runtime_cli --directory .cache/skill-runtime versions
```

实验 JSON 字段：project_id、task_types、models、skill_keys、max_calls、max_input_tokens；skill_keys 从 versions 读取。`authorize <配置文件> --confirm-author` 明确确认后创建配置，CLI 不生成任何正文。生产运行目录应由桌面数据目录配置，不依赖示例 .cache。

`disable <版本键>` 停用包；`stop <实验 ID>` 停用配置；`reinstate <版本键> --confirm-author` 重新检查恢复候选；`acknowledge <调用 ID> --confirm-author` 确认中断。后两者不自动重发或重新授权。

`execution <调用 ID>` 读取本次记录和原始回复片段，输出可能包含正文，注意保存位置。此入口仅展示，不重新派发。当前没有自动归档/清理策略，运行资料留存量和备份由后续桌面工作流接入。

## 实验执行桥接

`SkillExecution` 要求发送的 evidence_sources 与校验器使用的准确来源/版本/hash 一致；审稿、修订的正文/已选问题/保护区及人物/报告引用另行核对。校验依据不会在模型返回后被替换。完整请求再由 ModelCall 绑定订阅账户与预算。

流程为实验预留 → 独占领取并保存上下文 → 订阅预留 → 实验派发复查 → 订阅派发复查 → 逐片段记录 → 输出校验 → 实验终态与资格复查。两套账本不是一个跨库事务；中间崩溃按保守的未结束/未知记录处理，禁止自动恢复重发。Skill 调用不能绕过 ConnectionManager/UsagePolicy 的权限与额度检查。

每个片段先入库再交给消费者；服务 completed 但 JSON/锚点不合法时，订阅账本保留实际完成与用量，Skill 账本记失败且保存原回复。停用/改 hash 后仍可保存已得结果，但不再具备实验继续使用资格。所有返回结果保持 acceptance_allowed=false，不能绕过正式接受事务。

当前逐片段写库使用同步 SQLite 操作，已验证正确性和资源关闭，未验证高频长流下的交互延迟；异步工作流与批次持久化将在集成时测量后调整。未增加公共任意推理 HTTP 端点，现有桌面仍只有固定连接短测试。

专项测试覆盖候选不可用、确认/范围、重启、幂等、调用与输入预算、跨配置每轮上限、并发、停用/恢复、内容更新、陌生库保留、事件不可改与默认发布拒绝。尚未进行物理断电、真实套餐调用或文学效果评价。
