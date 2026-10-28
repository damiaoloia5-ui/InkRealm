# 设计包交付检查

## M1 整库快照与恢复 IR-001d（2026-10-28）

- 接续时检查并分析 IR-001c 的 8 个未提交文件，均为上一阶段源码、测试与记录，按范围提交为 2646973。IR-001d 修改前工作区干净，以该 HEAD 为回退点，无额外修改前备份 commit；代码图谱尚无本项目索引，回退读取源码。
- 新增一致 SQLite 快照、进程间备份锁、仅复制快照引用正文、逐文件 hash/长度、完成标志和坏包拒绝；恢复仅写不存在的新目录，中断标记阻止 Library 打开。只读打开备份不初始化资料库，原库、原件和候选保留。
- v1 显式升级前使用完整快照替代数据库单文件副本；正文缺失/损坏或备份失败阻断升级，DDL 故障回滚且完整备份可恢复。未知 schema/表结构拒绝，原有单文件副本不删除；未对真实用户库执行迁移。
- 74 项 unittest 全部通过（原 57 + 新增 17）。覆盖多作品原件字节/版本/正式指针/历史往返、快照之后并发提交隔离、凭据文件与孤立文件排除、备份锁冲突/错误后释放、坏包/坏库/缺引用/路径穿越、恢复期间包内容改变、现有目标拒绝、CLI，以及迁移快照和回滚。
- 首轮因 Windows 对只读句柄 fsync 报错失败；核对差异后仅改为可写句柄刷盘，保留原断言并重跑通过。磁盘满/只读权限为故障注入，中文/空格路径为实际临时目录；未进行真实磁盘写满、断电、硬件故障或原生桌面恢复测试。
- 前端 lint、typecheck、Vite build 通过；产物大小与 M0 一致（主 JS 337.79 kB、3D 915.65 kB、CSS 13.95 kB），前端源码未改，未重复浏览器检查或重打安装器。保留现有 Starlette 测试客户端弃用警告，未调整依赖。
- 文档与既有契约检查通过；新增 [备份操作与边界](docs/20-m1-backup-restore.md)。清单格式仅覆盖当前 schema v1/v2，后续 DraftSession、Skill/知识发布、报告等模块须扩展引用清单；同盘副本不能证明对整盘损坏的保护。
- Git 仅纳入源码、测试和说明，不含数据库、正文、快照、凭据或构建产物；按范围检查并本地提交，不创建 tag、不 push。下一项 IR-001e，完整 M1、桌面与账号验收仍未完成。

## M1 作者接受事务 IR-001c（2026-10-28）

- 修改前 main 干净，HEAD c3d822c；无修改前备份提交。仅在独立版本服务增加接受能力，M0 数据和运行入口不变。
- schema v2 新增章节正式指针与不可变接受事件；v1 普通打开拒绝，显式 migrate 先保存并校验 SQLite 一致副本，再事务升级。副本不含 blob，不冒充整库备份；未升级用户真实资料。
- 接受核对作品修订、正式指针、候选 hash、作者审查和确认；请求指纹提供幂等回执。撤回仅针对该章最新生效接受，新建修订恢复之前指针；历史版本与事件保留。
- 57 项 unittest 通过（原 44 + 新增 13）：并发同基准只成功一次、重复回执/不同载荷冲突、旧指针保护、跨章拒绝、文件损坏阻断、撤回后重启、首接受撤回、不可变事件、更新修订失败的完整回滚、显式升级/失败回滚/副本可读、CLI 作者确认。未执行物理断电或真实账号测试。
- 文档检查 27 份 Markdown、168 个本地链接与既有契约通过。前端 lint、typecheck、build 全部通过；前端保持原状，未重打安装器或运行桌面 UI。
- 当前为受信任本地服务/CLI，不含 HTTP 路由、身份认证、UI 接受流程、M3 审稿依赖及记忆失效。下一项为 IR-001d；确认字段不能证明调用方真实身份或文本质量。
- 差异检查后按范围本地提交，不创建 tag、不 push；无正文、数据库、副本、凭据或构建产物纳入 Git。

## M1 版本存储 IR-001b（2026-10-28）

