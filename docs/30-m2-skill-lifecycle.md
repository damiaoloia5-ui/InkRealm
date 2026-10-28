# M2 Skill 生命周期：IR-005c，第一部分

2026-10-28。`engine/skill_runtime.py` 和 `engine/skill_runtime_cli.py` 实现独立实验授权/预算账本。当前只提供本地服务与管理 CLI；连接到模型调用器的桥接仍在下一部分，不能仅凭实验状态宣称写作 Agent 已运行。

## 存储与旧资产

指定目录中创建 skill-runtime.sqlite3，使用独立 application_id 和 schema v1。SQLite BEGIN IMMEDIATE 串行化状态/预算变更，synchronous=FULL；生命周期事件禁止更新和删除。新库和调用记录不包含模型令牌、小说正文或原始模型输出。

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

专项测试覆盖候选不可用、确认/范围、重启、幂等、调用与输入预算、跨配置每轮上限、并发、停用/恢复、内容更新、陌生库保留、事件不可改与默认发布拒绝。尚未进行物理断电、真实套餐调用或文学效果评价。
