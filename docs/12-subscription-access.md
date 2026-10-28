# 订阅用量接入与模型连接设计

版本：0.1；核验日期：2026-10-26。状态：设计已编写，OAuth、模型适配器、额度调度及界面均未实现。未登录用户账号、读取已有令牌或执行推理请求。

2026-10-28 实施更新：[IR-002c 连接与本地预算](26-m2-connections.md) 已实现 Windows 加密存储、账户隔离、续期中断保护和固定短测试预算。上方状态为原设计编写时的历史记录；真实资格、实际用量归属和完整生成适配仍未验收。

## 1. 产品决定与当前可行性

InkRealm 将“使用已有模型订阅”作为优先连接方式，保留用户自行启用的 API Key 连接。身份认证、模型能力和扣费来源分别建模；不能从模型名字或 SDK 的 api_key 参数名推断实际扣费方式。

OpenAI 当前官方 Sign in with ChatGPT 文档允许符合条件的 Plus/Pro 用户授权应用使用套餐用量；身份登录和套餐推理权限是两件事。快速入门说明商业合作仍为有限试用、私有客户端存在资格限制；专项文档覆盖开源和本地托管应用，付费或远程托管应用需要另行申请。InkRealm 本地单作者形态据此优先评估，真实账户、工作区、地区和客户端资格仍须接入验证，不把“本地运行”当作自动获批，也不擅自公开仓库。[官方快速入门](https://developers.openai.com/siwc/quickstart)、[适用范围](https://developers.openai.com/siwc/token-sharing-open-source)。

| 连接方式 | InkRealm 的位置 | 当前决定 |
| --- | --- | --- |
| ChatGPT 官方 OAuth + Responses | 自己掌握写作工作流、记忆、工具执行和接受事务 | 首个订阅适配器优先路线，资格未验证 |
| 同一 OAuth 经 Codex app-server | 需要 Codex 本地工具和会话协议时使用 | 扩展路线，不是获取额外额度的途径 |
| 用户自己的 API Key | 单独选择的按量计费连接 | 可选；订阅失败不能自动启用 |
| 其他厂商订阅 | 每厂商独立 adapter 与资格核验 | 预留扩展，不因有月费会员就宣称支持 |

不依赖 ChatGPT 网页内部接口、浏览器 Cookie 或复制其他客户端的令牌。这里的 OAuth 是 InkRealm 自己的官方授权流程。订阅支持不等于所有网页版模型、工具、上下文和“深度研究”等功能均可调用。

## 2. 推荐接入结构

```mermaid
flowchart TD
    UI[作品工作台与连接设置] --> AUTH[本地连接管理与官方授权]
    UI --> FLOW[小说工作流]
    MEM[本地事实账本与正文版本] --> CTX[当前任务上下文]
    CTX --> FLOW
    FLOW --> GATE[连接权限与用量策略检查]
    AUTH --> GATE
    GATE --> SUB[ChatGPT 订阅适配器]
    GATE --> KEY[用户启用的 API 适配器]
    SUB --> RESP[官方 Responses 接口]
    SUB -. 可选 .-> CODEX[Codex app-server]
    CODEX --> RESP
    RESP --> CAND[候选正文与状态记录]
    CAND --> ACCEPT[作者接受事务]
    ACCEPT --> MEM
```

首版使用 Web 技术界面 + Python 本地服务，交付形态按后续 [13 桌面决策](13-desktop-delivery-review.md) 调整为 Windows 桌面优先，保留开发浏览器入口。界面只显示登录状态、模型及任务结果；OAuth 交换、续期和推理在受保护的本地服务中完成。官方已有 Python 调用示例，不必为订阅接入强制改为 Electron，也不必让写作模型获得终端权限。[模型与推理](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)。

直接 Responses 模式作为默认：现有 Skill、ContextManifest、增量事实库及审稿状态机仍由 InkRealm 管理。模型服务的对话记录不是小说事实来源；断线、换模型或更换连接后，可从本地版本与上下文重新开始一个有界任务。

## 3. 登录、凭据与注销

首个授权：系统浏览器 → 官方登录和授权 → 127.0.0.1 回调 → 本地交换并验证身份 → 检查实际授予的套餐权限 → 显示连接和可用模型。OAuth 使用 PKCE S256、一次性 state/nonce，并校验 ID token 签名、issuer、audience 和 nonce。

设备持久化不含个人信息的 host ID；注册返回的 client ID 按账户/工作区保存并复用。首次注册入口 dynamic_agent_client 不能当作已签发 client ID。回调端口可按规则变化，同一次授权的回调 URI 必须完全一致。实现时按官方注册契约处理，不能套用其他厂商 OAuth 参数。[注册说明](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)。

身份成功但缺少 chatgpt.tokens.use.direct 权限时，只显示“已登录，未授权套餐用量”，不能生成。官方 Cookbook 对授权和本地主进程集成已有示例，可作为实现参考，依赖版本在开发时锁定。[集成示例](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)。

项目安全设计：令牌保存于系统凭据存储或受保护的本地运行目录，业务数据库只留引用；不进入前端 localStorage、日志、Git、导出或模型上下文。本地服务限制回环地址、校验 Origin 和操作会话；未完成身份验证的新连接不替换正在使用的连接。

同一连接的刷新串行执行，原子保存新令牌；账户切换不能混用旧 client ID 与新令牌。注销先阻止新任务，再尝试撤销远端续期会话并清除本地令牌；撤销失败明确标记，保留用户小说。官方规定凭据保护、刷新和注销行为；这些属于接入运行时验收，当前没有执行。[账户与会话](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)。

## 4. 连接与调用契约

以下是待实现应用接口，不是声称 SDK 已有这些方法。

| 边界 | 方法 / 数据 | 责任 |
| --- | --- | --- |
| ConnectionManager | begin_auth、complete_auth、refresh、disconnect、get_status | 管理已选连接，不让模型触碰凭据 |
| ProviderAdapter | list_models、capabilities、generate、stream、estimate_tokens、normalize_usage、classify_error | 归一模型请求与响应，保留原始能力差异 |
| UsagePolicy | check_dispatch、reserve、reconcile、pause | 限制本应用调用，不伪装成厂商账单系统 |
| Run | connection_id、connection_revision、auth_mode、billing_route、model_id、request_id | 固定实际使用来源，结果缺失保持 unknown |

ConnectionProfile 最小字段：id、provider、transport、auth_mode、billing_route、credential_ref、account_label、workspace_ref、client_id、host_id_ref、eligibility_status、granted_capabilities、checked_at、adapter_version。账户与工作区标识保存在受控本地资料中，不随小说公开导出。

- auth_mode 区分 oauth_subscription、api_key、local；transport 区分 responses_http、codex_app_server 等。认证方式不等于传输协议。
- billing_route 区分 chatgpt_plan、api_metered、local、unknown；chatgpt_plan 内实际使用套餐还是 credits 另存 allocation，未返回则 unknown。
- eligibility_status 区分 unverified、eligible、ineligible；一次推理成功只证明当时该请求可用，不永久保证授权。
- capabilities 按提供商、接入路线、账户、模型和适配器版本缓存；切换账户立即失效。每项支持信息含来源与确认时间。
- role → model_profile → connection_id。写正文、规划、审稿可以复用同一连接；不能当成各自拥有独立套餐额度。
- token 用量、服务端报告费用、本地费用估算、额度状态分别记录。无报价不填 0；token 数不能直接换算“剩余会员百分比”。

## 5. ChatGPT 订阅请求专用限制

使用同一 OAuth 获取账户模型列表，保留服务返回的模型 ID 与顺序；不硬编码网页版套餐列表。推理走官方 POST /v1/responses，以完整终态确认成功；收到文字片段不等于成功。模型发现成功与生成成功分开记录。[模型与推理](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)。

当前预览路线要求 store=false、stream=true，HTTP 请求用 input 数组携带必要上下文；不使用 previous_response_id 或 conversation 延续云端全书历史。指令使用 instructions 或 developer 消息。temperature、max_output_tokens、background 等常规字段当前不支持；托管 file search 等工具也有限制。适配器采用允许字段表，未知能力拒绝或改用明确设计的替代步骤，不能把通用 API 请求原样转发。[预览限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)。

因此 InkRealm 的实施选择是：

1. 文风靠场景输入、样本和 Skill 调整；此路线不展示不可用的温度滑杆。
2. 长度要求放进写作任务；按场景生成，结合本地时间/字符预算和取消。max_output_tokens 不可用意味着没有该参数提供的服务端硬上限；断开也不能证明零额外消耗，界面须说明预算控制边界。
3. 本地事实检索完成后发送相关片段，继续执行 [11 长篇记忆设计](11-longform-memory.md)，不用托管文件搜索才能维持连续性。
4. 每周调度由本地 worker 执行，不依赖模型接口 background 字段。结构化抽取能力另测；不能保证所有模型均支持同一 Schema 模式。
5. 热点搜索使用已验证、单独授权的搜索连接，或已验证可用的模型搜索工具；模型套餐不自动覆盖外部搜索、检测或抓取成本。

若使用 Codex app-server，宿主通过子进程环境注入本应用授权令牌，按 initialize → thread/start → turn/start 消费事件；仅 completed 视为完成。刷新令牌后重启并恢复线程。其模型目录可能来自缓存，不能作为权限证明。当前本机 codex-cli 0.142.5 的帮助中存在 app-server，但没有启动/登录/推理实测；该检查不证明 InkRealm 已接通。[官方 app-server 集成](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server)。

## 6. 用量策略与连续写作

默认 connection_policy=subscription_preferred、api_fallback=disabled。这里的 preferred 指优先选择已授权订阅连接，订阅不可用时暂停；不是静默改用 API。用户已有 API Key 也不能覆盖这个约束。

“不买 API 用量”和“只使用月费内额度、不动 credits”分成两项。官方说明套餐请求可能使用套餐内用量或 credits，并提供 ChatGPT 用量管理入口。因此不能用“OAuth 登录”承诺零额外支出。[用量界面说明](https://developers.openai.com/siwc/ui-ux-guidelines)。

提供两个明确策略：

| 策略 | 应用行为 |
| --- | --- |
| 使用订阅连接 | 不切 API；显示使用套餐或 credits 的可能性，由官方设置管理限制 |
| 严格仅套餐内用量 | 只有厂商可验证的控制能阻止 credits 支出时才允许无人值守派发；否则显示该保证暂不支持，不用一个本地布尔值冒充服务端保障 |

本轮没有验证 credits 禁用开关或其可编程查询接口。开发时验证，失败时保留明确不支持状态；不自动购买、充值或调整用户官方限制。

所有小说任务共享同一连接的本地并发和预算协调器。初始并发 1；当前章正文优先于可延后的研究任务，已接近限额时保存检查点。既有两轮修订上限继续有效。可预留本应用调用次数/估算 token 给正文，但这不是在官方账户内锁定额度；其他应用也可能消耗共享额度。

官方会话文档说明 Plus 的五小时限额在使用套餐的应用间共享，Pro 不适用这一特定限额；不能据此推断 Pro 无所有限制。用量余额或重置时间没拿到可信证据时显示未知，并链接官方设置。[共享用量说明](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)。

## 7. 错误、暂停与恢复

| 情况 | 本地状态 / 动作 |
| --- | --- |
| 授权过期且可刷新 | 同连接串行刷新；不改变扣费来源 |
| 缺权限或会话撤销 | needs_input，显示需要重新授权；不循环弹登录 |
| subscription_sharing_user_not_eligible | needs_input，保留原因，不重复推理探测 |
| subscription_sharing_usage_limit_exceeded | paused_budget，reason=subscription_limit；保留已完成场景，提供管理用量入口 |
| 临时不可用 | 有界退避；响应可能丢失时 outcome_unknown，不无上限重生成 |
| 不支持的参数、模型或路由 | failed，诊断适配契约；禁止原样无限重试 |
| 流提前结束、取消或失败终态 | 候选 incomplete，不能接受为正式章节 |

这些错误的含义来自官方恢复说明；限额错误可能仅是该应用的限制，不足以断言套餐全部用完或推算重置时间。[错误与恢复](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)。

配额恢复后从本地阶段检查点继续下一项任务，重新核验授权、预算与 base_revision；若旧章已经修改，先重建上下文。未完成场景保留，重试另开候选，不把两个模型或两次调用的半稿直接拼接。没有官方重置时间时不进行高频探测；等待用户恢复或有上限的可配置复查。

每周研究先完成允许的本地导入、校验和去重，再等待模型预算。暂停不重抓已校验正文，不重复发布候选知识。调度绑定指定 connection_id，换账户必须重新核对资料发送范围。没有常驻本地服务或电脑处于关机时，任务按原计划书的补跑规则处理。

## 8. 实施与验收

IR-002c：连接档案、官方 OAuth、凭据存储、状态和用量策略；与第一家生成适配 IR-002a 同属 M2。先完成最小登录与模型查询，再接受限单场景推理，最后处理长期运行恢复。Codex app-server 是后续扩展，不阻塞直连接口。

以下 S01–S10 是验收设计，尚未执行：

| 编号 | 场景 | 必须观察到的结果 |
| --- | --- | --- |
| S01 | 只有身份授权，没有套餐权限 | 不能推理，不自动改用 API Key |
| S02 | 伪造 state、nonce、错误 client 或过期回调 | 拒绝连接，原连接不受影响 |
| S03 | 正确账户查询模型并执行小段虚构文本 | 记录真实连接、模型、请求 ID 和完整终态；登录成功不代替生成验收 |
| S04 | 订阅请求带通用 API 不支持字段 | 派发前拒绝；无静默忽略后宣称参数生效 |
| S05 | 限额、身份撤销、eligibility 失败 | 正确暂停，无 API 或账户自动轮换 |
| S06 | 两任务同时刷新，刷新时进程退出 | 无令牌竞争覆盖，凭据可恢复且不进入日志 |
| S07 | 中途断流/取消，随后重启 | 保留 incomplete 与用量未知信息；恢复不重复接受 |
| S08 | 切账户、断开连接或撤销远端失败 | 模型目录刷新，账户隔离，远端撤销不确定性可见 |
| S09 | 严格仅套餐内用量但缺少服务端控制证据 | 无人值守派发被阻止，不宣称零额外费用 |
| S10 | 周任务与写作争用；恢复前正文有新版本 | 写作优先、导入可复用，过期上下文重建 |

真实服务验证与离线模拟必须分别报告；先用短小虚构输入确认请求和计费路线，再测试中文场景质量。使用订阅不会自动改善正文质量，也不替代长篇一致性和检测证据评估。
