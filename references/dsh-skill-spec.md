# DSH Skill 规范（源码提炼）

> 规则来源：`deepseek-harness` 仓库 `packages/skill/{skill,skill-filesystem,tool-skill}`。
> 本文是"能否被 DSH 加载/触发"的**硬事实**清单，开发新技能与迁移旧技能都以此为准。
> 版本对齐：v0.3.0-rc.1（DSH 处于开发者预览，破坏性变更可能发生，落地前建议核对最新源码）。

## 1. 技能形态与发现

DSH 的 filesystem provider 只承认两种形态，且**只扫描技能根目录的直接子层**：

- **目录包**：`<root>/<name>/SKILL.md` —— 一个技能就是一个目录，`SKILL.md` 是其入口。
- **扁平文件**：`<root>/<name>.md` —— 单个 markdown 即一个技能。

**不支持** `**/SKILL.md` 递归发现。技能目录内部再嵌 `SKILL.md`（如 `assets/foo/SKILL.md`）永远不会被当作独立技能加载——若那是模板/样料，改名（`_template.md`）或明确标注为素材。

技能根（skill root）按 rank 优先级扫描，重名时**低 rank 胜出**（rank 越小越优先）：

| Rank | Source | 典型根目录 |
|---|---|---|
| 100 | `project-dsh` | `<projectRoot>/.dsh/skills` |
| 200 | `project-agents` | `<projectRoot>/.agents/skills` |
| 300 | `custom` | 配置的 `customSkillDirs` |
| 400 | `user-dsh` | `<dshHome>/skills`（跳过 `.system` 子目录） |
| 500 | `user-agents` | `<agentsHome>/skills` |
| 600 | `bundled` | 随包目录（`bundledSkillDir` / `DSH_BUNDLED_SKILL_DIR`） |

`projectRoot` 为最近含 `.git` 的祖先目录，找不到则用当前 cwd。`dshHome` 默认 `~/.dsh`（`$DSH_HOME` 覆盖），`agentsHome` 默认 `~/.agents`（`$DSH_AGENTS_HOME` 覆盖）。其它 harness 的用户技能目录（如 Claude Code `~/.claude/skills`、Codex `~/.codex/skills`、WorkBuddy `~/.workbuddy/skills`）不属 DSH 原生发现根，需借助 `customSkillDirs` 或对应宿主加载。

## 2. 身份与命名（硬约束）

- **name 正则**：`^[a-z0-9]+(?:-[a-z0-9]+)*$`（kebab-case，小写字母/数字，单连字符分隔）。不匹配 → 文件被忽略（`ignored: invalid skill name`）。
- **目录包一致性（DSH 硬约束）**：provider 以目录名定位、以 frontmatter `name` 校验，故 `目录名 == SKILL.md frontmatter name` 必须相等；若宿主另有注册库（如 WorkBuddy 的 `skills.name`），则 `目录名 == name == 注册名` 三处同步，否则 DSH 能加载、但宿主按注册名找不到或覆盖错对象。
- 目录包中，**provider 以目录名定位、以 frontmatter name 校验**：二者不一致时，注册/加载语义易错位——保持严格相等。

## 3. Frontmatter 结构（决定"能否被发现"）

DSH 解析规则（`parseFrontmatter`）逐条对应：

1. 文件**首行必须恰为** `---`（允许行尾 `\r`），否则判为"无 frontmatter"，整个文件忽略。
2. 从第 2 行起向下找**恰为** `---` 的闭合行；找不到 → 忽略。
3. 两线之间的 YAML 解析为**键值映射**（对象）；解析异常或结果是数组/标量 → 忽略（`invalid YAML frontmatter`）。
4. 闭合线之后全部是正文（body）。

**必填字段**（缺一即整文件被忽略：`frontmatter requires name and description`）：

- `name`：非空字符串，且符合 §2 的 kebab-case。
- `description`：非空字符串。这是路由描述，也是**模型在技能目录里唯一能看到的实质信息**（见 §5）。

**可选字段**：

- `whenToUse`：**驼峰**。DSH 源码读取的键名是 `whenToUse`；写成 `when-to-use`/`when_to_use` 不会被读取（静默忽略）。值须是字符串，非字符串会使候选被判为非法定义。
- `metadata`：对象（`Record<string, unknown>`），非对象则被丢弃。供 provider 侧元数据用。
- `disable-model-invocation` / `user-invocable`：调用策略，见 §4。
- 其他键：DSH 不消费，但不报错（如 `version` / `author` / `license` 等可留作宿主/人读元数据；某些宿主另有约定如 `agent_created`，仅对该宿主有意义，DSH 本身不读取）。

