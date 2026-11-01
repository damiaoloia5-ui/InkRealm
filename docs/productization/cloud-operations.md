# 云服务开发与运维入口

本服务独立于桌面本地引擎。当前提供加密数据保存、账号验证/重置、动态验证码、角色检查、后台基础页面、加密备份和独立邮件任务。发送器已经实现，但未配置真实邮件供应商，不能承诺邮件已送达。

## 桌面账号与邮件

发行环境设置 `INKREALM_ACCOUNT_ORIGIN` 为确定的官方 HTTPS 源。默认不配置，软件显示服务尚未开放并继续本地写作；只有合成本机联调可设置 `INKREALM_ACCOUNT_TEST=1` 使用回环 HTTP。云端登录信息由本地引擎加密保存，不能通过网页随意更换服务地址。

邮件配置 `INKREALM_SMTP_HOST`、`INKREALM_SMTP_USERNAME`、`INKREALM_SMTP_PASSWORD`、`INKREALM_SMTP_SENDER`，可选 `INKREALM_SMTP_PORT`（默认 465）。凭据由部署环境注入，不写入项目文件。定期执行 `python -m cloud send-mail`，每批最多 20 封，使用证书校验的 SMTP SSL。发送中断或结果不确定的任务不自动重试，用户可重新申请邮件；验证链接 30 分钟有效。真实供应商认证、送达率、退信及发信域名配置留给上线验收。

注销记录保存在服务数据目录 `erasures/` 中并加密，先持久化记录后清理账号。恢复工具复制最新删除记录并清除旧备份中的相应资料。数据库备份之外还须单独增量备份这份记录；灾难恢复时先恢复最新记录，禁止只把过期数据库复制回去开服。删除记录损坏会阻止启动，需要人工恢复完整副本。管理员账号必须先交接职责、撤下管理角色后才可注销。

## 配置

运行环境使用仓库 requirements.txt 中已固定的 Python 依赖。服务入口为 `python -m cloud serve`，默认只监听 127.0.0.1:14800，不自行开放公网。

必须明确设置四个环境变量：INKREALM_CLOUD_DATA（独立绝对数据目录）、INKREALM_CLOUD_KEY_FILE（32 字节随机密钥文件，放在数据目录外）、INKREALM_CLOUD_ENV（development/test/production）、INKREALM_CLOUD_ORIGIN（服务完整公开 origin）。生产必须 HTTPS；开发 HTTP 只允许本机地址。

密钥不在数据库、备份、日志或源码中保存；由部署者的秘密管理设施保管，另行备份。丢失密钥无法恢复数据库。不要复用桌面资料库密钥。环境标识保存在加密库内，测试/生产混用会被拒绝。此阶段不得直接公开部署，仍需完善邮件、删除任务、限流容量及外部验收。

## 管理账号

`python -m cloud bootstrap-admin` 在服务器终端交互询问邮箱和密码，创建首个系统管理员，输出仅一次的验证器绑定地址；终端不得录屏或把该地址抄入工单。初始化只允许在没有管理员时执行，不存在公开创建管理员接口。

后台入口 `/admin/`。登录密码正确后必须输入验证器代码才可操作管理接口；动态码被使用后不能重复使用。角色修改使旧会话失效。系统管理员不自动拥有发布程序和评审样例权限。后台可授予已验证账号角色，新管理员绑定验证器后才可执行对应操作。最后一个系统管理员不能被移除。

网页登录凭据仅留当前页面内存；服务端只保存随机凭据的哈希。密码校验采用 Argon2id。验证码采用 cryptography TOTP，保存上次成功计数，过期/重复验证码拒绝，失败限速记录单独提交，不能因业务事务回滚而清零。

参考：[密码派生](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/)、[动态验证码](https://cryptography.io/en/latest/hazmat/primitives/twofactor/)。实现使用本机已安装 cryptography 50.0.2 的实际接口；文档最新版本不是升级依赖的依据。

## 数据与备份

SQLCipher 数据库包括账号、会话、验证动作、待发送邮件、审计和业务文档。数据库页、回滚日志与备份保持加密，临时 SQL 数据在内存中处理。验证动作表只保存 token 哈希；为邮件发送保留的原始 token 仅在加密 outbox 内，消耗后移除。

`python -m cloud backup` 或有权限的后台按钮生成独立加密快照，检查数据库标识、环境与完整性。恢复 API 为 CloudStore.restore_copy，仅向不存在的新目录恢复，拒绝覆盖已有资料；恢复副本中的会话、验证链接和未发送邮件全部失效，避免恢复旧登录授权。

当前恢复演练验证数据库及凭据失效。后续 P5 涉及用户数据删除，必须额外实现删除台账与恢复后重新应用删除；在此之前，不能将当前恢复机制用于已承诺完成云端删除的数据。

## 已具备的验证入口

- `python -m unittest tests.test_cloud_identity tests.test_cloud_app tests.test_cloud_access`：加密、身份、MFA、权限、HTTP 边界。
- `python tools/smoke_cloud_service.py`：独立合成加密目录，真实本机 HTTP 启动、后台资源、登录/MFA、审计和备份，然后关闭服务。
- 数据库错误密钥测试会产生 SQLCipher HMAC 错误诊断，这是预期的拒绝解密，不代表测试失败。

尚未验证公网 TLS、真实邮箱、实际管理员验证器真机与生产并发。测试不会向用户或外部收件人发消息。
