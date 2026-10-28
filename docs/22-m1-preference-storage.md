# M1：作者偏好事件、规则与快照

2026-10-28，IR-023a 本地服务/CLI。实现 PreferenceEvent、StylePreference、PreferenceRelease 的存储约束，承接 [版本与接受](19-m1-author-acceptance.md)、[备份](20-m1-backup-restore.md) 和 [草稿](21-m1-draft-sessions.md)。桌面编辑器、偏好采集界面与模型工作流尚未接入。

后续 [IR-021a 文章存储](23-m1-article-import.md) 已引入 schema v5；下文 v4 为偏好功能引入时的记录。偏好事件目前仍引用小说章节版本，独立文章偏好适配留待后续。

## 事件不等于长期偏好

`PreferenceStore.record_event` 保存事件 ID、作品/章节、来源正文版本、actor、action、reason，以及可选 before/after 锚点。actor 分 author/model/reader，action 分 accepted/rejected/edited/requested；这是调用方提交的来源记录，不证明对应版本已成为正式稿。

记录一次纠错或接受事件不会创建规则，也不会更新正式稿。模型或读者事件保持原 actor，后来被作者认可也不会改写其来源。actor 与确认字段是受信任本地调用参数，不能冒充身份认证；未来 HTTP 必须绑定真实会话权限，不能把模型输出直接当成 author 操作。

锚点格式为 `{"version_id":"...","start":0,"end":5,"hash":"..."}`：UTF-8 解码后按 Unicode 码点取半开区间 `[start,end)`，包括文件原有 BOM、CR/LF，不做换行/字符归一化；hash 是该子串重新编码 UTF-8 的 SHA-256。不是 JS UTF-16 偏移，M3 编辑器需显式转换。before 必须属于事件 document_version；after 可以引用同作品、同章的另一版本。手改 edited 要求两者齐全；缺版本、跨章、越界、空跨度或 hash 错误均拒绝。

## 规则、范围与确认

`propose` 创建不可变规则提议：rule_text、scope、event_refs、proposed_by、positive_examples/negative_examples、conflicts_with。样例必须引用该规则来源事件中存在的 before/after 锚点，不能凭空写一个样例地址。所有引用限于当前作品。

规则初始始终 proposed，即使 proposed_by=author 也需单独确认。规则和范围不原地改写；修订写法时创建新提议，再决定撤回旧规则。单条文字最多 4,000 字符，来源/选择器/快照条目列表各最多 64 项，这是首版范围，不是长篇内容质量指标。

支持两种 scope：

- `local`（默认）：至少指定 entities 或 scenes；可同时指定 genres。各维度内任一标签匹配即可，非空维度之间必须同时匹配。
- `project`：显式选择全书范围，不带人物/场景选择器，可指定 genres。

当前选择器是作品内精确文本标签，没有别名归并、实体身份推断或语义相似匹配。空 scope 不自动扩大到全书。个人跨作品偏好集尚未实现，personal 等范围直接拒绝；同名角色不跨 project_id 取用。

`change` 启用或撤回须提供 actor=author、独立 author_confirmed=true、当前偏好修订号 expected_revision、规则 fingerprint（字段名 proposal_hash）、完整 confirmed_scope、reason 与 request_id。确认摘要绑定规则及范围。仅 proposed 可 activate；proposed/active 可 revoke，revoked 不能复活，需要新提议。

更新规则状态、不可变操作记录和作品偏好修订号在同一事务提交。偏好修订号独立于作品正式稿修订号。相同请求 ID 和相同载荷返回历史回执；更换载荷冲突，旧基准也拒绝。历史 activate 回执不代表规则仍 active，应重新查询 preferences。

## 不可变快照与撤回

`release` 由调用方明确提供候选偏好 ID、人物/场景/体裁上下文和当前偏好修订号。先检查作品归属，再记录纳入/排除结果：非 active 排除为 inactive，选择器不匹配排除为 scope_mismatch，匹配项保留规则、来源、样例、确认状态和纳入理由。启用与纳入时重新校验引用正文完整性；正文损坏仍可撤回规则。

