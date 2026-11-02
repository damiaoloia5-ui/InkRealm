# 模型适配与验证记录

日期：2026-11-02；对应加固计划 P6。能力表是接口规则，不是模型写作水平排行榜，也不代表账户一定有权限使用该模型。

## 实现策略

- `engine/model_capabilities.py` 按服务商和完整模型名匹配，不用名字前缀猜测。每条记录包含端点、上下文/输出上限、格式、推理参数、核查日期和真实调用状态。
- 已核查的 OpenAI、Gemini 模型使用 Chat Completions 的 `response_format`；Claude 使用 Messages 的 `output_config.format`。仅转换封闭、有限的公共 JSON Schema 子集；开放字典、递归等无法可靠转换时保留原提示词路径。
- 必填字段、枚举、数组和对象结构进入原生约束；完整的业务约束仍保留在应用提示词及本地校验中。拒答、截断、空输出和证据不匹配不能因为使用原生格式而变成成功，也不自动重试。
- 格式参数、版本和输出上限纳入实际请求指纹。所有 Skill 准备入口使用同一输入估算，包含原生格式增加的输入；超过任务预算或已核查的模型窗口时在派发前拒绝，不截断证据。
- 继续采用 UTF-8 字节上界估算，未将字符数伪装成精确 token 数；不为计数额外上传资料。已核查窗口约束先执行，未知模型保留现有保守上限。精确计费只能以供应商返回和官方账单为准。
- 推理参数值按模型核查，未知值拒绝。当前产品的普通任务保持服务商默认；DeepSeek 保留已实现的 `none`。不自动增加思考强度、输出上限或改走收费账户。
- 连接状态可查询 `model_capabilities`；执行回执保留所选适配参数。通用 API、ChatGPT 套餐授权和编程套餐的既有隔离规则不变。

## 核查来源与范围

| 来源 | 本轮采用的信息 |
| --- | --- |
| [OpenAI 结构化输出](https://developers.openai.com/api/docs/guides/structured-outputs) | Chat 格式字段、封闭对象与必填约束，拒答/截断仍需处理 |
| [GPT-4.1](https://developers.openai.com/api/docs/models/gpt-4.1) | 1,047,576 上下文、32,768 输出；官方页面已标记弃用，保留存量适配，不作为默认推荐 |
| [GPT-5.1](https://developers.openai.com/api/docs/models/gpt-5.1) | 400,000 上下文、128,000 输出，none/low/medium/high；页面已标记弃用，不作为默认推荐 |
| [Claude 结构化输出](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) | Messages 格式、schema 限制、流式兼容 |
| [Claude 模型目录](https://platform.claude.com/docs/en/models/overview) | Fable 5.1、Opus/Sonnet/Haiku 5.5 的模型名与容量；本地取 1,000,000 作为保守窗口 |
| [Gemini OpenAI 兼容接口](https://ai.google.dev/gemini-api/docs/openai) | 兼容端点、结构化输出与按模型区分的思考参数 |
| [Gemini 2.5 Flash](https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash) | 1,048,576 输入、65,536 输出 |
| [Gemini 3.8 Flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash) | 相同容量；支持 low/medium/high，不支持 minimal |
| [DeepSeek Responses](https://api-docs.deepseek.com/guides/responses_api/) | 保留现有独立 Responses 路径，未把 Chat 的 JSON 参数强塞进 Responses |

其他已接入服务商继续使用原有基础协议及本地结果校验；未查证的型号明确记录为未核查，不擅自开启高级参数。供应商文档是可变化的外部约定，发布前需复核。

## 统一评估办法

固定合成样本沿用仓库的书名简介、大纲、拆书、场景与人物声音测试资料，禁止上传真实小说来代替测试。离线协议验证与真实写作效果必须分别记录。

| 任务 | 必查内容 | 对应回归入口 |
| --- | --- | --- |
| 书名 | 明确矛盾、情绪依据、具体数字拦截 | `test_book_copy` |
| 简介 | 题材写法、人称、引用依据，不能强制全部书套同一模板 | 同上 |
| 大纲与细纲 | 层次结构、章节关联、作者采用后才进入正式规划 | `test_plans`、`test_workshop_planning` |
| 原作拆解 | 原文坐标、原句、覆盖范围、缺失证据不编造 | `test_source_outlines`、研究相关测试 |
| 人物与正文 | 人物权限、连续性、固定来源、取消恢复、不得自动接受 | `test_scene_runner`、`test_scene_voice`、`test_skill_execution` |
| 协议与费用 | 完整终态、异常后保留片段、用量未知保护、禁止重发 | `test_api_providers`、`test_model_capabilities`、`test_connections` |

真实模型对比时，每个型号使用相同样本、输出上限与已确认预算，记录：完整率、结构通过率、人工文学判断、首字/总耗时、供应商实际输入输出用量、账单费用（未知则记未知）。本轮只完成模拟协议和本地业务回归，没有填写虚构的真实模型成绩或费用。
