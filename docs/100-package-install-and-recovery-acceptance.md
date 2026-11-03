# 安装、卸载与便携恢复验收

日期：2026-11-03。应用源码基准：`b9f5682`，版本号仍为 `0.3.0`。本轮新增验收脚本和记录，没有修改应用行为或数据库格式，没有发布线上版本。

## 本轮结果

- `npm run desktop:build` 成功：重新构建无测试公钥的引擎、更新助手、桌面和 NSIS 安装包；包含 typecheck 和前端 build。
- lint 和 15 项前端测试通过。后端源码未修改，没有重复上一阶段的 1018 项全量测试。
- 新引擎的 `smoke_engine.py` 14 项、`smoke_v23.py` 10 项和 `smoke_portable_storage.py` 8 项通过，覆盖重启、备份、V2/V3 资料、中文目录搬迁、错误密码和确认保存后强杀恢复。
- 便携 ZIP 的 CRC、完整文件集合及 654 个文件的 SHA256 全部核对一致；没有 UserData。通过 PyInstaller 归档目录确认引擎和更新助手均未嵌入 `update-trust.json`，不会信任测试发布服务。
- `tests.test_portable_update` 与 `tests.test_cloud_releases` 共 14 项通过，3.857 秒。首次命令误写不存在的 `tests.test_update_protocol` 导致加载错误，修正入口后重跑通过；未改测试断言或应用代码。
- `smoke_signed_update.py` 7 个合成进程场景通过：真实 Windows 助手替换程序、启动、主程序文件占用时等待退出后回滚，以及五个中断点恢复，测试 UserData 不变。该工具的临时测试密钥没有进入交付包。

## 安装演练范围

本机没有 `WindowsSandbox.exe`，没有启用系统虚拟化功能或要求系统重启。为避免安装器操作真实产品的注册表和快捷方式，新增 `tools/smoke_nsis_install.py`：

1. 从本次构建的 NSIS 脚本复制测试脚本，只替换厂商名、产品名、Bundle ID 和安装器输出文件名四个定义。
2. 使用随机的唯一测试身份；安装逻辑、当前用户安装方式、资源、程序字节均保持一致。安装到新的 `.cache/nsis-acceptance-<编号>/installed`，不创建快捷方式。
3. 安装后主程序与引擎哈希分别与新构建一致。实际打开该程序，首次建立合成加密书房，窗口显示“已就绪，可以写作”，默认资料路径位于安装文件夹的 `UserData/workspace`。
4. 关闭桌面后通过本机引擎写入合成正文和资料柜文件，再进行同版本重装。逐文件比较全部 UserData，完全一致。
5. 退出程序后卸载测试产品；程序文件消失，全部 219 个 UserData 文件的路径和哈希保持一致。安装登记已移除，仅清理该唯一测试身份留下的安装路径注册表叶节点。
6. 复制保留的 UserData 到新便携副本；原密码解锁、正文和资料柜文件逐字回读一致。扫描未发现合成正文的 UTF-8/UTF-16 明文或合成密码。真实桌面再次解锁并打开“安装与恢复合成作品”，窗口中显示完整原文。

演练前后，HKCU/HKLM 中真实 InkRealm 的安装登记与厂商产品键均不存在，未使用真实产品身份执行卸载。测试脚本在调用静默 NSIS 前拒绝仍被运行进程占用的程序，避免 NSIS 自动强制关闭测试窗口；已用正在运行的恢复副本验证此保护。

这是本机隔离身份演练，**不是原始品牌安装器的完整端到端验收，也不是干净 Windows 虚拟机验收**。本机已有 WebView2，未覆盖缺失运行环境时的自动安装、系统权限差异或第三方防护软件。安装版按现有设计不使用便携自动更新；本轮没有改变此限制。同版本重装不能代替跨版本迁移验证。

## 构建产物

新的完整便携包：`artifacts/InkRealm-0.3.0-20261103-b9f5682/InkRealm-portable.zip`。

- 大小：53,849,257 字节。
- SHA256：`045871eaaf01376fd96790125a961448855fec80f0b7224e9f9f3c6cf82c226d`。
- 包中包含主程序、引擎、更新助手、简短使用说明和许可清单。
- 原 `20261102` 包保留。新包未上传，未做 Windows 发行者签名，自动更新正式服务仍未开放。

原始 NSIS 构建：`src-tauri/target/release/bundle/nsis/InkRealm_0.3.0_x64-setup.exe`，SHA256：`7c000da7beb5e0083b8887af6a92ef0e82f78d4a0a1944284f1b1cffdfb64590`。独立身份测试安装器与这个原始安装器不是同一个文件；相同载荷验证不能替代两者差异说明。

## 复现

先从明确提交运行 `npm run desktop:build`。在 Windows 上运行：

```text
.venv\Scripts\python.exe tools\smoke_nsis_install.py prepare
```

脚本要求已有 WebView2，缺失时停止，避免隔离测试额外安装系统运行环境；也拒绝非当前用户安装模式。保存返回的测试目录，在其 `installed/inkrealm.exe` 中建立仅用于测试的加密书房并保存合成内容，关闭程序和引擎，然后运行：

```text
.venv\Scripts\python.exe tools\smoke_nsis_install.py finish <返回的测试目录>
```

只允许新建的自有验收目录，不要替换成用户安装目录。脚本保留合成 UserData 和验收报告，不递归删除资料。报告 `acceptance.json` 仅记录公共文件摘要、身份和检查结果；真实窗口证据单独记录，不由脚本自动宣称。

本机日志和夹具均在忽略目录：

- `.cache/p7-release-build.log`、`p7-release-engine-smoke.log`、`p7-release-v23-smoke.log`、`p7-release-storage-smoke.log`。
- `.cache/p7-release-update-tests.log`、`p7-release-signed-update-smoke.log`。
- `.cache/nsis-acceptance-96f803d262654c53a704830e1755668b/acceptance.json`。
- `.cache/p7-installed-recovery.json`、`.cache/signed-update-smoke-e1463afba9714763a4a7053680e04755/report.json`。

## 仍未验收

P7 总项继续保留未完成：干净系统和原始品牌安装器试装、数小时连续负载、多设备表现、真实模型账户/套餐及真实云端服务仍无本轮证据。本轮没有进行新的长期内存采样，也没有消费模型额度。不能把本机打包成功、同版本重装或模拟更新称为正式上线通过。
