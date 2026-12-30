# dsh-skill-dev

按 [DeepSeek Harness（DSH）](https://github.com/deepseek-ai/deepseek-harness) 引擎规范**开发、改造、迁移智能体技能**的元技能（"造技能的技能"）。

用户提出「做一个新技能」「改造/修一个技能」「把 Claude Code / Codex / 某仓库迁成 DSH 技能」「校验这个技能是否合规」时加载本技能，按门禁制双线路把需求推进到可发现、可加载、可交付，最终产出 zip 技能包。规则逐条对照 deepseek-harness `packages/skill/*` 源码提炼，不凭记忆猜测解析行为。

> 范围：只做 **Skill（SKILL.md 技能包）**，不处理 Cordis 插件 / Bundle / Preset（那类需求请转 `dsh-plugin-dev` 等）。

## 核心能力

- **门禁制双线路**：新开发从需求追问走到 zip 交付；改造/迁移先接包分析现状能力再走同一套流程。三道用户确认门（设计方案 🚪G1 → 实施规格 🚪G2 → 用户测试 🚪G3），未获明确肯定不进入下一阶段。
- **合规脚手架**：`init_skill.py` 生成 frontmatter 天然合规的骨架，纯指令 / 带脚本双形态，非法名自动 kebab 化，生成后自检。
- **硬约束校验与自动修复**：`validate_skill.py` 编码 DSH 源码解析语义（H1-H9 硬失败 + S1-S14 软告警），`--fix` 安全修复废弃驼峰键、布尔值、键名、名称对齐，支持 `--strict` / `--json` / 批量扫描。
- **交付打包门禁**：`package_skill.py` 打包前强制终校验，合规才出 `<name>-v<ver>.zip`，zip 根即 `<name>/`（解压即装），自动排除 `__pycache__` / `.git` / `dist` 等残渣。

## 安装

本技能面向 DSH 开发，把本技能目录（或 zip 解压出的 `dsh-skill-dev/` 目录）放到 **DSH 的技能发现根**之一即可。DSH 的 filesystem provider 按 rank 扫描以下目录（重名时 rank 小者胜出，依据 `packages/skill/skill-filesystem/src/discover.ts`）：

| Rank | 发现根 | 级别 |
|---|---|---|
| 100 | `<projectRoot>/.dsh/skills/` | 项目级（最高优先） |
| 200 | `<projectRoot>/.agents/skills/` | 项目级（兼容层） |
| 400 | `~/.dsh/skills/`（或 `$DSH_HOME/skills/`） | 用户级 |
| 500 | `~/.agents/skills/`（或 `$DSH_AGENTS_HOME/skills/`） | 用户级（兼容层） |

目录名必须保持 `dsh-skill-dev`，与 `SKILL.md` frontmatter 的 `name` 一致（DSH 目录包一致性硬约束；若宿主另有注册库，则目录名 / frontmatter name / 注册名三处同步）。加载后在对话里说「帮我开发一个 XX 技能」或「把某个技能迁成 DSH 格式」即可触发；也可显式调用。

**其它常用 harness 的技能目录**（本技能产出的 `SKILL.md` 包形态通用，如需用于这些宿主，放到对应目录；具体支持与字段以各 harness 当前版本为准）：

| Harness | 用户级 | 项目级 |
|---|---|---|
| Claude Code | `~/.claude/skills/` | `<project>/.claude/skills/` |
| Codex | `~/.codex/skills/` | `<project>/.codex/skills/` |
| Cursor | — | `<project>/.cursor/rules/`（`.mdc` 规则，非 SKILL.md 技能包） |
| WorkBuddy | `~/.workbuddy/skills/` | `<project>/.workbuddy/skills/` |

依赖：Python 3.12+，脚本以标准库为主；`validate_skill.py` 对 PyYAML 做可选导入（没装则降级内置子集解析器）。**无需 pip 安装、无需密钥、离线可用**。

## 两条工作线路

**线路一 · 新开发**

```
需求追问 → 开源调研 → 设计方案 🚪G1 → 实施规格 🚪G2 → 开发自测 → 用户测试 🚪G3 → zip 交付
```

1. 一轮 2-4 问补齐关键缺口，落 `01-requirements.md`
2. 检索 GitHub 等同类实现，产出「可借鉴 / 须规避」清单，落 `02-research.md`
3. 设计方案落 `03-design.md`，**停下等用户确认（G1）**
4. 逐文件实施规格 + 脚本 CLI 契约 + 测试用例清单，落 `04-plan.md`，**停下等审阅（G2）**
5. 按规格实现，`validate_skill.py --strict` 清零、脚本逐条跑通测试，落 `05-test-report.md`
6. 用户装载试用并迭代至确认通过（G3），`package_skill.py` 出 zip 交付

**线路二 · 改造 / 迁移**

用户给出技能包（上传 zip / 本地路径 / 仓库地址）→ 解压或克隆到 `forge-<name>/original/`，通读代码输出**现有能力清单**并跑校验拿合规基线 → 改造方案 🚪G1（保留/修改/新增/删除映射表 + 能力无损声明）→ 后续同线路一步骤 4-7。改造只在副本上进行，不动用户装好的原件。

**门禁铁律**：只认明确肯定（沉默、部分同意、追问细节均算未过）；禁止在提交方案的同一条消息里开始写下一阶段；打回须附与上一版的差异说明；阶段产物落盘 `forge-<name>/0X-*.md`，跳步或补写文档冒充推进均违规。

## 脚本速查

```bash
# 生成合规骨架
python3 scripts/init_skill.py <kebab-name> --type script|instruction --desc '<一句话>' --path <技能根>

# 校验 / 自动修复 / 严格模式 / 结构化输出
python3 scripts/validate_skill.py <路径…> [--fix] [--strict] [--json]

# 交付打包（内置终校验门禁）
python3 scripts/package_skill.py <技能目录> [--relaxed] [--dry-run] [--json]
```

`validate_skill.py` 与 `package_skill.py` 退出码：`0` 通过 / 出包成功，`1` 硬失败或拒包，`2` 用法错误。

## 目录结构

```
dsh-skill-dev/
├── SKILL.md                      # 主路由：任务路由 + 双线路 + 门禁铁律 + 硬约束速记
├── README.md                     # 本文件
├── 交付说明.md                    # 交付规格、依赖、边界与变更记录
├── scripts/
│   ├── init_skill.py             # 合规脚手架（内置自检）
│   ├── validate_skill.py         # 硬校验 + 软告警 + --fix 自动修复
│   └── package_skill.py          # 打包门禁 + zip 交付
└── references/
    ├── workflow.md               # 双线路详细 SOP（执行前必读）
    ├── dsh-skill-spec.md         # DSH 发现 / frontmatter / 加载语义（含源码依据）
    ├── writing-style.md          # description 与正文写法
    ├── migration-playbook.md     # 跨格式迁移映射与陷阱
    └── checklist.md              # 交付自查清单 A-G（含门禁验收）
```

## 规范依据与参考

- 规范来源：`deepseek-ai/deepseek-harness` v0.3.0-rc.1 源码（`packages/skill/{skill,skill-filesystem,tool-skill}`）
- 开源参考：`realchendahuang/dsh-skill`、`JasperGuWP/dsh-plugin-schemes`、`anthropics/skills`、`obra/superpowers`

## 已知边界

1. 校验规则基于 DSH v0.3.0-rc.1，引擎处于开发者预览期可能破坏兼容，上游升级后需重核上述三处源码。
2. 内置 YAML 子集解析器不覆盖复杂 YAML（锚点、多文档、流式集合），此类 frontmatter 建议装 PyYAML 复跑。
3. 绝对路径 / 密钥检测为启发式正则，存在漏报可能，不能替代人工安全审查。
4. `--fix` 只改 `SKILL.md` 的 frontmatter，不做目录改名、不动正文；改名涉及目录名 / name / 注册名三处同步，需人工确认。
5. 校验器只做静态规范校验，不启动 DSH 实例验证真实加载，交付前仍须按 checklist 冒烟一次真实触发路径。