## 4. 调用策略（invocation policy）

两个独立开关，规范化为正向布尔 `modelInvocable` / `userInvocable`：

- frontmatter 键：`disable-model-invocation`、`user-invocable`（**kebab-case**）。
- 默认值：两键都省略 → `{ modelInvocable: true, userInvocable: true }`（可被模型和用户双向调用）。
- 语义：
  - `modelInvocable = (disable-model-invocation !== true)` —— 只有显式 `true` 才禁止模型自主加载。
  - `userInvocable = (user-invocable !== false)` —— 只有显式 `false` 才从用户命令目录隐藏。
- **布尔取值**（`frontmatterBoolean`）：接受 `true/false` 及字符串 `yes/on/1`→真、`no/off/0`→假（大小写不敏感）；其他值 → **抛 TypeError，整文件被忽略**。建议一律写字面量 `true`/`false`。
- **废弃驼峰键（出现即抛错、整文件忽略）**：`disableModelInvocation`、`modelInvocable`、`userInvocable`。迁移旧技能时**必须删除或改名**这三个键（`rejectLegacyInvocationKey` 会 throw）。

四种策略组合都合法：仅模型可调用 `{modelInvocable:true, userInvocable:false}`；仅用户可调用 `{modelInvocable:false, userInvocable:true}`；两者皆 false 时仅受信调用方能取。

## 5. 渐进披露与目录注入

- DSH 只把每个技能的 **`name` + `description`** 注入会话的技能目录（`<available_skills>`），**从不注入正文或绝对路径**。description 默认按 **500 字符**截断（`catalogDescriptionMaxLength`）。→ description 的"做什么 + 何时用 + 触发词"措辞直接决定加载率。
- 模型据此**自主判断**是否调用 `skill({name})` 工具加载完整正文。
- 加载后返回统一结构：
  ```
  <skill_content name="...">
  <skill_resources>
  Base directory for this skill: <技能目录>
  Resolve relative paths mentioned by this skill against the base directory before using them. Load referenced resources only as needed.
  </skill_resources>
  <skill_instructions>
  ...SKILL.md 正文（去 frontmatter）...
  </skill_instructions>
  </skill_content>
  ```
- **资源基底（resourceBase）**：目录包 = 技能自身目录；扁平 `.md` = 其所在根目录。正文里引用 `scripts/xxx.py`、`references/xxx.md` 等相对路径时，模型据此解析。→ **正文必须用相对路径引用包内资源**，不要写死绝对路径。

## 6. 脚本与资源约定（DSH 技能惯例）

- 脚本驱动型：`SKILL.md` 描述入口与参数，真活在 `scripts/*.py`；宿主用原生 shell 在 Runtime 容器执行。
- **优先标准库**，无第三方依赖 → 免 pip 安装、跨环境可跑；确需三方依赖时在 `交付说明.md` 声明并确认容器可用。
- **无密钥**：密钥走环境变量 / 宿主注入，绝不写进 SKILL.md、脚本或交付包。
- 产物目录读 `OUTPUT_DIR`（宿主注入）或显式 `--out`，不写死任何项目路径。
- 退出码是硬信号（如 0 成功 / 非 0 失败），失败不得当成功、不自动重试已发出的副作用。
- 纯指令型（无脚本）：只靠 SKILL.md 正文 + `references/` 按需读取，不建空的 `scripts/`。

## 7. 常见"整文件被忽略"清单（自查用）

命中任意一条，技能在 DSH 中**根本不会出现**：

- [ ] 首行不是 `---`，或 frontmatter 未闭合
- [ ] YAML 解析失败 / 顶层不是键值映射
- [ ] 缺 `name` 或缺 `description`
- [ ] `name` 不是 kebab-case
- [ ] 存在驼峰废弃键 `disableModelInvocation` / `modelInvocable` / `userInvocable`
- [ ] `disable-model-invocation` / `user-invocable` 取了非法布尔值
- [ ] 目录形态错误（深层嵌套 SKILL.md、目录名与结构不符）