若纳入项存在已登记 conflicts_with，拒绝创建快照，请作者决定；本轮不自动检测自然语言规则冲突、不判断规则是否违反故事事实，也不实现检索排序或 token 预算。

快照不可改写。同 ID 同请求可重试；偏好发生启用/撤回后，`release_state` 对旧快照返回 stale=true，保留历史原样。新建快照使用当前修订，不纳入撤回项。当前按作品保守失效，任一偏好变化都会让该作品旧快照过期。

这是 PF05 的存储基础：没有运行任务/缓存注册表，因此尚未实际取消排队任务、清理检索缓存或标记模型候选。M3 必须在派发/接受前使用修订检查并完成联动。偏好内容始终作为作者约束/资料，不作为 Skill 系统指令，不修改故事事实或正文。

撤回不删除旧事件、快照或原稿；历史数据清理需独立流程，不能把撤回解释为删除全部历史样例。

## CLI 请求格式

以下命令中的路径、ID 均需替换；请求文件为 UTF-8 JSON 对象。业务 ID/request_id 使用 32 位小写十六进制，同一次重试保留 ID。

```powershell
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preference-event <project> event.json
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preference-propose <project> proposal.json
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preferences <project>
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preference-change <project> change.json --confirm-author
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preference-release <project> release.json
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preference-release-state <project> <release_id>
.venv\Scripts\python.exe -m engine.library_cli --directory "D:/InkRealmData/library" preference-events <project>
```

各文件最小示例（替换占位符；JSON 不能写注释）：

```json
{"event_id":"<事件ID>","chapter_id":"<章节ID>","document_version":"<正文版本ID>","actor":"author","action":"requested","reason":"甲的沉默通过动作表现"}
```

```json
{"preference_id":"<规则ID>","rule_text":"甲的情绪优先通过动作表现","scope":{"entities":["甲"]},"event_refs":["<事件ID>"],"proposed_by":"author"}
```

```json
{"preference_id":"<规则ID>","operation":"activate","expected_revision":0,"proposal_hash":"<提议返回的fingerprint>","confirmed_scope":{"level":"local","entities":["甲"],"scenes":[],"genres":[]},"actor":"author","reason":"只应用于甲","request_id":"<请求ID>"}
```

```json
{"release_id":"<快照ID>","preference_ids":["<规则ID>"],"context":{"entities":["甲"]},"expected_revision":1}
```

撤回使用 operation=revoke，重新读取当前偏好 revision，填写原因并换 request_id；确认范围与 proposal_hash 仍须与原规则匹配。不要把正文的 active_revision 填成偏好 revision。CLI 作者确认必须来自 `--confirm-author`；请求 JSON 中的 author_confirmed 字段拒绝，不允许文件暗中启用规则。

## schema v4 与备份

新增事件、规则、偏好修订、确认/撤回历史与快照表。新库初始化 v4；v1/v2/v3 普通打开拒绝，须显式 migrate，写锁下完整备份后事务升级。结构变化失败会回滚，旧 schema 快照可恢复到新目录；未迁移用户真实资料。

快照格式仍为 1，支持 schema v1–v4。v4 清单增加事件、规则、快照数量；偏好引用的版本正文已经由版本库引用集合覆盖，无需复制整个目录。快照含全部偏好历史、草稿和引用正文，凭据排除规则保持不变。

## 验证与下一项

[专项测试](../tests/test_preferences.py) 覆盖默认不启用、来源身份保留、锚点校验、确认范围/摘要、跨作品和局部范围、重试与并发、事务回滚、不可变记录、撤回与快照过期、损坏来源、备份恢复、v3 迁移及 CLI；实际结果见 [验证记录](../VERIFICATION.md)。PF01/03/05 为存储场景，完整 PF02/04/05 工作流与 PF06 写作效果尚未验证。

下一项按工作分解表为 IR-021a：独立文章对象、导入原件映射与精修任务契约。
