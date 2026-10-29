# M4 检测报告只读导入预览

日期：2026-10-29。用户确认继续完成原 M0–M8 规划后再启动 V2。当前稳定起点 b3768ca；本阶段仅完成 IR-009a/016 的报告校验与预览基础，不是完整 M4。

## 行为

`engine/detection_evidence.py` 对外部 JSON 原件及人工指定字段映射做本地预览：保留 provider、endpoint、provider_version、原始指标值和映射确认来源；从实际字节计算报告哈希，从准确 UTF-8 文本计算源文本/提交文本哈希。CRLF 不自动转换，位置采用 Python Unicode code point。

只在原件、源稿、实际提交文本全部匹配且当前稿未变时进入 linked_preview。端点与映射由作者填写，service_verified 永远为 false，不伪装已向服务核验。字段映射不经作者确认时不能评定目标。

AI、疑似和人工指标分别处理。人工标签不能换算为零分，显示字符串 `0%` 不等于原始数值精确零；一个指标为零不覆盖另一个指标非零。百分制与概率制区分，异常范围和未知单位不判达标。

全文必须是一个覆盖全部原文的范围，且实际提交文本完全一致。单片段可绑定并报告覆盖，但不能宣称全文达标。多个片段先计算覆盖并集，暂保留 unlinked，提示逐份导入，避免任意拼接掩盖分段方式。多报告聚合留给后续实现，不把覆盖为 1 当作全文检测结果。

错误状态包括 unlinked、stale、unsupported；目标为 not_evaluated、indeterminate、met 或 not_met。met 仅表示按作者确认的字段含义，该准确版本的配置目标满足，不证明报告真实、文学质量或全书效果。

## 命令行

```powershell
.venv/Scripts/python.exe -m engine.detection_evidence --request request.json --source original.txt --submission submitted.txt --report report.json --current current.txt
```

五项输入都是本地文件。命令输出 JSON，不保存输入、不覆盖正文、不调用网络。输入不存在、重复 JSON 键、NaN/Infinity/数值溢出、范围非法或未知字段均报错。报告只支持 JSON；图片/PDF 可保留与转录的导入功能尚未接入。

请求采用预览契约 0.2.0，字段见 `ImportRequest`：document_version、source_hash、submission_hash、raw_report_hash、provider、endpoint、provider_version、scope、spans、preprocessing、metric、field_path、unit、interpretation、goal。`field_path` 为 JSON 对象的逐级键数组；不执行 JSON 中的命令。preprocessing 目前只有 none 可核验，unknown 不绑定。

旧 `schemas/detection-record.schema.json` 0.1.0 保留不动；新请求是预览输入，不能把旧报告改一个版本号就升级为已验证记录。持久证据的正式 0.2 契约与兼容迁移在下一阶段接入。

## 尚未完成

- 原件及映射持久保存、不可变回执和数据库归属验证。
- 从书库选定真实版本（本阶段 CLI document_version 只是外部标识，哈希绑定不证明书库归属）。
- 原件备份恢复、界面导入预览与作者确认、多指标整体目标及片段集合。
- 图像报告转录、真实检测服务连接与真实性验证。

当前不改数据库，不需迁移，不重新打包桌面程序。专项测试使用合成报告，不能作为真实服务已验收的证据。