- 修改前 main 干净，HEAD b3df0bc；无修改前备份提交。代码图谱未索引 InkRealm，回退读取源码和计划。M0 待验项继续保留。
- 新增 Library 存储服务与 CLI，独立 directory 必填，不迁移原型数据库；schema v1 原子初始化和未知/较新版本拒绝，WAL + FULL，作品/章节/版本归属约束、原件字节文件、hash 回读校验和恢复审计。
- 44 项 unittest 通过（原 31 + 新增 13），覆盖原件/修订重启回读、内容复用、跨作品隔离、不可变触发器、原子文件发布故障、数据库提交失败后的遗留、损坏/缺失文件、schema/目录保护、DDL 回滚与 CLI 导入/导出不覆盖。初次 Windows 硬链接权限失败后按原计划改原子重命名；修正测试连接显式关闭后重跑，不放宽断言。
- lint、typecheck、前端 build 通过；文档检查 26 份 Markdown、163 个本地链接及既有契约全部通过。前端和 M0 运行入口未修改。未重新打包安装器；旧安装包仍为 M0，未将 CLI 能力冒充桌面入口。
- 本轮恢复证明限于故障注入与重启检查，不是物理断电或完整备份恢复验证；IR-001c 接受/撤回、IR-001d 备份、IR-001e DraftSession 尚未完成。未调用模型、登录、检测、抓取或上传真实书稿。
- 按范围检查差异、只暂存本轮源码/测试/说明并本地提交；无 tag、无 push，实际提交见 Git 历史。

## M0 原型实现与交付（2026-10-27 至 2026-10-28）

- 开始时 main 干净，HEAD d870afa 为回退点；继续时逐项分析未提交内容，均为本次原型实现留下的工作。未提交用户既有改动，无需额外修改前备份 commit。
- 实现 Windows Tauri 壳、打包 Python 引擎、隔离 SQLite 草稿库、3D 书库、单章写作室、保存/回读/TXT 导出、独立固定流式演示和官方订阅 OAuth/短请求探测入口。运行说明见 [M0 指南](docs/17-m0-prototype.md)。未执行真实账户授权或推理。
- lint、TypeScript 类型检查通过；31 项 unittest 通过（12 项既有研究接入、18 项引擎/授权边界、1 项文档发现）。Rust cargo fmt --check 通过。测试使用合成数据，JWT 相关测试包含模拟服务，不是官方授权实测。
- Vite 生产构建通过：CSS 13.95 kB，主 JS 337.79 kB，延迟加载 3D JS 915.65 kB（gzip 243.16 kB）。Windows release 与 NSIS 构建通过；安装包 22,689,930 字节（约 21.64 MiB）。未执行安装器。
- 2026-10-28 对打包引擎执行 smoke：中文/空格数据目录、随机会话与来源校验、保存后重启回读、同目录第二写者拒绝、流取消、父管道关闭后退出均通过。此次单次引擎 ready 1.640 秒、重启 ready 1.734 秒；这不是桌面启动或长期性能基准。
- 对生产构建执行 13 项浏览器主流程检查：新建、实际本机保存、Unicode、流取消、作者缓冲隔离、保存 503 阻止离开、重试、回读、专注模式、1024 宽无横向溢出、平面切换、减效切换、未授权禁止短请求，全部通过。
- 追加 4 项浏览器检查通过：模拟 composition 期间不保存/不离开、compositionend 持久化、TXT 下载内容逐字匹配、真实 WEBGL_lose_context 注入后平面降级且草稿仍能打开。组合事件模拟不能代替 Windows 原生输入法验证。
- 回归过程中修复正常卸载 Canvas 被误判为图形故障的问题；事件监听改为随组件清理。补充测试的渲染等待曾放错位置，纠正脚本后重跑通过；未通过修改产品行为绕过断言。
- 主流程控制台 503 为故障注入；保留 Three.Clock 与 Starlette 测试客户端弃用警告。未将弃用提示或未覆盖的原生环境当作已解决。
- 沙箱 TEMP 权限错误通过项目 .cache/tmp 修正，NSIS 自动解压/执行错误通过校验官方工具并在获准环境构建解决。审批服务用量限制曾阻断工具运行，用户继续后完成，不遗留该阻断。
- artifacts/InkRealm-M0 包含安装包、便携双 EXE、说明和 SHA256.json；2026-10-28 重新校验三个交付文件哈希，便携引擎与 smoke 使用的打包引擎一致。安装包 SHA-256：8083D1E44B31F584847412B88ED460F616A7C4E1F1A2D9420859F3D20E1FE3D3。构建产物、数据库、日志与临时令牌均不纳入 Git。
- 文档/契约校验覆盖 3 份 Schema、3 份契约、4 项 Skill、2 个合成正例与 17 个拒绝用例；新增文档后的文件/链接数量以最终校验输出为准。Git 差异与敏感文件检查后按明确文件范围本地提交，不创建 tag，不 push。
- 用户明确选择本轮完成构建和浏览器检查：Windows 实际窗口、原生 IME、Tauri 关闭/导出/CSP、安装卸载、干净机启动与账户套餐资格仍待验。M0 不标整体验收通过，M1–M8、真实精修/长篇生成/检测/读者实验均未完成。

