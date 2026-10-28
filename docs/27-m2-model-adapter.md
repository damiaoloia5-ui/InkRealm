# M2 订阅文本适配器：IR-002a

2026-10-28。`engine/model_adapter.py` 提供不可变请求、订阅文本流与共享预算调用器；固定短测试已改用该链路。离线工程实现已接入，S03 真实账户验收仍待执行。当前没有开放任意文本 HTTP 生成端点；正式小说/文章工作流在后续接入。

## 输入与派发

`TextRequest.create` 只接受模型、文本消息数组、可选 instructions、store=false、stream=true。消息角色限 user/developer/assistant；不接受 system、工具、远程文件或通用 API 的温度/最大输出等字段。未知字段直接拒绝，不静默忽略。请求 JSON 规范化后冻结，模型、指令和全部消息一起计算 SHA-256；调用者后续修改原列表不会改变请求。

最多 256 条消息 / 2 MB 编码输入，超出拒绝，不自动截断上下文。输入 token 估算仍由调用者提供，当前探测固定为 128；不能把字节上限当作已知模型上下文容量。文本工具关闭是本阶段支持范围，不是宣称所有官方工具都不可用。

`ModelCall` 先预留本地预算，消费流时一次派发；固定官方 Responses 地址、禁止重定向、无隐式重试。账户/修订/模型由已有 UsagePolicy 在派发时再次核对。失败派发保留待处理记录；重复消费不关闭其他消费者的调用。

## 流、终态和记账

- 在解码前检查 SSE 字节上限：单事件 1 MB、总流 8 MB。支持 UTF-8 跨块、CRLF、多 data 行和注释；异常编码、超限、无分隔的残缺终态不当成功。
- 成功必须有 response.completed、相符的 status、响应 ID，并核对完整输出与已收到文本一致。工具输出、拒绝内容不能当作正文。服务端 incomplete 与 failed 分开；DONE 或 EOF 本身不表示完成。
- 默认本地时限 120 秒 / 30000 字符；固定短测试仍为 45 秒 / 2000 字符。到限保留已收到前缀，状态为未知结果。关闭客户端连接并不证明服务端立即停止或停止计费。
- 终态先持久化再发给界面。取消、消费者提前关闭、断流或超时记录 outcome_unknown，阻止后续请求直到显式确认；不重发、不退款、不把半稿拼成完整稿。
- 只保留非负整数 usage 字段，缺少保持 unknown。记录 HTTP 状态、响应/HTTP 请求 ID、受限机器错误码/参数和 body_shape；不向界面或调用账本复制提供商原始消息、凭据或任意响应体。
- 资格、权限和额度错误暂停本地预算；暂不可用保留凭据并暂停，当前要求用户检查后重新决定，不实现自动退避重试。禁止 API 或其他账户自动回退。

协议依据：[模型与推理](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)、[预览限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)、[错误与恢复](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)。工程实现不代表任何账户已获资格或实际扣费来源已确认。

## 验证与边界

`tests/test_model_adapter.py` 用 httpx 离线传输覆盖真实适配代码的分块、终态、用量、超限、错误、取消与无重试行为；连接测试覆盖 HTTP 探测记账和断流记录重启后仍阻止再次派发。没有访问真实模型或上传小说。

正文前缀当前由消费者接收，探测页面可显示；尚未写入正式 CandidateVersion/Run 或崩溃检查点。记账中断恢复成功不等于 S07 的完整工作流结果恢复验收。后续 IR-005 加载 Skill，M3 工作流接入正式版本存储；API Key 及其他厂商为独立后续路线。

本阶段未更改前端布局、数据库 schema 或依赖。原生桌面 UI、真实订阅小段生成、百万字语义连续性、读者评价和检测报告均不是本次离线测试的结论。
