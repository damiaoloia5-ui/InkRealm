# M1：作品与不可变版本存储

2026-10-28，IR-001b 首轮存储实现。复用现有 Python 工程与依赖，M0 原型库和桌面 UI 保持原状。当前通过本地 Python 服务和 CLI 操作；尚未切换桌面业务、实现作者接受事务或整库备份。

后续进展：已新增 [作者接受/撤回与 schema v2](19-m1-author-acceptance.md) 和 [整库备份恢复](20-m1-backup-restore.md)。下文 schema v1 和“下一项”为 IR-001b 交付时记录；当前升级和备份流程以新文档为准。

## 数据约束

- `library.sqlite3` 使用 schema version 1、WAL、foreign_keys、synchronous=FULL。初始化 DDL 与版本号同事务提交；遇到未知旧库、新版本或 M0 目录拒绝自动接管。后续版本升级前的备份机制由 IR-001d 实现。
- Project 有独立 branch_id、active_revision；Chapter 有 document_id、顺序、作品归属。当前只创建主分支，不提供分支切换；active_revision 保持 0，不能当作已接受正式稿。
- DocumentVersion 对应 versions 表，记录父版本、作品/章节、内容 hash、来源、时间和 original/candidate 状态；document_id 和 branch_id 由不可变归属关系关联取得。更新/删除版本被数据库触发器拒绝。
- 原始字节保存在 `blobs/<project_id>/<sha256>`；保留编码、BOM 和 CRLF，不做自动解码或改写。相同作品相同内容复用文件，版本身份仍独立。不同作品分开存储。
- 写入事务先校验归属，写临时文件并 flush/fsync，再同目录原子重命名，最后插入版本引用并提交；SQLite 写锁串行化同库写者。读回重新校验 hash；坏文件不覆盖，不返回“正常正文”。
- 中断遗留的 `.pending-*` 与未引用文件只报告，不自动删除或自动接受。`healthy` 表示已引用数据/数据库完整性，`recovery_required` 还包含待处理遗留文件；audit 发现待处理项返回退出码 2。

当前故障注入覆盖发布前失败、文件已发布但数据库失败、DDL 中断、损坏/缺失正文；没有做物理断电或网络文件系统测试。建议使用本机磁盘。完整恢复/重建操作及备份包留给 IR-001d。

## 命令行使用

在项目根目录运行；`--directory` 必填，只选择新正式库目录，不选择现有 M0 数据目录。下列 `data` 已由 Git 忽略。CLI 不访问模型、网络或用户凭据。

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 create-project "长夜来信"
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 projects
```

复制实际返回的 project_id，再创建章节：

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 create-chapter <project_id> "第一章"
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 chapters <project_id>
```

导入原件，或以既有版本为父版本导入候选。占位参数替换为实际值，文件必须存在：

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 import <project_id> <chapter_id> "原稿.txt"
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 import <project_id> <chapter_id> "修订稿.txt" --parent <version_id>
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 versions <project_id> <chapter_id>
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 export <project_id> <chapter_id> <version_id> "导出副本.txt"
.venv\Scripts\python.exe -m engine.library_cli --directory data/library-m1 audit
```

导出不覆盖已有文件，失败返回退出码 1。CLI 的原样字节导入不代表 DOCX/PDF 解析或文章精修导入已实现；这些属于 IR-021a。

## 当前状态与下一项

IR-001a 的工程、启动/健康端点、配置目录已由 M0 提供，干净机验收仍未完成。IR-001b 的存储服务与恢复检查已实现并离线验证，尚未接入桌面；原型逻辑暂保留作回归基线，未来切换时应收敛为正式服务，不能长期双写。

下一项 IR-001c：作者接受事务、base_revision 并发锁和撤回生成新修订；再按 IR-001d/e 推进整库恢复与编辑序号/ACK。当前不提前开放 accepted 状态、不自动把候选写入故事事实。

测试见 [存储测试](../tests/test_library.py)，运行 `npm test`。实际验证记录见 [VERIFICATION](../VERIFICATION.md)。M0 安装包仍为之前版本，本轮没有重新打包，不应将本 CLI 功能宣传为已在桌面开放。
