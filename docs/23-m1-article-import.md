# M1：独立文章导入与精修任务契约

2026-10-28，IR-021a。本地服务/CLI 支持独立文章、原件映射和固定输入任务；尚未接入桌面精修室、模型执行或修改接受。承接 [精修设计](14-existing-text-refinement.md) 与 [备份恢复](20-m1-backup-restore.md)。

后续 [IR-003a 故事记忆](24-m1-story-memory.md) 已增加 schema v6；下文 v5 为本阶段引入时的记录，文章协议保持不变，文章不直接写入小说记忆。

## 独立文章与现有小说版本

`DocumentStore` 将独立文章存为 TextDocument，拥有 document_id、project_id、title、document_kind=article 和独立 active_revision。导入建立不可变 DocumentImport 与 DocumentVersion，修订初始为 0；不创建假章节，不推进小说正式稿或事实库。当前只提供原件版本，文章候选、接受/撤回和自动保存界面在 M3 接入。

小说继续使用现有章节和版本表，通过既有 chapter.document_id 适配到同一来源查询与精修任务入口；本次采用增量表和适配层，不搬迁旧章节历史。`documents` 同时列出独立文章和小说章节；`document-source` 读取指定文档/版本的正文、hash 和当前修订。文章与章节版本不能混用，同名、同内容和跨作品 ID 也不能绕过归属校验。

当前文章存储尚未复用章级 DraftSession、PreferenceEvent 或接受服务；这些章级入口不能直接传文章 ID。后续 M3 须增加文章适配和独立接受语义，不得以假章节规避隔离。

## 导入原件、编码与位置映射

仅支持 TXT、Markdown 或粘贴后作为 pasted.txt 提交的 bytes，单次上限 20 MiB。DOCX/PDF、OCR、富文本格式往返不在此阶段。文件名仅保存 basename，路径和凭据不写入元数据；CLI 不覆盖原文件。

编码必须明确：默认 UTF-8，可选 UTF-8-SIG、UTF-16、UTF-16-LE/BE 或 GB18030。UTF-16 未指定端序时必须有 BOM；BOM 与显式端序冲突拒绝。严格解码，遇到错误不替换字符；不能逐字节编码往返、含 NUL 或不受支持的格式直接拒绝。这里没有编码自动猜测。

原始字节按 hash 保存；处理文本去除开头 BOM，把 CRLF/CR 转为 LF，以 UTF-8 单独保存。Markdown 仍是带标记的源文本，不渲染、不剥离标记。转换记录包括指定编码、实际 codec、BOM 字节数、换行计数、原件长度、处理文本码点数与映射版本。没有改写其他措辞或执行文本内指令。

坐标一律为 **固定处理版本的 Unicode 码点半开区间**，不能使用 JS UTF-16 单元或文件字节位置。映射按相同原件字节步长压缩为 `[text_start,text_end,byte_start,byte_step]`；CRLF 对应一个 LF，但原件跨度仍包含两个换行字符。`article-map` 返回处理文本跨度对应的原件字节跨度，并重新验证原件、处理文本与映射。初始 BOM 不属于处理文本；原件导出会完整保留它。空文件可保留，但不创建非空精修范围。

同 document_id、原件、标题和导入参数重试返回同一回执；同 ID 不同内容拒绝。用新 ID 重复导入同内容会创建独立文档，并复用内容文件。文件写入失败不创建文档；写文件成功后数据库事务失败可能留下孤立 blob，由 audit 报告，不自动删除原件。

## 精修配置与保护项

[refinement-task Schema](../schemas/refinement-task.schema.json) 从 [运行时契约](../engine/refinement_contract.py) 导出，测试防止两者漂移。[合成示例](../examples/refinement-task.json) 的 ID/hash 不能直接用于真实资料，须替换为当前库的值。

任务记录以下内容：

- job_id、document_id、source_version、source_revision、source_hash，固定来源与乐观锁基准。
- text_type：novel / essay / commentary / exposition；小说章节必须选 novel，独立小说片段可选 novel。
- scope：最多 256 个不重叠可写跨度，每个绑定 start/end/exact_quote；只选局部时不会自动扩大到全文。
- mode：proofread、preserve_style、structure_plan、diagnose、suggest_only。结构档位仅保存计划意图；任何模式当前都不实际改稿。
- goals 与 protected_spans：保护区必须与来源原句逐字相符；支持将标题、限定词、引文或关键段落固定下来。保护区可在所选范围之外，也可覆盖全部范围；不因此制造修改。
- length_policy：可空，或字符数上下限；connection_id、skill_versions（含版本/hash）、budget（输入/输出 token 与轮次上限）保存待执行配置。配置存在不证明连接可用、Skill 已获准或额度足够。

JSON Schema 检查形状；运行时额外检查跨度非空、起止关系、原句、范围重叠、长度上下限顺序、重复 Skill ID、版本归属及实际正文 hash。连接和预算可暂留空，任务不会因此伪装成 ready。搜索与检测字段当前固定 not_authorized，未来授权应使用独立受控入口。

创建成功仅为 `status=created, executable=false`，没有排队执行、模型结果、补丁或完成报告。相同 job_id 和相同请求幂等；异请求复用拒绝。记录不可修改，配置调整创建新任务。已有任务可查询 stale：小说用作品正式修订保守判定，接受或撤回正式稿会使旧任务过期；一般文章使用自身修订，不因同项目的小说接受而过期。

R01 的存储与往返场景已测试。R05 本轮只验证选段和保护项契约，不等于模型实际越界修改已受验证；M3 仍须在补丁应用、部分接受和接缝重验时执行这些限制。尚无原意保证、语义等价或检测成绩。

## CLI

目录需独立于 M0 原型；用真实 32 位小写十六进制 ID 替换占位符。

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library article-import <project> <document_id> "D:/文章/原稿.txt" --title "我的文章" --encoding utf-8
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library documents <project>
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library article-info <project> <document_id>
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library article-map <project> <document_id> 0 5
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library document-source <project> <document_id> <version_id>
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library refinement-create <project> job.json
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library refinement-state <project> <job_id>
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library article-export <project> <document_id> "D:/文章/原件副本.txt" --original
.venv\Scripts\python.exe -m engine.library_cli --directory D:/InkRealmData/library article-export <project> <document_id> "D:/文章/处理文本.txt"
```

导出目标存在时拒绝，不覆盖。默认导出规范化处理文本，加 --original 才是字节一致原件。两者均不是精修稿。错误返回 JSON 与退出码 1。

## 迁移、备份与后续

schema v5 增加文章、导入、文章版本和精修任务表，保持既有 DDL 定义。新库为 v5；v1–v4 需显式 migrate，完整快照成功后事务升级；失败回滚。未对用户真实资料执行迁移。

备份格式仍为 1，支持 schema v1–v5。v5 清单额外包含文章和任务计数、原始文件及处理文本引用；位置映射与任务配置随 SQLite 保存。审计也检查这些 blob；损坏原件会阻断备份和来源读取。恢复只写新目录，旧包恢复后提示需要迁移。

20 MiB 是输入上限，不是大文本性能承诺；映射大小随字符编码步长变化而变化，当前没有百万字性能测量。尚未新增 HTTP/桌面入口或安装包。下一项按 [工作分解](10-development-plan.md) 为 IR-003a：实体/别名、事实来源、事件时间与人物认知的最小记忆存储。
