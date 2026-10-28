# M1：作者接受与撤回事务

2026-10-28，IR-001c 本地服务/CLI 实现。承接 [版本存储](18-m1-version-storage.md)，桌面界面和 HTTP 接受路由尚未接入；不更新 M0 安装包。

后续 IR-001e 已新增 [schema v3 草稿协议](21-m1-draft-sessions.md)。下文 v2 为接受事务引入时的记录；当前新库使用 v3，v1/v2 需备份后显式 migrate，接受/撤回行为保持独立。

## 行为与边界

`Library.accept` 要求 base_revision、expected_current_version、candidate_hash、review、request_id 和 author_confirmed=True。review 必须含 decision=approved、reviewer=author、reviewed_hash，并与候选 hash 一致。候选归属和磁盘文件再次核验后，接受事件、正式稿指针、作品修订号在同一事务提交。

作品级修订号作为保守并发边界：同一作品即使修改不同章节，旧基准也会冲突。同一 request_id 和完全相同输入返回原事务回执，不重复接受；请求 ID 重用但内容改变会冲突。历史回执不表示当前指针仍指向该版本，需要通过 state 重新查询。

原件/候选的不可变版本记录不改写 status；正式状态由 chapter_heads 和 acceptance_events 表达。自动导入、保存候选不推进正式稿。作者手工版本与模型候选同样不可覆盖，只能显式接受指定版本。

撤回要求基准修订、当前正式版本、目标接受事件与原因；仅允许撤回该章节最近一次仍生效的接受。撤回新增作品修订及事件，指针恢复到接受前版本；撤回首次接受后，该章恢复为未接受状态。历史正文和接受事件均不删除；这一步不是删除书稿。恢复目标文件损坏时拒绝事务。

确认参数和作者 review 是受信任本地调用方提供的操作意图，**不是身份认证证明，也不是文学质量评审结果**。目前没有模型自动接受入口；未来 UI/HTTP 接入须复用会话鉴权与显式用户操作。M3 的记忆 epoch/dirty 门禁、完整审稿依赖和偏好失效尚待实现，不能用当前事务宣布长篇一致性已完成。

## schema v2 升级

新库直接初始化 v2。v1 库普通打开会拒绝，必须显式执行：

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 migrate
```

升级在写锁下先使用 SQLite backup 保存快照并检查完整性，再事务化建表和推进 schema；失败时回滚到 v1，快照保留。重复 migrate 已是 v2 时只返回 ready，不重复升级。升级不会改正文 blob，也不会处理 M0 库。旧版本程序重新打开 v2 时拒绝写入；升级前应退出其他旧版本进程，不能依靠旧进程缓存的 schema 信息。

IR-001d 已将原数据库单文件副本扩展为包含正文/hash 清单的完整快照，路径为 `schema-backups/v1-<随机标识>/`；详见 [整库备份与恢复](20-m1-backup-restore.md)。旧 `.sqlite3` 副本不含 blob，仍不能当作整库备份包。仅对合成数据库验证了迁移，没有对用户真实资料执行升级。

## 操作示例

先查看当前修订号、正式版本和事件：

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 state <project_id> <chapter_id>
```

作者审阅所选版本后创建 review.json，其中 `<候选的真实hash>` 必须来自该版本：

```json
{"decision":"approved","reviewer":"author","reviewed_hash":"<候选的真实hash>"}
```

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 accept <project_id> <chapter_id> <version_id> --base-revision <修订号> --expected-current <当前版本或none> --candidate-hash <候选hash> --review review.json --request-id <32位小写十六进制ID> --confirm-author
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 withdraw <project_id> <chapter_id> <accept_event_id> --base-revision <最新修订号> --expected-current <当前版本ID> --reason "作者决定恢复前版" --request-id <新的32位小写十六进制ID> --confirm-author
```

重试相同操作保留 request_id 和全部参数；新决定必须换 ID。不要根据上一次回执猜测新基准。操作失败返回退出码 1，正文和指针保持事务前状态。

测试见 [test_acceptance.py](../tests/test_acceptance.py)，覆盖并发、幂等、旧基准、作者确认、hash、跨章归属、损坏正文、回滚、历史保留、CLI 和迁移副本。实际结果见 [验证记录](../VERIFICATION.md)。
