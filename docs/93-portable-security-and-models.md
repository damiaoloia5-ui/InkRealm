# 便携交付、资料加密与模型扩展

更新：2026-11-01。承接 V2 / V3 联合验收与普通用户易用性改造。

## 用户要求与完成标准

- 下载并解压一个完整软件文件夹即可使用；用户数据集中在该文件夹。
- 作品、资料、历史记录、账户信息、备份不以明文保存；在软件内解锁查看。
- 优化排版、导航、空间层次与 3D 效果，同时保留低性能和减少动画选项。
- 扩大官方模型接入；明确区分普通 API 余额、订阅额度与赠送 API 额度，不能自动切换计费。

## 当前证据

- 开始前工作区干净，HEAD 为 2f5892a；现有工程图未索引本项目，使用源码检索。
- 账户信息经 Windows DPAPI 加密；作品、运行记录为普通 SQLite，正文及地图为独立文件。现状不满足完整加密要求。
- 引擎默认目录为 LocalAppData；桌面允许显式恢复目录。需统一应用数据与浏览器缓存位置。
- 当前接入为 ChatGPT 官方订阅授权和 DeepSeek API，后者有独立预算与禁止自动回退机制。
- 现有备份会复制数据库与正文原件，必须随存储方案一起处理。

## 顺序与验收清单

- [x] 检查 Git、保存路径、凭据保护、连接与预算入口。
- [x] 核对官方接入协议和套餐使用范围，记录原始资料。
- [x] 扩展模型目录、文本适配、连接页面和计费说明；模拟失败、取消、额度隔离测试。
- [x] 调整布局与 3D；完成浏览器流程及真实桌面首次启动检查，具体边界见下。
- [x] 完成便携目录、加密存储、解锁、资料浏览、备份与旧资料迁移。
- [x] 独立测试目录验证重启、移动目录、错误密码、损坏文件、事务回滚与进程强制结束；不等同物理断电测试。
- [x] 汇总代码和窗口验收证据；不自动创建 tag 或推送。

## 数据安全约束

不能直接改写作者的旧资料。迁移应写入新目录，验证数量和内容后再切换。密钥不得硬编码或明文与资料同存；需要明确忘记密码的后果。加密不能仅发生在退出时，数据库临时文件、正文临时文件、备份和网页缓存也须审计。操作系统交换文件及用户主动导出应单独说明，不能承诺操作系统层面的绝对无痕。

## 官方资料（核对日期见上）

