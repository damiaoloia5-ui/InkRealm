# M1：整库快照与新目录恢复

2026-10-28，IR-001d 本地服务/CLI。承接 [作者接受事务](19-m1-author-acceptance.md)，备份当前正式资料库的所有作品、章节、不可变版本、原件、正式指针与接受/撤回历史。桌面入口尚未接入，M0 草稿库不在本次格式中。

后续 IR-001e 已扩展 [schema v3 和持久化草稿](21-m1-draft-sessions.md)：当前快照覆盖已确认草稿正文及回执，支持 v1/v2/v3；旧库恢复后提示显式 migrate。下文 v1/v2 与下一项描述保留为 IR-001d 交付记录，当前迁移规则以新文档为准。

## 快照内容与一致性

备份使用独立新目录，内含 `library.sqlite3`、数据库快照引用的 `blobs/<project_id>/<hash>`、`manifest.json` 与 `COMPLETE`。清单记录格式版本、schema 版本、创建时间、作品/章节/版本数量、逐文件 SHA-256 和字节数；完成标志绑定清单 hash。

按资料库取得进程间 `.snapshot.lock`，通过 SQLite backup API 生成一致数据库快照，再按该快照复制引用文件。普通写稿不需要此锁，可以继续提交新的不可变版本；快照完成后的版本不混入这份备份。目前没有自动文件删除器；未来清理器必须取得同一快照锁。锁由操作系统随句柄/进程释放，留存锁文件不表示仍被占用。

文件分块复制、刷盘并回读校验，最后写完成标志并移除 `BACKUP_INCOMPLETE`。发生错误时保留未完成包，拒绝验证/恢复，不自动清理或覆盖它。重新尝试使用新目录。此设计和故障注入不能替代真实断电/硬盘损坏测试。

只复制上述白名单内容，不遍历打包整个用户目录。OAuth/API 凭据、`.env`、缓存、锁文件、旧备份、孤立/待发布文件不在包内；原目录中被排除的文件保留。未知表或结构变更拒绝生成可用包。正文或审查字段里作者自行写入的内容仍会随书稿保存，备份不是敏感文本识别/脱敏器。

当前没有正式配置、Skill/知识发布或报告附件的持久化表，因而不虚构这些清单。后续新增 schema 与引用类型时，必须同步备份格式和测试；同理，IR-001e 的持久化草稿需扩展快照覆盖。不能将当前快照称为未来所有模块的完整备份。

## 操作

目标的父目录须存在，目标自身须不存在（空目录也拒绝复用）。目录可包含中文和空格：

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" backup "E:/InkRealmBackups/snapshot-20261028"
.venv\Scripts\python.exe -m engine.library_cli --directory "E:/InkRealmBackups/snapshot-20261028" verify-backup
.venv\Scripts\python.exe -m engine.library_cli --directory "E:/InkRealmBackups/snapshot-20261028" restore "D:/InkRealmData/restored-20261028"
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/restored-20261028" projects
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/restored-20261028" audit
```

以上为示例路径，命令不会自动创建 E 盘或父目录。成功返回 JSON 与退出码 0，失败退出码 1；用户核对返回的作品/章节/版本数量并抽查原文后，自行选择恢复目录。当前不会切换桌面正在使用的数据目录。

同盘快照有助于恢复误操作，但无法防护整盘损坏；重要书稿可将备份目标设在另一磁盘或用户指定介质。文件未加密，hash 用于完整性核验，不是来源签名或访问权限。

## 恢复与失败保护

先检查完成标志、清单结构/大小、文件白名单、逐文件 hash/长度、SQLite schema/完整性/外键及全部正文引用，再创建目标。拒绝路径穿越、符号链接/目录联接、额外文件、缺失引用、未知 schema；格式 v1 上限为 100,000 个数据文件和 10 MiB 清单。

恢复复制到全新目录，期间保留 `RESTORE_INCOMPLETE`；复制时再次核对原清单 hash，数据库再次验证后才移除标记。源备份在校验后被改动也不能绕过复制校验。半恢复目录与备份包均不能被 Library 直接打开；只能选新目录重试。不会覆盖旧资料、已有目标、源备份自身或其子目录，不自动删除失败现场。

## 升级保护

支持 schema v1/v2 快照与恢复；v1 恢复保留 v1，并返回 `requires_migration=true`，普通打开仍拒绝，必须显式 migrate。v1 升级在数据库写锁下先制作 `schema-backups/v1-<随机标识>/` 完整快照，包含全部引用正文，成功后才执行事务升级；缺正文/hash 错误/备份失败均阻断升级。DDL 失败回滚 schema，完整备份保留。

这取代 IR-001c 的单个数据库副本方式。旧版留下的 `.sqlite3` 副本不自动删除，也不会被当作完整备份。新库仍直接创建 v2，已有 v2 不需要迁移；未知/较新 schema 拒绝写入。执行升级前须退出旧版进程，桌面升级/安装器集成仍待交付阶段。

## 验证范围与下一项

[备份恢复测试](../tests/test_library_backup.py) 覆盖多作品/原件字节/正式指针/历史往返、备份时继续提交、凭据文件排除、缺损文件、清单与数据库不一致、未完成包、写入失败、目标冲突、迁移前完整备份和失败回滚、命令行。D05 的磁盘满/权限错误使用故障注入，D06 为本地存储场景；不宣称真实磁盘故障、Windows 原生窗口或完整桌面验收通过。

实际结果见 [验证记录](../VERIFICATION.md)。下一项按计划为 IR-001e：DraftSession、编辑序号/ACK、幂等保存和草稿恢复协议。
