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
- [ ] 核对官方接入协议和套餐使用范围，记录原始资料。
- [ ] 扩展模型目录、文本适配、连接页面和计费说明；模拟失败、取消、额度隔离测试。
- [ ] 调整布局与 3D；代码检查后做真实窗口验收。
- [ ] 完成便携目录、加密存储、解锁、资料浏览、备份与旧资料迁移。
- [ ] 打包独立测试文件夹，验证重启、移动目录、错误密码、损坏文件和断电式中断。
- [ ] 汇总代码和桌面验收证据，提交稳定阶段；不自动创建 tag 或推送。

## 数据安全约束

不能直接改写作者的旧资料。迁移应写入新目录，验证数量和内容后再切换。密钥不得硬编码或明文与资料同存；需要明确忘记密码的后果。加密不能仅发生在退出时，数据库临时文件、正文临时文件、备份和网页缓存也须审计。操作系统交换文件及用户主动导出应单独说明，不能承诺操作系统层面的绝对无痕。

## 官方资料（核对日期见上）

- [ChatGPT 授权](https://learn.chatgpt.com/docs/auth)：订阅登录与 API key 的计费来源不同。
- [ChatGPT 订阅用户的 API credits](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)：须核对账户资格，不能等同于无限 API 使用。
- [Claude 认证与凭据使用规则](https://code.claude.com/docs/en/legal-and-compliance)：第三方应用应使用 API key 或受支持的云服务，不收集或转发 Claude.ai 订阅令牌。
- [Gemini API 计费](https://ai.google.dev/gemini-api/docs/billing)：按 API 项目和计费账户管理。
- [阿里云 Coding Plan FAQ](https://help.aliyun.com/en/model-studio/coding-plan-faq)：编程套餐与通用模型服务分开，不能默认用于小说软件后端。

## 验证边界

旧阶段通过的测试不代表本轮新增项完成。模拟协议测试不代表真实账户、模型质量或套餐扣费已验证。此清单中的未勾选项仍待开发和验收。

## 阶段记录

第一批模型接入已实现：保留 ChatGPT 套餐与 DeepSeek，增加 OpenAI API、Claude Messages、Gemini、千问、Kimi、智谱 GLM。全部使用固定官方域名；手动填写的模型明确标为待测试；拒绝自动重试、跨账户或计费回退。不同连接保持独立预算。

验证：45 项连接与文本协议测试通过；前端 lint、typecheck、build 通过。仍待真实窗口和真实账户验证。后续继续扩展服务商，不将第一批描述为覆盖所有模型。

加密依赖调查：Windows CPython 3.12 可使用 `sqlcipher3-wheels==0.5.7`（实测 SQLCipher 4.12.0 community）。这是社区维护的非官方 Windows wheel，须随包保留许可，并做构建、损坏及恢复测试；不将安装成功描述为安全审计通过。[包维护说明](https://pypi.org/project/sqlcipher3-wheels/) / [SQLCipher API](https://www.zetetic.net/sqlcipher/sqlcipher-api/) / [认证加密说明](https://cryptography.io/en/latest/hazmat/primitives/aead/)。
