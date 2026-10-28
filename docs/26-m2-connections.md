# M2 连接与本地预算：IR-002c

2026-10-28。正式连接管理已接入现有原型 HTTP/设置页；小说编辑仍使用 M0 草稿库。真实 OAuth 资格、套餐扣费归属和正式正文生成尚未验收。

## 连接运行目录

引擎数据目录下新增 `connection-runtime/connections.dpapi` 和 `connections.lock`。账户注册、令牌和本地预算放在独立运行文件中；不存入小说数据库、浏览器 localStorage、Git 或正文导出。现有设备 host ID 传入连接管理，后续从运行文件复用。

Windows DPAPI 使用当前 Windows 用户保护整个记录，写临时文件前已完成加密；同目录 fsync 后原子替换。使用线程锁与进程文件锁序列化变更。非 Windows 或无法保护时连接不可用，不回退明文；凭据损坏不阻止本机草稿编辑与保存。加密不是对已控制当前 Windows 用户的恶意程序的隔离保证。

原型会话以前只在内存里，不自动读取或导入其他客户端的 Token/Cookie。本实现不需要 API Key，也不把会员失败切换为 API 请求。

## 账户与续期

- 新账户完成现有 PKCE/state/nonce/JWKS/issuer/audience 身份校验后才写入并选中。不同注册分别保留 client ID 和 subject；重复注册不暗中覆盖已有连接。返回旧账户继续使用其注册 ID，注销后仍保留该映射。
- 切换账户清空模型目录并递增连接修订；已预留/派发/结果未知请求未处理时不允许切换。界面同步清除旧模型、旧测试输出和费用确认。
- 查询模型时检查有效期，临近过期则串行续期，访问/续期令牌与范围一起原子替换。先持久化 `refresh_unknown`，所以轮换响应丢失或写盘中断后不会盲目复用旧令牌。当前采用保守暂停并重新授权，没有自动续期重试队列。
- 终态失效清除不可用令牌并保留注册；临时错误或响应不确定保留受保护的凭据但暂停使用。远端续期产生的新令牌若未能落盘，本应用无法恢复它，不宣称“无损续期”。
- 断开账户先阻止新请求，再按官方发现文档的撤销端点尝试一次撤销，最后清除本地令牌。失败/中断明确显示远端未确认。刷新结果未知时，即使旧令牌撤销返回成功，也不把它作为整个新会话已经撤销的证明。

协议于本日核对：[注册与登录](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)、[账户与会话](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)、[令牌字段](https://developers.openai.com/siwc/token-sharing-open-source/token-reference)、[错误处理](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)。实际客户端、账户、工作区和地区资格仍需实测；文档存在不等于此账户已开通。

## 本地预算

`UsagePolicy` 共享同一运行文件，在派发前检查账户/修订、授权、模型目录、预算与并发。只接受显式订阅模式；严格仅套餐模式当前一律暂停，因为没有已验证的服务端 credits 禁用控制。

界面可建立 1–1000 次的本轮调用预算，输入估算额度当前固定 10000 token；新预算需再次明确点击创建。每次固定短测试预留 128 个估算输入 token、最多读取 2000 字符/45 秒。它们是本地控制，不是服务端输出硬上限，也不代表官方余额；停止读取不能证明服务端立即停止消耗。

调用在取得访问令牌前持久化为 dispatched，同一个预留只能派发一次。并发默认为每连接 1；所有角色以后须通过此协调器。预留取消可以释放本地计数，已经派发的取消/失败/未知调用保留计数。实际输入 token 高于估算会修正预算，超出时暂停后续请求。服务未返回 usage/费用/实际套餐或 credits 归属时保持 unknown/空值，不补零。

进程退出留下的预留或派发记录阻止继续调用，界面提供“确认中断用量未知，不重发”。它只解锁后续人工决定，不退款、不重发旧请求、不拼接半稿。研究优先级调度与正式小说 Run/检查点将在后续工作流接入。

## 接口与检查

现有 `/connection` 返回脱敏账户列表和本地预算；新增 `/connection/select`、`/connection/budget`、`/connection/resolve-interrupted`。`/connection/login` 可显式添加账户；固定短测试也必须经过预算预留与记账。只绑定本机回环、Origin 和引擎会话的已有 HTTP 边界不变。

```powershell
$env:TEMP = 'D:\AIProjects\InkRealm\.cache\tmp'
$env:TMP = $env:TEMP
.venv\Scripts\python.exe -m unittest discover -s tests -p test_connections.py -v
npm test
npm run lint
npm run build
npm run engine:build
.venv\Scripts\python.exe tools/smoke_engine.py
```

29 项专项测试包含合成 DPAPI 往返/损坏拒绝、两个进程的真实文件锁、两管理器串行刷新、错身份/重复注册、刷新故障、原子文件替换失败、注销不确定性、严格模式、共享预留/幂等/不可重复派发、实际用量超出和 HTTP 终态记账。这里的 provider/JWT/HTTP 使用离线夹具；DPAPI/文件锁成功不代表 OAuth 网络成功。

浏览器 `browser_smoke.js` 的 13 项主流程通过；`browser_connections.js` 在本机页面模拟账户响应，7 组检查覆盖确认与预算门禁、严格模式、未知请求处理、换账户失效和 1024 布局。它不点击官方登录、不调用真实模型。截图在被忽略的 `output/playwright/`。浏览器工具的下载取消问题仍按 [视觉阶段记录](25-m1-visual-foundation.md) 保留。

## 边界与下一项

本次不是完整 M2 交付。当前仅固定短测试使用连接管理；首个完整生成适配器、正式 Run 结果存储、错误分类、Skill 加载和小说工作流下一步按 IR-002a/005 顺序推进。API Key 和其他厂商仍是后续独立路线，没有后台启用。

连接运行文件为 v1，最多 8 MB / 10000 条调用记录，超出会拒绝扩写；归档、跨设备凭据迁移、远端撤销重试队列尚未实现。DPAPI 不应复制到其他 Windows 用户后期待可解密；小说备份与凭据恢复须分开处理。未进行物理断电、真实原生窗口和真实订阅额度验证。
