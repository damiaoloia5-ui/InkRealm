# M1：持久化草稿、保存确认与恢复

2026-10-28，IR-001e。本轮提供 `DraftStore` 和本地 CLI，承接 [正式稿接受](19-m1-author-acceptance.md) 与 [整库快照](20-m1-backup-restore.md)。桌面原型仍使用 M0 存储，尚未切换到该协议。

后续 IR-023a 已增加 [作者偏好与 schema v4](22-m1-preference-storage.md)。下文 v3 为草稿协议引入时的记录；当前新库为 v4，v1/v2/v3 须备份后显式 migrate，草稿协议保持不变。

## 保存协议

每份草稿绑定作品、章节/document_id、分支、draft_id、writer_session_id、writer_kind、创建时的正式修订号与正式版本。创建要求基准仍是当前正式稿；相同 draft_id 和相同绑定可重试，不能将其重新绑定给别的章节或写者。作者和模型草稿必须使用不同 draft_id、各自写者会话；本地绑定校验用于防止误写，不能代替未来 HTTP 的身份/权限认证，writer_session_id 不是登录令牌。

保存请求携带正文原始 bytes、SHA-256、edit_seq、创建时的 base_accepted_revision、写者会话与类型。序号为 1 至 2^53−1 的整数，可以跳号以适配防抖合并；输入法未提交组合文本（composition_pending=true）拒绝保存。客户端仍可发送上一份稳定快照并标记 false，未提交组合内容不能被称为已保存。

保存使用 SQLite `BEGIN IMMEDIATE` 串行写入：先按现有协议将正文刷盘并发布为不可变 blob，再在同一事务写入不可变回执与草稿最新指针；数据库 WAL + synchronous=FULL。仅事务提交成功后返回 ACK，文件/提交失败抛出错误，不推进已确认序号。保存完全在本地执行，不需要模型连接、记忆 ready 或审稿结果。

响应分为两部分：

- `ack`：该请求实际持久化的 draft_id、edit_seq/ack_seq、content_hash、persisted_at，以及 document_id、分支、写者与基准。相同序号同 hash 重试返回相同回执；正文已损坏时拒绝伪造可恢复成功。
- `state`：事务内看到的最新草稿指针和当前正式基准；base_conflict 表示正式基准已变化。变化后仍可保存原草稿，不会自动重设基准或覆盖正式稿。

已保存的旧序号可以查询/重试原回执，但不会倒写最新指针；同一序号换内容、未保存过的过期序号、换写者/基准均拒绝。时间字段记录此次持久化请求的时间，不能用响应到达顺序判断编辑先后。

未来编辑器只能在 **当前文档/draft_id/写者、edit_seq、hash 均匹配 ACK，且没有未提交组合态** 时显示“已保存”。旧 ACK 对应旧缓冲，不能清除新脏状态。750 ms 防抖、3 秒持续派发、2 秒确认目标及切章/关闭 flush 属于 M3 UI 集成；本轮没有据此宣称实际输入体验或延迟达标。

## 恢复与原件保护

`drafts` 枚举某章节的草稿；`draft-state` 返回最后确认序号、正式基准冲突与 recoverable。未保存的空会话不可恢复；损坏草稿仍可被列出，但明确标为不可恢复。`draft-export` 可按已确认序号导出预览，保留 BOM/换行/空正文，拒绝覆盖已有文件。

作者检查后通过 `draft-recover` 提交当前 ack_seq/hash 和确认，将正文转成新的不可变候选版本；父版本是创建草稿时的正式版本。草稿在预览后变化则拒绝恢复，重复恢复同一当前快照复用原候选。旧基准冲突随回执返回，须在后续审查中处理。

恢复不接受正式稿、不更新事实/记忆、不清空草稿；接受仍需独立作者接受事务。历史保存回执和正文暂不自动清理，持续长时间编辑会增加存储，保留策略后续需单独设计。现有 UI 里的未发送缓冲不会出现在恢复列表中。

## schema v3 与备份

新增 draft_sessions、draft_saves、draft_recoveries。会话绑定、历史保存与恢复映射受不可变触发器保护；正式版本表和接受事务保持独立。

新目录直接创建 v3。已有 v1/v2 必须显式 `migrate`：在写锁下生成完整旧 schema 快照，再事务化升级；备份失败或 DDL 失败不推进 schema。备份命名为 `schema-backups/v<旧版本>-<随机标识>/`。迁移前退出旧版进程，不能让仍持有旧代码的进程继续写入。没有对用户真实数据库执行升级。

快照格式版本仍为 1，schema 支持 v1/v2/v3；v3 清单增加 drafts/draft_saves 数量，引用集合包含所有已确认草稿正文。旧格式 v1/v2 包无需添加新字段即可验证/恢复，恢复后仍保留旧 schema 并提示显式迁移。审计同样检查草稿 blob，不将其误报为孤立文件。

## CLI 示例

以下占位符需替换为真实 ID、当前修订和文件 hash；writer/draft ID 使用 32 位小写十六进制，可通过 PowerShell `[guid]::NewGuid().ToString('N')` 生成一次并保存，重试保留原 ID。先用 `state <project> <chapter>` 取得当前正式基准。

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" migrate
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" draft-start <project> <chapter> <draft> --writer-session <writer> --kind author --base-revision <revision> --expected-current <version或none>
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" draft-save <project> <chapter> <draft> "draft.txt" --writer-session <writer> --kind author --base-revision <创建时revision> --seq 1 --hash <正文SHA256>
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" drafts <project> <chapter>
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" draft-state <project> <chapter> <draft>
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" draft-export <project> <chapter> <draft> "preview-new.txt" --seq 1
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" draft-recover <project> <chapter> <draft> --seq 1 --hash <正文SHA256> --confirm-author
```

CLI JSON 成功/错误输出固定为 UTF-8，正文通过文件导入/导出。重复保存必须使用相同 bytes/hash/序号；新编辑使用更大的序号。命令不自动切换桌面资料库，不调用模型。

## 验证边界与下一项

[专项测试](../tests/test_drafts.py) 覆盖回执重试/乱序、同序号并发、写者与章节隔离、中文原始字节、组合态拒绝、旧基准保留、候选恢复、提交/文件故障、草稿备份、v2 升级与回滚。子进程在 ACK 后被强制结束可恢复已确认文本；在正文发布后、事务提交前异常退出则保留上次确认并报告孤立文件。

这验证 DR02/04/06 的存储场景；并非真实断电、硬盘故障、窗口崩溃或 Windows 输入法联测，DR01–DR06 的完整 UI 验收仍在 M3。实际结果见 [验证记录](../VERIFICATION.md)。下一项按工作分解表为 IR-023a：作者偏好事件、作用域与发布/撤回存储。
