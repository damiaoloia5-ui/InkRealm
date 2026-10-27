# M0 桌面与书库原型

日期：2026-10-28（2026-10-27 开始实现）。对应 IR-020a / IR-022a 的首轮实现。软件版本 0.1.0 与总体计划版本 1.1 分开管理。

当前交付的是可构建的 Windows x64 原型：3D 书库、单章编辑、独立 SQLite 草稿库、固定流式演示，以及官方订阅连接探测入口。真实桌面操作和真实账户验证尚未完成，M0 不标整体验收通过。按用户本轮选择，只完成构建和浏览器检查。

## 可以使用的功能

- 新建作品与故事起点、搜索作品、立体/平面书库切换；书封、光影、翻开书本的过渡由 Three.js / GSAP 实现。未创建作品时的书封明确标注为陈列示意。
- 单章写作室、专注模式、手动/自动保存、重新打开回读、TXT 导出；保存失败时保留输入并阻止离开。输入法组合期间不提交正文。
- 每次成功保存形成不可覆盖的原型修订快照；乐观版本冲突返回 409，同内容重试不重复建版本。当前尚无修订历史 UI。
- 可取消的固定本地流式演示，候选区与手写正文隔离；不调用模型，不计作小说生成效果。
- Tauri 壳启动固定 Python 可执行引擎，随机回环端口与会话令牌，父进程管道关闭后退出；相同数据目录拒绝第二个写入进程。
- 官方订阅 OAuth 入口、PKCE/state/nonce、签名/签发者/受众验证、实际授权 scope 检查、模型列表与固定短请求。会话仅驻内存，退出后需重新授权；不自动切换付费 API。

## 启动交付件

构建成功后，交付目录为 `artifacts/InkRealm-M0/`：

- `InkRealm_0.1.0_x64-setup.exe`：Windows x64 NSIS 安装包。
- `portable/inkrealm.exe`：便携原型入口；同目录必须保留 `inkrealm-engine.exe`。
- `SHA256.json`：上述文件大小与 SHA-256。

只启动主程序。不要单独双击引擎；它等待桌面父进程的管道。运行机需要 WebView2；本机已有运行时，干净机器的自动安装路径尚未验证。当前包未做发布签名、安装/卸载与真实桌面验收。

原型数据默认位于 `%LOCALAPPDATA%\InkRealm\prototype-m0\prototype.sqlite3`，与未来正式书稿库分开。便携文件夹并不包含用户数据。测试使用 `.cache/browser-fixture` 或临时目录，不导入真实小说。正式迁移与备份恢复属于 M1，当前适合体验与测试草稿。

## 从源码构建

本轮环境：Node 24.16、npm 11.13、Python 3.12.13、Rust 1.96、MSVC、WebView2。依赖由 package-lock.json、requirements-lock.txt 与 Cargo.lock 固定。

在项目根目录 PowerShell 执行：

```powershell
npm ci
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
New-Item -ItemType Directory -Force .cache/tmp | Out-Null
$env:CARGO_HOME = Join-Path (Get-Location) '.cache/cargo'
$env:TEMP = Join-Path (Get-Location) '.cache/tmp'
$env:TMP = $env:TEMP
npm run desktop:build
```

开发桌面：`npm run desktop:dev`。只构建网页：`npm run build`。只构建引擎：`npm run engine:build`。

本轮沙箱中 NSIS 自动解压遇权限错误，启动 makensis 遇系统 DLL 重定位错误；核对 Tauri 官方源代码的 SHA-1 后，在项目缓存准备官方 NSIS 3.13 和 nsis_tauri_utils 0.5.3，沙箱外完成构建。未修改系统 DLL、未关闭安全软件、未提交工具缓存。这是本机构建环境处理，不代表安装器已在干净系统测试。

## 自动验证

```powershell
New-Item -ItemType Directory -Force .cache/tmp | Out-Null
$env:TEMP = Join-Path (Get-Location) '.cache/tmp'
$env:TMP = $env:TEMP
npm run lint
npm run typecheck
npm test
npm run build
cargo fmt --manifest-path src-tauri/Cargo.toml --check
.venv\Scripts\python.exe tools/smoke_engine.py
python tools/verify_design.py --dependency-dir D:\CodexTools\verification\inkrealm-design-check-20261026
```

最后一条使用此前独立安装的 jsonschema 4.26.0 校验依赖；不属于引擎运行依赖。该目录缺失时应在独立验证环境安装 jsonschema 后再运行，不能以缺依赖冒充检查通过。

浏览器检查使用生产构建和独立测试引擎。终端一启动合成测试数据服务（固定令牌仅供本机测试，不用来运行正式数据）：

```powershell
.venv\Scripts\python.exe -c "from pathlib import Path; import uvicorn; from engine.app import create_app; uvicorn.run(create_app(Path('.cache/browser-fixture'), 'fixture-session-browser-only', 49781), host='127.0.0.1', port=49781, access_log=False, log_level='warning')"
```

终端二：`npm run preview -- --port 1420 --strictPort`。Playwright CLI 打开全新页面后按顺序运行：

```powershell
npx --yes --package @playwright/cli playwright-cli -s=inkrealm open http://127.0.0.1:1420
npx --yes --package @playwright/cli playwright-cli -s=inkrealm run-code --filename tools/browser_smoke.js
npx --yes --package @playwright/cli playwright-cli -s=inkrealm run-code --filename tools/browser_extended.js
```

需有可用 Chrome/Playwright 浏览器；截图写入已忽略的 artifacts 目录。重复主脚本前刷新页面重新配对；每次创建独立合成作品。测试不点击官方登录，不上传正文。

## 验收边界

31 项 unittest 覆盖既有研究接入、存储冲突/回读、鉴权和文档发现；打包引擎 smoke 覆盖启动、HTTP、重启回读、拒绝第二写者、流取消和退出。浏览器覆盖编辑、保存故障、降级与导出。详细本轮结果见 [验证记录](../VERIFICATION.md)。

以下仍待执行：Windows 原生输入法、真实窗口关闭/崩溃恢复、Tauri CSP 与文件导出、安装/卸载、干净机无 Python 启动、桌面整体性能；真实账户资格、授权回调、套餐/credits 归属和推理取消费用。不能用浏览器组合事件模拟代替原生 IME 验收。

3D 场景采用按需渲染、延迟加载、减效和平面降级；生产构建 3D 分块约 916 kB（gzip 243 kB）。尚未测量桌面 FPS/显存和长时间稳定性。依赖仍有 Three.Clock 弃用警告，未造成本轮流程失败。

当前没有多章、正式稿接受、Skills 加载器、真实生成/精修、长期记忆、周抓取任务和 AI 检测集成。既有计划与四份候选 Skill 保留，不能将界面原型当作这些能力已完成。

## 后续推进

先补 M0 的原生桌面/账户证据，再进入 M1：作品—卷—章数据、编辑会话序号与恢复、正式稿版本、备份迁移。原型 SQLite 不直接冒充正式领域模型；M2/M3 才接入真实创作工作流和最小长期记忆。

## 本轮核对的官方资料

- [Sign in with ChatGPT：开源工具授权](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [官方模型与推理约束](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [身份校验与 JWKS](https://developers.openai.com/siwc/website)
- [Tauri sidecar](https://v2.tauri.app/develop/sidecar/)
- [Tauri NSIS 构建实现与工具校验值](https://github.com/tauri-apps/tauri/blob/dev/crates/tauri-bundler/src/bundle/windows/nsis/mod.rs)

这些资料用于实现接口边界，实际服务资格仍以账户验证为准。