## 六项审核设计补齐（2026-10-27）

- 修改前 git status：main 干净，HEAD 77f9029；无需修改前备份 commit。范围为计划与专题文档，未改变运行代码、Skill 内容/catalog、Schema、测试或依赖。
- 总体计划升至 1.1，工作分解升至 0.7；新增 docs/16-plan-review-closure.md，以 AUD01–AUD06 追踪旧章门禁、Skill 实验/默认分离、作者偏好、草稿持久化、真实长稿评测和编号映射。
- 新增八项开发设计：IR-001e、005c、008c、023a/b/c、024a/b。新增 28 项验收定义：RC 4、SK 5、PF 6、DR 6、LG 5、TR 2；其中运行能力的 26 项均未执行。
- 实际执行 verify_design.py：3 份 Schema、3 份契约、4 项 Skill 路径/来源、2 个合成正例、17 个拒绝用例、24 份 Markdown 和 153 个本地链接通过。
- 实际执行 TR 文档结构检查：主需求 F01–F12、产品 UX01–UX08、8 条历史映射、6 个审核项、8 个新增工作项、28 个验收定义齐全；新任务定义不重复，主计划/补齐规格的显式锚点及跨文件引用存在。确认原产品 F 定义已迁移，当前生效文件中旧的循环启用表述已移除。
- Git diff 确认运行资产无变化，差异空白检查通过。草稿保存目标、真实长稿样本数与门槛是待测规格，不是已实现性能或模型成绩；未调用模型、检测或抓取，也未执行实际崩溃/断电实验。
- lint/typecheck/build：项目未提供对应应用命令，因此未执行。test：只改文档，Python unittest 未重跑；上述契约和文档检查为本轮实际运行结果。
- 本轮按文件范围审查并本地提交；实际 commit 以 Git 历史为准。不创建 tag，不 push。设计缺口可标已补齐，应用实现/验收不能因此标通过。

## 完整计划书与 3D 视觉规格（2026-10-27）

- 修改前执行 git status：main 干净，HEAD 2530aef；现有 HEAD 为回退点，不需要修改前备份 commit。只改文档，未更改源码、Schema、Skill 资产或依赖。
- 新增 PROJECT_PLAN.md，统一 16 部分内容、F01–F12 需求、M0–M8 交付、质量/检测/工程证据；新增 docs/15-visual-motion-spec.md，定义 11 个页面、资产、动效、性能目标和 V01–V12。
- 同步 README、工作分解、架构、桌面和历史路线说明，新增 IR-006p/IR-022a–e；保留既有专题。基础规划前移，视觉与输入/桌面原型一同验证。
- 技术资料补充：2026-10-27 核对 React Three Fiber 按需渲染、MDN 减少动态效果；Three.js 旧清理页面返回 404 后检索取得官方新路径。来源写入视觉规格，不将文档建议称为实测收益。
- 实际执行 verify_design.py：3 份 Schema、3 份契约、4 项 Skill 路径/来源、2 个合成正例、17 个拒绝用例、23 份 Markdown、118 个本地文件链接通过。
- 实际执行额外结构检查：16 个主计划目录锚点唯一且全部被目录引用；12 个需求、11 个页面、12 个视觉验收定义编号齐全；6 个新增任务均出现在工作分解表。两份新增文档代码围栏闭合，无 UTF-8 替换字符。这是文档结构检查，不代表执行 V01–V12。
- Git 差异与空白检查通过；只纳入本轮 9 份 Markdown 文件。换行配置提示 LF 将转换为 CRLF，不属于内容检查失败。
- lint/typecheck/build：项目未提供对应应用命令，因此未执行。test：已有 Python unittest 未重跑，本轮仅修改文档；数据契约检查已实际执行，不能代替运行应用测试。
- 未实现或验证桌面应用、3D 场景、模型订阅调用、真实精修、长篇生成、朱雀、读者试验或周任务。性能数字均为待测目标，资格与效果仍待真实验证。
- 差异审查后按范围暂存并本地提交；实际提交结果以 Git 历史为准，不创建 tag，不 push。