- [ChatGPT 授权](https://learn.chatgpt.com/docs/auth)：订阅登录与 API key 的计费来源不同。
- [ChatGPT 订阅用户的 API credits](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)：须核对账户资格，不能等同于无限 API 使用。
- [Claude 认证与凭据使用规则](https://code.claude.com/docs/en/legal-and-compliance)：第三方应用应使用 API key 或受支持的云服务，不收集或转发 Claude.ai 订阅令牌。
- [Gemini API 计费](https://ai.google.dev/gemini-api/docs/billing)：按 API 项目和计费账户管理。
- [阿里云 Coding Plan FAQ](https://help.aliyun.com/en/model-studio/coding-plan-faq)：编程套餐与通用模型服务分开，不能默认用于小说软件后端。
- [千问兼容协议](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)：旧的北京通用域名仍受支持。
- [Kimi 开放平台](https://www.kimi.com/help/kimi-api/api-overview)：API 与会员产品分开管理。
- [智谱通用接口](https://docs.bigmodel.cn/cn/api/introduction)：标准 API、个人和团队套餐密钥分开。
- [MiniMax Messages 协议](https://platform.minimax.cn/docs/api-reference/text-anthropic-api)：通过原生内容块区分正文与思考，避免把思考标签当小说正文。
- [火山方舟官方使用示例](https://docs.volcengine.com/docs/vector-database-vikingdb/vector-database-multimodalauto-tagging-based-on-the-viking-d?lang=en)：北京 API 地址与账户密钥；部分方舟文档页抓取超时，保留此官方示例作为地址来源。
- [Grok 文本接口](https://docs.x.ai/developers/rest-api-reference/inference/chat-completions)：兼容文本流式通道。

## 验证边界

模拟协议测试不代表真实账户、模型质量或套餐扣费已验证。真实桌面已验证首次启动页面和 InPrivate 窗口；解锁后的资料柜、导出、模型选择和备份流程通过隔离浏览器连接本机合成书房验证，尚未宣称这些流程全部通过原生窗口验收。操作系统交换文件、崩溃转储及用户主动复制的文字不在应用文件加密保证内。

## 阶段记录

第一批模型接入已实现：保留 ChatGPT 套餐与 DeepSeek，增加 OpenAI API、Claude Messages、Gemini、千问、Kimi、智谱 GLM。全部使用固定官方域名；手动填写的模型明确标为待测试；拒绝自动重试、跨账户或计费回退。不同连接保持独立预算。

第二批增加 MiniMax、火山方舟（豆包）、Grok；合计十家服务商，另保留 ChatGPT 官方套餐登录。模型名单以账户读取结果或官方控制台填写值为准，不把模型列表等同于真实调用成功。未集成不允许第三方使用的会员令牌、Cookie 或网页逆向接口。

验证：45 项连接与文本协议测试通过；前端 lint、typecheck、build 通过。仍待真实窗口和真实账户验证。后续继续扩展服务商，不将第一批描述为覆盖所有模型。

加密依赖调查：Windows CPython 3.12 可使用 `sqlcipher3-wheels==0.5.7`（实测 SQLCipher 4.12.0 community）。这是社区维护的非官方 Windows wheel，须随包保留许可，并做构建、损坏及恢复测试；不将安装成功描述为安全审计通过。[包维护说明](https://pypi.org/project/sqlcipher3-wheels/) / [SQLCipher API](https://www.zetetic.net/sqlcipher/sqlcipher-api/) / [认证加密说明](https://cryptography.io/en/latest/hazmat/primitives/aead/)。

Windows 隔离进程最小复现：开启可选的 `cipher_memory_security` 全局内存分配器会在 `VirtualLock` 失败后递归退出（3221225725）；默认分配器同一加密读写通过。因此保留组件默认分配器和磁盘页加密，不承诺内存、系统交换文件或崩溃转储中的资料保密。

## 最终实现与验证记录

- 用户文件默认位置为便携程序旁的 `UserData/workspace`；桌面浏览器使用 `UserData/WebView` 和无痕模式，引擎临时目录为 `UserData/Temp`。程序拒绝浏览器直接下载正文。
- 资料库密码经 scrypt 派生包装密钥；随机资料密钥保护 SQLCipher 数据库，以及 AES-GCM 正文文件、登录信息、设置和资料柜文件。解锁文件仅保存公开参数与密文密钥。
- 旧版迁移只复制到新目录并检查，新旧资料不原地替换；恢复副本暂停自动任务与旧授权。完整文件夹复制保留加密连接信息，整库备份不包含登录凭据。
- 资料柜可预览文本和图像，支持键盘关闭与焦点返回；正文与版本继续在创作室查看。导出入口改为加密保存，资料柜宽度覆盖旧对话框样式。
- 创作室首次创建作品自动建立空资料库，不自动升级已有数据库。备份位置自动准备，窗口按日期列出已有备份，恢复后可直接打开副本。
- 单本书居中、响应式相机、封面与书脊分材质、纸页细节、阴影；保留减少动画和平面模式。移除当前 Three.js 已废弃的 PCFSoftShadowMap 设置。
- 完整后端：896 项通过（`.cache/portable-final-regression.log`）。末轮路径与界面修正后：29 项相关后端测试通过；前端 lint、typecheck、build 通过，12 项前端测试通过；Rust 测试通过。
- 打包引擎：10 组 V2/V3 联合流程通过（`.cache/secure-v23-final.log`）。迁移、密码错误、损坏密文及回滚由加密专项测试覆盖。
- 便携性：8 项检查通过，包括默认目录、重启解锁、移动至中文空格目录、导出回读、已确认保存后的进程强制结束、UTF-8/UTF-16 明文扫描（`.cache/portable-storage-smoke.log`）。未使用真实作品或真实密钥。
- 浏览器：十家服务商选择、缺少密钥时禁止连接、资料柜预览和 Escape、编辑页导出回读、1000 像素无横向溢出、备份校验恢复、新手一步建书通过。截图在 `output/playwright/portable-*.png`。开发热更新中出现一次 Hooks 刷新错误，完整重载后的上述流程无控制台错误；依赖内部 Three.Clock 弃用警告仍存在。
- 本次不调用真实模型，不确认任何套餐扣费结果；无签名、全新 Windows 环境与物理断电验证不在已完成证据中。

## 交付与复现

- 面向使用者：[便携版使用说明](94-portable-quickstart.md)。整个文件夹复制，密码自行设置；不要只复制 exe。
- `tools/package_portable.py` 生成全新软件目录与 ZIP，收集依赖许可、校验哈希，明确排除 UserData；不覆盖旧交付物。
- `tools/smoke_portable_storage.py` 使用合成数据测试打包引擎的搬迁和保存回读，测试数据不进入交付包。
- SQLCipher 原始许可另附于 `licenses/sqlcipher-4.12.0.txt`，来源为 [SQLCipher v4.12.0 LICENSE](https://github.com/sqlcipher/sqlcipher/blob/v4.12.0/LICENSE.md)。社区 wheel 身份和风险仍保留，不声称经过独立密码学审计。
