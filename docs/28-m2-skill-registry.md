# M2 Skill 注册表：IR-005a

2026-10-28。新增 `engine/skill_registry.py` 和只读 `engine/skill_cli.py`。本阶段实现指令资产读取与运行快照准备；现有 catalog 0.1.0 保持 candidate/not_implemented/not_run，不把静态检查升级为可执行或效果通过。

## 加载与快照

- 严格验证已有四份包的注册字段、版本、角色/阶段、工具权限、来源与路径。未知版本、额外字段、重复 JSON 字段、重复标识、路径/名称冲突直接拒绝。
- 只读取根目录内声明的 SKILL.md；拒绝绝对路径、跨目录引用、符号链接和 Windows 目录联接。单包最多 128 KB，catalog 最多 256 KB；限制不是支持远程下载或执行包内脚本。
- 按 compatible_task_types 选择，检查必需字段存在；缺失或 null 不让模型补齐。同一阶段重复声明同一输出视为冲突，需调整注册表；不宣称能自动理解所有语义冲突。
- UTF-8 指令统一 LF，保存实际完整指令、版本、指令 SHA-256、规范化权限/输入输出契约 hash 及组合 bundle_hash。catalog 和研究来源另有 hash；Windows 换行变化不改变执行文本身份。
- `SkillContext` 固定输入、任务和所选包完整快照。最长 2 MB，超出拒绝，不截断必需资料。对象返回副本；原输入或元数据后续修改不影响快照。使用前重新读盘检查，指令或权限变化使旧 pin 失效。

## 权限与执行边界

`require_dispatch` 对所有现有候选包拒绝派发；`require_tool` 拒绝工具执行。文件中的文字不能启用网络、shell、上传或接受正文。当前没有工具执行器，也没有将参数声明误作权限沙箱。

后续 IR-005b 验证结构化结果并构造分层提示，IR-005c 实现实验授权、版本生命周期和逐调用预算；此后才将选定包接到模型适配器。候选快照可用于检查与设计，不能直接作为运行授权。素材中即使出现“启用工具”也只是输入数据；本阶段未进行模型级提示注入有效性实验。

指令文件在检查和后续使用间仍可能被同一 Windows 用户的恶意程序替换；快照固定与再次检查用于本应用版本一致性，不是对本机恶意用户的安全隔离证明。正式派发须只使用固定快照，并经过下一阶段的授权门禁。

## 本地检查

```powershell
.venv\Scripts\python.exe -m engine.skill_cli
.venv\Scripts\python.exe -m engine.skill_cli --task review
.venv\Scripts\python.exe -m engine.skill_cli --task scene_design --inputs .cache/scene-inputs.json
```

第三条需要作者准备符合所选包 required_inputs 的 JSON。输出包含完整上下文，可能含作者提供的正文，应保存在自己的运行资料目录；CLI 不自动写日志、上传或派发。

18 项专项检查覆盖实际四包、任务路由、路径越界、真实 Windows 目录联接、缺失/乱码/超大文件、未知版本/来源、重复字段/输出、改指令/改权限导致旧 pin 失效、不可变快照、工具拒绝和 CLI。均为本地合成工程验证，不代表文风、读者偏好或检测结果改善。