## 已有文章精修设计补充（2026-10-26）

- 开始时 main 干净，HEAD a61e942；无需修改前备份提交。
- 核对现有版本事务、小说 Skills、任务契约与桌面计划，新增已有文章精修独立流程；通用文章 Skill 保持“待编写”，未变更现有 catalog 或 Schema。
- 补体裁分流、原意与原件保护、锚定补丁、依赖组/部分接受、长文索引与覆盖、订阅恢复及 R01–R12 验收设计；IR-021a–d 纳入实施计划。
- 设计校验通过：3 份 Schema、3 份契约、4 项 Skill 关联、2 个合成正例、17 个拒绝用例、21 份 Markdown。新增跨文档链接后最终计数以本轮工具输出为准。Git 差异空白检查通过。
- 本轮只有文档变更，没有新增可运行精修代码；Python unittest 未重跑。lint/typecheck/build 未提供对应应用命令，因此未执行。
- 未执行 R01–R12、真实文章精修、读者盲评或检测；没有生成效果或检测分数结论。未启动模型调用、后台学习或外部上传。
- 差异检查后只提交本轮相关文档；提交以 Git 历史为准，未创建 tag 或 push。

## 桌面交付与优化复核（2026-10-26）

- 开始时 main 工作区干净，HEAD a50b297；无需修改前备份提交。
- 阅读现有产品、架构、订阅方案及实施顺序，核对 Tauri sidecar/Windows/权限、Electron 进程模型与 SQLite 在线备份的一手文档。
- 首发交付调整为 Windows 桌面，保留 Web 界面与本地 Python 引擎；补 M0 原型、M3 桌面测试包、整库恢复、后台退出策略和 D01–D08 验收设计；拆开盲评与检测依赖。
- verify_design.py：3 份 Schema、3 份契约、4 项 Skill 关联、2 个合成正例、17 个拒绝用例、20 份 Markdown、75 个本地链接通过；git diff --check 通过。
- 本轮仅修改设计文档。未重跑 Python unittest，因运行代码和其契约未变；上一轮 12 项通过的结果不作为桌面验证证据。
- lint/typecheck/build：项目未提供对应应用命令，因此未执行。未安装桌面工具链、创建工程、制作安装包或测量内存/性能；D01–D08 尚未执行。
- 未读取用户凭据或发起模型调用。按文件范围检查差异并本地提交；无 tag、无 push，实际提交结果以 Git 历史为准。

## 订阅用量接入设计补充（2026-10-26）

- 修改前 main 工作区干净，HEAD db67513；无需备份 commit，现有提交作为可回退点。
- 核对 OpenAI 官方 Sign in with ChatGPT 快速入门、适用范围、授权、账户、模型推理、预览限制、app-server、用量界面与错误恢复文档。官方功能可行性与 InkRealm/用户实际资格分开记录。
- 本机 codex-cli 0.142.5 的版本及帮助可读取，包含 app-server 子命令；命令同时报告全局临时别名目录权限警告。未启动 app-server、登录、读取凭据或执行推理，不能据此判定集成可用。
- 本轮只修改文档，新增订阅连接设计与 S01–S10 验收要求；这些新验收场景尚未实现或执行。
- verify_design.py：3 份 Schema、3 份契约、4 项 Skill 路径/来源、2 个合成正例、17 个拒绝用例、19 份 Markdown 和 67 个本地链接检查通过。
- unittest：原有 12 项研究接入测试通过；不覆盖 OAuth、订阅额度或实际模型行为。git diff --check 通过。
- lint/typecheck/build：项目未提供该验证命令，因此未执行。
- 未新建 OAuth 注册、未使用用户订阅推理用量、未购买/充值、未测试 credits 支出限制。没有将设计标记为已接通。
- 本轮检查差异并只暂存相关文档后创建本地提交；实际结果以 Git 历史为准。不创建 tag，不执行 push。

## 长篇记忆设计补充（2026-10-26）

