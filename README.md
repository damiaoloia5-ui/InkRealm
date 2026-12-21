# InkRealm · 墨境

> **中文长篇小说创作工作台**
> 不是替你写小说，而是陪你写好一部长篇小说 —— 从灵感、设定、大纲到正文，全流程陪伴。

[![React](https://img.shields.io/badge/React-19-61dafb)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.x-3178c6)](https://www.typescriptlang.org/)
[![Tauri](https://img.shields.io/badge/Tauri-2-ffc131)](https://tauri.app/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Python-009688)](https://fastapi.tiangolo.com/)
[![Three.js](https://img.shields.io/badge/Three.js-3D-000000)](https://threejs.org/)

## 项目简介

**InkRealm（墨境）** 是一款面向**中文长篇小说作者**的本地优先（local-first）创作工作台。它运行在 Windows 桌面端，以 **Tauri 2 + React + TypeScript + Vite** 构建界面与桌面壳层，以 **Python FastAPI** 作为本地创作引擎，数据存储于本地加密数据库（SQLCipher），让作者的作品与创作资料留在自己的电脑里。

墨境的核心目标，是解决长篇创作中最真实也最困难的几个问题：

- 设定越写越多，人物、地点、时间线互相矛盾
- 大纲与正文脱节，写到中后段不知道往哪走
- 卡文时想要的不是一个随机生成器，而是**贴合当前剧情与设定的候选**
- 网文平台审核要求（如去 AI 味、对话自然度）难以自查
- 长期创作中，作者反复修改的偏好难以被系统持续理解

墨境围绕「**设定 → 规划 → 正文 → 诊断 → 修订 → 记忆**」构建创作闭环，通过 Skill Registry、Story Memory、Planning Workspace 与 Author Acceptance Transaction 等机制，让 AI 参与创作但**最终决定权始终在作者手中**。

## 核心特性

### 创作资产与设定管理

- **写作规则**：统一沉淀世界观、文风与个人创作规范
- **书名与简介**：辅助构思与打磨作品标题、文案
- **分层书籍分析**：书籍 → 卷 → 章 → 场景的多层结构解析
- **剧情工坊（Plot Workshop）**：冲突、情节线、伏笔与节奏规划
- **世界观数据**：人物、地点、势力、物品、关系等结构化设定
- **地图与日历**：虚拟地理与时间线的可视化维护
- **素材交换**：素材的导入、整理与复用

### 创作引擎

- **Skill Registry / Runtime**：可扩展的技能注册与运行时调度
- **Story Memory**：故事长期记忆，记录并检索设定、人物与剧情事实
- **Planning Workspace**：方向 → 大纲 → 章节细纲的逐层规划
- **场景草稿生成**：结合当前上下文生成多份候选草稿
- **诊断与局部修订**：定位问题并保护关键段落（protected zones）不被误改
- **候选与作者采纳**：候选 → 作者审阅 → 采纳 / 修改的事务化流程
- **作者偏好记忆**：记录作者反复表达的偏好并用于后续候选
- **角色声线准备**：为不同人物准备差异化表达风格
- **写作回查**：正文完成后校验与设定、大纲的一致性
- **检测证据 Schema**：面向平台审核要求的检测证据结构与自查

### 本地优先与数据安全

- 全部数据默认存储在本地，使用 **SQLCipher** 加密数据库
- 本地 FastAPI 引擎与桌面前端进程内协作，数据不出本机（除作者显式配置的外部模型调用）
- 完整的错误处理、运行恢复、IME 输入与快照测试
- 可复现的引擎构建与桌面打包流程（`engine:build` / `desktop:build`）

### 沉浸式创作界面

- 11 个功能页面，覆盖书架、规划、写作、设定、图谱、资料等创作场景
- 基于 **Three.js / React Three Fiber + GSAP** 的「墨境」三维空间：以书本 / 纸张意象营造沉浸式创作氛围

## 技术栈

| 层级 | 选型 |
|---|---|
| 桌面壳层 | Tauri 2 |
| 前端 | React 19 + TypeScript + Vite |
| 状态 / 交互 | GSAP、lucide-react |
| 3D 场景 | Three.js、@react-three/fiber |
| 本地引擎 | Python 3 + FastAPI + Uvicorn |
| 数据层 | SQLCipher（sqlcipher3） |
| 认证 / 安全 | PyJWT、cryptography、Pillow |
| 打包 | PyInstaller + Tauri |
| 测试 | Python unittest、Node 原生测试、浏览器测试与基准 |
| 包管理 | npm（前端）+ uv/pip（引擎，见依赖清单） |

## 仓库结构

```text
.
├── src/                       # React 前端源码（11 个页面）
├── src-tauri/                 # Tauri 2 桌面壳层
├── engine/                    # Python FastAPI 本地创作引擎
│   ├── schemas/               # 数据与接口 Schema
│   └── ...                    # 引擎模块与修订机制
├── cloud/                     # 云端服务（配套能力）
├── admin/                     # 管理端
├── skills/
│   └── catalog.json           # 技能目录（10 个候选技能包）
├── schemas/                   # 契约与数据 Schema
├── docs/                      # 150+ 篇产品、架构、研究与验收文档
├── tests/                     # Python 测试（114 个测试文件）
├── tools/                     # 浏览器测试、基准与打包脚本
├── integrations/              # 外部资料与素材接入
├── licenses/                  # 第三方组件许可
├── examples/                  # 示例数据
├── package.json
└── requirements.txt
```

## 快速开始

> 环境要求：Node.js ≥ 20、Python 3（建议使用 `.venv` 虚拟环境）、Rust 工具链（Tauri 桌面构建需要）、Windows 桌面环境。

```bash
# 1. 安装前端依赖
npm install

# 2. 准备 Python 虚拟环境并安装引擎依赖
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 3. 构建本地引擎
npm run engine:build

# 4. 启动桌面开发模式（Tauri）
npm run desktop:dev

# 5. 仅启动 Web 前端开发服务器
npm run dev

# 6. 类型检查与 Lint
npm run typecheck
npm run lint

# 7. 运行测试
npm run test            # Python 引擎测试
npm run test:frontend   # 前端相关测试

# 8. 构建桌面安装包
npm run desktop:build
```

### 常用脚本一览

| 脚本 | 作用 |
|---|---|
| `npm run dev` | 启动 Vite 开发服务器（127.0.0.1） |
| `npm run desktop:dev` | 构建引擎并启动 Tauri 桌面开发 |
| `npm run desktop:build` | 构建引擎 + 更新程序 + 桌面安装包 |
| `npm run engine:build` | 构建 Python 引擎产物 |
| `npm run updater:build` | 构建更新程序 |
| `npm run typecheck` / `lint` / `build` | 类型检查 / Lint / 前端构建 |
| `npm run test` | 运行 Python 引擎测试 |
| `npm run test:frontend` | 运行前端与工具链测试 |
| `npm run preview` | 预览前端构建产物 |

## 测试与质量

- **881 项代码回归测试**（据项目 README）+ 引擎打包检查
- Python 测试文件 **114 个**，覆盖引擎各模块
- 前端测试覆盖 IME 输入、用户可见错误、运行恢复、工作表快照等关键路径
- 文档中保留了完整的验收记录（如 `docs/100-package-install-and-recovery-acceptance.md`、`docs/101-continuous-engine-acceptance.md`、`docs/102-two-hour-results-and-report-recovery.md`）
- 项目坚持「**真实服务、授权长篇、独立效果评估**」尚未全部完成前不宣称生产可用

## 文档导航

`docs/` 下共有 150+ 篇文档，按 01–102 编号组织，主要包括：

| 文档 | 内容 |
|---|---|
| `docs/01-research.md` | 调研 |
| `docs/02-product.md` | 产品定义 |
| `docs/03-story-engine.md` | 故事引擎 |
| `docs/04-architecture.md` | 架构设计 |
| `docs/05-skills.md` | 技能体系 |
| `docs/06-evaluation.md` | 评估方法 |
| `docs/07-roadmap.md` | 路线图 |
| `docs/10-development-plan.md` | 开发计划 |
| `docs/100+` | 一系列验收、稳定性与恢复专项记录 |

完整列表见 [`docs/`](docs/)。

## 项目状态

- 当前版本：`v0.3.0`
- 开发分支：`codex/v2-v3-development`（V2 / V3 联合验收进行中）
- 状态：活跃开发中。真实服务、授权长篇创作与独立效果评估仍未全部完成，**尚不构成成熟可交付产品**
- 许可证：见 `licenses/` 中的第三方组件许可说明

## 贡献与反馈

欢迎通过 Issue 反馈问题或讨论产品方向。由于项目涉及大量本地创作数据与引擎能力，提交 PR 前请先阅读 `docs/` 中的架构、技能与开发计划文档，并确保相关测试通过。

---

© InkRealm. All rights reserved.
