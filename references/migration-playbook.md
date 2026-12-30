# 迁移手册：把已有技能 / 仓库改造成 DSH 合规技能

目标：读入一个「非 DSH 格式」的技能或能力仓库，映射成 DSH 能发现、能加载、目录名 == frontmatter name 的技能包。逐项对照，改完跑 `scripts/validate_skill.py` 确认硬失败为 0。

## 0. 先判源类型，再选迁移路径

| 来源 | 特征 | 主要工作量 |
|---|---|---|
| Claude Code skill | `SKILL.md`，frontmatter 常有 `allowed-tools`、`description` 里写 "Use when..." | frontmatter 键清理 + 名称绑定 |
| Cursor / .mdc 规则 | `.cursor/rules/*.mdc`，`globs`/`alwaysApply` 字段 | 转成 SKILL.md，删 IDE 专属字段 |
| Codex / AGENTS.md | 无 frontmatter 的 `AGENTS.md`/`CLAUDE.md` | 补 frontmatter，拆正文 |
| 通用能力仓库 | README + 脚本，无技能封装 | 抽象出 SKILL.md 入口，脚本进 scripts/ |
| 旧 DSH 技能（本应合规） | 有 SKILL.md 但有隐患 | 只跑校验 + 修告警 |

先 Read 源文件，别假设它合规——存量技能也常有驼峰键、绝对路径、裸 python。

## 1. frontmatter 字段映射

**保留 / 必需**
- `name`：kebab-case，**必须等于目录名**（见 §3）。
- `description`：必填非空；重写为第三人称「做什么 + 何时用 + 触发词」（见 writing-style.md）。

**DSH 会读，可选保留**
- `whenToUse`（驼峰）：从源的 "Use when..." 段落挪到这里，或并入 description。

**必须删除或改写（否则被忽略或抛错）**
| 源字段 | 处理 |
|---|---|
| `allowed-tools` | DSH 不识别；若原本用于限制工具，迁移后无对应机制，删掉或改写成正文里的工具使用说明 |
| `disableModelInvocation` / `modelInvocable` / `userInvocable`（驼峰） | 改成 kebab `disable-model-invocation` / `user-invocable`（注意 modelInvocable 语义取反），否则 DSH 抛 unsupported 整文件忽略 |
| `license` / `version` / `author` / `display_name` | 非 DSH 领域字段：保留不报错，但建议移入 `metadata:` 或 `交付说明.md` |
| `metadata` | DSH 会解析为对象，可承载自定义结构化信息 |

Claude 布尔写法 `disable-model-invocation: "false"` → DSH 兼容但建议写裸布尔 `false`。

## 2. 目录结构映射（渐进式披露）

DSH 技能是「一个目录包」或「一个扁平 .md」。迁移时统一成目录包：

```
源                              →  DSH 目标
SKILL.md                        →  <name>/SKILL.md
prompts/ 、playbooks/           →  references/（>10k 词的加 grep 线索）
scripts/ 、bin/                 →  scripts/
templates/ 、examples/          →  assets/（不进上下文的产物素材）
README.md（面向人）             →  可留作文档，但不进模型目录
LICENSE / CHANGELOG             →  保留在包根，或内容并入 交付说明.md
```

要点：
- **脚本改为相对 resourceBase 引用**：源里若写 `bin/run.sh` 或绝对路径，正文改成 `<本技能目录>/scripts/xxx`，让脚本用宿主原生 bash 执行。
- **不递归**：源里嵌套的二级 SKILL.md（如 `sub-skill/SKILL.md`）在 DSH 发现不到，要么展平成根的直接子目录，要么改成 references 文档。
- **纯指令型技能不要硬塞 scripts/**：若源只是知识/规则（如写作规范），迁移成 instruction 型，删空脚本目录。

## 3. 目录名 == name 一致性（DSH 硬约束，最易漏）

**目录名 == SKILL.md frontmatter name**（DSH provider 以目录名定位、以 frontmatter name 校验）。若宿主另有注册库（如 WorkBuddy 的 `skills.name`），则 `目录名 == name == 注册名` 三处同步，否则注册表按目录发现但按 name 注入，或用户 `@旧名` 找不到。

迁移 checklist：
1. 目录重命名为目标 kebab 名。
2. `name:` 字段改成同名。
3. 若宿主有注册库且技能已上架，同步更新注册库记录（交付说明里标注「改名三处同步」）。
4. 扁平 `<旧名>.md` 若存在，删或一并改名，避免同级竞争。

## 4. 脚本迁移硬约束

复制源脚本到 `scripts/` 后逐项核对（这是迁移最容易翻车的地方）：

- [ ] **解释器**：文档命令写 `python3`，不用裸 `python`（DSH 容器常无别名）。
- [ ] **依赖**：第三方 import → 优先改标准库；必须保留则在 `交付说明.md` 声明依赖并确认运行容器可用（校验器 S8 会列出来）。
- [ ] **路径**：删除源里的绝对路径（`/Users/xxx`、`~/.claude/...`、`C:\...`），改相对 resourceBase 或读 `OUTPUT_DIR`（校验器 S9）。
- [ ] **产物目录**：输出写 `OUTPUT_DIR` 环境变量或 `--out`，不写死项目路径——保证跨环境复用。
- [ ] **密钥**：API key / token / 私有 key 一律移除，改环境变量读取（校验器 S11）。绝不在 SKILL.md 或脚本里内联密钥。
- [ ] **退出码**：脚本用退出码表达成败（0 成功 / 非 0 失败），失败不返回假成功、不自动重试已发生的副作用。
- [ ] **语法**：迁移后至少 `compile()` 过一遍（校验器 H9 会抓语法错误）。

## 5. 迁移标准流程（Agent 执行顺序）

1. **侦察**：Read 源 SKILL.md/README + `ls -R` 源目录，判定 §0 的源类型。
2. **取验收**：确认迁移后要让谁、在什么话术下触发（决定 description 写法）。
3. **建骨架**：`init_skill.py <目标名> --type script|instruction --path <根>` 生成合规基底。
4. **搬内容**：按 §1 改 frontmatter、§2 重排目录、§4 迁移脚本，把源知识填进 SKILL.md 与 references/。
5. **三处绑定**：按 §3 对齐目录名 / name / 注册名。
6. **校验**：`validate_skill.py <目标目录>`，硬失败必须 0；软告警逐条决定修或标注原因。
7. **回归**：若源技能在被别处引用，确认引用方按新名加载。
8. **交付说明**：填 `交付说明.md`（版本/执行/依赖/环境变量/系统依赖/交付/边界/变更记录）。

## 6. 常见陷阱

- 把 Claude 的 `allowed-tools` 当 DSH 能力——DSH 不裁剪工具，删。
- 只改目录名不改 `name:`（或反之）→ 校验器 H5 抓。
- 脚本能用绝对路径在开发机跑，发布到容器即挂 → S9 抓。
- 迁移后正文太长（整份 README 塞进 SKILL.md）→ 违背渐进披露，拆 references/。
- description 直接照抄源里第一句，没写触发词 → 加载率暴跌。
- 遗留 `_skillhub_meta.json` / `_knot_meta.json` 的 marketplace 技能：若从市场装且要手改，改完把 `"userModified": true` 写进该 meta 防被自动更新覆盖（本地新建的技能无此文件，跳过）。