- 开始时 main 工作区干净，HEAD 2c0bb8d；无需修改前备份提交。
- 本轮仅修改设计文档和任务/检查记录，未新增或修改运行代码。
- 新增百万字长篇记忆方案，覆盖事件差量、人物知识、情感经历、三时间轴、双向检索、预算、索引水位及旧章影响传播；补充 L01–L15 验收设计，尚未执行这些专项场景。
- 最小记忆存储、抽取、检索和草稿反查已前移到开发计划 M1–M3；M6 保留长篇规模扩展。
- 重新执行 verify_design.py：3 份 Schema、3 份契约、17 个拒绝用例、4 项 Skill 路径/来源关联、18 份 Markdown 与 61 个本地链接检查通过。
- 重新执行 unittest：原有 12 项抓取接口测试通过；这些测试不覆盖尚未实现的记忆系统。
- git diff --check 通过。lint/typecheck/build：项目未提供该验证命令，因此未执行。
- 未进行模型调用、真实百万字生成、长程召回评测或实际 token/费用测试。文档预算与复杂度比较均为设计示意，不是测量结果。

日期：2026-10-26。当前是设计文档、JSON 契约、研究接入骨架和校验工具，不是已运行的小说 Agent。

## 环境

初始目录为空。`git status --short --branch` 返回非 Git 仓库；未初始化仓库，不存在可分析的 Git diff 或可提交的仓库。未执行 commit、tag 或 push。

系统 Python 与应用捆绑 Python 均缺少 jsonschema。初次安装到沙箱临时目录因权限失败；随后通过工具授权，将 jsonschema 4.26.0 及依赖安装到 `D:\CodexTools\verification\inkrealm-design-check-20261026`，用于本轮校验，不加入项目运行依赖，也未修改系统 site-packages。

## 可复现检查

在项目目录的 PowerShell 中运行（前提是独立依赖目录仍存在）：

```powershell
$inkrealmCheckDeps = 'D:\CodexTools\verification\inkrealm-design-check-20261026'
python tools/verify_design.py --dependency-dir $inkrealmCheckDeps
```

如果依赖目录已清理，可以先执行：

```powershell
$inkrealmCheckDeps = 'D:\CodexTools\verification\inkrealm-design-check-20261026'
python -m pip install --target $inkrealmCheckDeps 'jsonschema==4.26.0'
```

校验脚本：[tools/verify_design.py](tools/verify_design.py)。校验仅读取项目文件；合成的检测用例只存在于脚本运行内存中，不代表真实检测，也不会写出假报告。

## 初始设计包结果（新增接入模块之前）

- JSON Schema 2020-12 元结构：2 份通过。
- 设计 JSON 示例：2 份通过；检测示例维持 not_run，无分数。
- 内存合成正例：2 个通过，用于确认有报告的结果和仅标签结果可区分。
- 异常用例：12 个均被拒绝，覆盖未运行假通过、失败有分数、缺报告/文本 hash、部分覆盖、分段冒充全篇、过期报告、显示取整冒充精确零、标签冒充分数、字段含义未确认、缺模型和缺预算。
- Markdown：10 份 UTF-8 文件无替换字符；21 个本地文件链接目标存在。
- 校验脚本 Python AST 语法解析：通过。
- 本轮共 15 个项目文件，包括 7 份主题设计、入口/任务/检查记录、2 份 Schema、2 份示例和 1 份检查工具。

这些结果只证明文件结构和数据约束，不证明来源内容真实、报告来自真实服务或小说质量。Schema 不能替代运行时鉴权、文件内容核对及读者实验。

## 未执行项目

- 应用 lint/typecheck/build：项目未提供该验证命令，因此未执行。
- 真实模型、搜索适配器及朱雀 API 调用：未执行，没有提交稿件或开通付费服务。
- 正文生成、读者盲评、连续长篇试写、检测为 0：未执行，效果未验证。
- 实际界面、中文输入法、数据库并发与故障恢复：仅有设计和验收要求，尚未实现。
- 网页外部链接可用性：依据本轮检索与打开记录，不宣称对所有来源做了端到端可用性测试。

## 每周作品研究接入验证（2026-10-26）

新增 `integrations/novel_source.py`、`tests/test_novel_source.py` 与研究设计文档；更新入口、架构、Skills、路线、任务和本记录。无新增运行依赖，使用 Python 标准库。

实际执行：

```powershell
python -B -m unittest discover -s tests -v
python -B tools/verify_design.py --dependency-dir 'D:\CodexTools\verification\inkrealm-design-check-20261026'
```

- unittest：12 项通过。覆盖首次导入、跨周复用、改稿/新增章、元数据及分析版本失效、跨来源/平台/书隔离、不完整目录不推断删除、目录异常、禁用分析、三种覆盖状态、缺章/多章/空交付、内容篡改/快照混用、上海时区及跨年 ISO 周。
- 原有两份 Schema、两份设计示例、两个合成正例和 12 个拒绝用例继续通过。
- 文件导航与 UTF-8 检查通过。更新后的确切链接计数以校验脚本输出为准。
- lint/typecheck/build：项目未提供该验证命令，因此未执行；unittest 不替代类型检查或构建。
- 未连接真实抓取器，未验证榜单解析、账号状态、平台全文可访问范围、调度启动、数据库恢复、模型分析或小说质量。
- 接口骨架中的 dataclass/Protocol 需要实际桥接实现和外部输入解析；纯函数测试不代表 HTTP 服务可调用。
- Git 检查仍返回非 Git 仓库；不初始化、不提交、不创建 tag、不 push。无可用 Git diff。

## Git 初始化验证（2026-10-26）

用户随后明确授权初始化，前述非 Git 状态是历史记录。已执行 `git init -b main`，本地提交使用现有 Git 身份配置，不修改全局配置。

- 纳入范围：设计文档、示例、Schema、接入源码、测试、校验工具和 `.gitignore`，共 19 个文件。
- 本轮重新运行 12 项 unittest，全部通过；设计契约及 29 个本地链接检查通过。
- `git check-ignore` 验证环境文件、私钥、依赖、构建产物、运行资料及 Python 缓存被忽略。
- 19 个文本文件的常见私钥/API Token/硬编码凭据特征扫描无命中；此检查不宣称覆盖所有秘密格式。
- lint/typecheck/build：项目未提供该验证命令，因此未执行。
- 初始仓库没有 HEAD，无法创建修改前备份 commit；首个提交保存当前经过检查的基线。
- 不配置远程仓库、不创建 tag、不执行 push；实际提交及工作区状态以 Git 命令结果为准。

## Skills 调研及开发实施计划验证（2026-10-26）

- 开始时 `git status --short --branch` 为干净 main，HEAD 为 403b9b3；无需修改前备份提交。
- 公开检索并核对 8 个候选项目，5 份固定 commit 下的源文件读取并计算 SHA-256；其余来源的网页/HEAD 核验范围在 research/skill-sources.json 单独说明。未安装第三方代码。
- 新增两份研究/实施文档、四份项目内 Skill、来源清单、候选注册表与 Schema；更新设计入口、关联路线和校验工具。
- 系统 Python 缺少 PyYAML；已将 PyYAML 6.0.3 安装到既有独立校验目录，未更改系统 site-packages 或应用依赖。
- 调用 skill-creator 的 quick_validate.py 校验逻辑：4 份 Skill 均通过，名称与注册表一致。格式校验不是模型行为评估。
- `python -B tools/verify_design.py --dependency-dir 'D:\CodexTools\verification\inkrealm-design-check-20261026'`：3 份 Schema、3 份契约文档、4 项路径/来源关联、2 个合成正例和 17 个拒绝用例通过；文档链接和 UTF-8 检查通过。
- `python -B -m unittest discover -s tests -v`：12 项通过。
- lint/typecheck/build：项目未提供该验证命令，因此未执行。Python 语法与 Git 差异空白检查另行执行。
- 未调用真实模型/朱雀，没有检测分数、盲评结果或平台通过结论；catalog 明确 candidate / not_implemented / not_run。

四份 Skill 的格式复核可在 PowerShell 执行（依赖独立目录和本机 skill-creator 路径）：

```powershell
@'
import importlib.util, json, pathlib, sys
sys.path.insert(0, r'D:\CodexTools\verification\inkrealm-design-check-20261026')
spec = importlib.util.spec_from_file_location('validator', r'C:\Users\Lenovo\.codex\skills\.system\skill-creator\scripts\quick_validate.py')
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)
for entry in json.loads(pathlib.Path('skills/catalog.json').read_text(encoding='utf-8'))['skills']:
    ok, message = validator.validate_skill(pathlib.Path(entry['path']).parent)
    print(entry['id'], message)
    if not ok:
        raise SystemExit(1)
'@ | python -X utf8 -B -
```
