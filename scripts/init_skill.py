#!/usr/bin/env python3
"""DSH 技能脚手架：一条命令生成天然合规的技能骨架。

用法：
    python3 init_skill.py <skill-name> [--type script|instruction] [--desc TEXT]
                         [--path DIR] [--force]

    <skill-name>   kebab-case（^[a-z0-9]+(?:-[a-z0-9]+)*$），非此格式会被 slug 化并提示
    --type         script=脚本驱动（含 scripts/ 示例脚本）；instruction=纯指令（默认）
    --desc         frontmatter description 初值（留空则写 TODO 占位，交付前必须改）
    --path         技能根目录，默认 ~/.dsh/skills（DSH 用户级发现根）；也可是项目 .dsh/skills 等
    --force        目标已存在时允许覆盖 SKILL.md（其余文件不动）

生成物（DSH 目录包形态，兼容主流 harness 的 SKILL.md 约定）：
    <name>/
    ├── SKILL.md              合规 frontmatter + 祈使句正文骨架
    ├── references/spec-note.md  指向 dsh-skill-dev 的规范摘要占位（可删）
    ├── scripts/…             仅 --type script：标准库示例脚本（argparse+退出码）
    └── 交付说明.md            交付说明模板（版本/执行/依赖/边界/变更记录）

脚本生成后立即调用同目录 validate_skill.py 自检（若可导入），保证骨架零告警起步。
纯 Python 标准库。退出码：0 成功；1 自检未通过；2 参数错误。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

SKILL_MD = """---
name: {name}
description: {description}
---

# {title}

{purpose}

## 何时使用

{when_to_use}

## 使用方式

{usage}

## 输出与交付

- 明确产物形态（对话内结论 / 落盘文件 / 两者），给出字段或文件说明。
- 失败与降级路径如实说明，不把部分完成写成全部完成。
"""

USAGE_SCRIPT = """先用 `skill` 加载本技能，再用宿主原生 `bash` 工具运行包内脚本（路径相对技能资源基底解析）：

```bash
python3 '<本技能目录>/scripts/{name}.py' --query '示例输入'
```

- 参数与输出字段见 `--help`；退出码是硬信号：0 成功 / 2 失败（不得当成功重试）。
- 脚本仅用标准库，无密钥；输出目录读 `OUTPUT_DIR` 或用 `--out` 显式传入。"""

USAGE_INSTRUCTION = """加载本技能后按下列规程直接执行，无需运行脚本：

1. 第一步动作（读输入 / 确认验收）。
2. 核心规程（本技能的关键知识所在，写给下一个读它的模型）。
3. 自查收口（有细则文档时按其逐条核对）。

需要细节时按需读取 `references/` 下文档，不预加载全部。"""

EXAMPLE_SCRIPT = '''#!/usr/bin/env python3
"""{name} 示例脚本：演示 DSH 技能脚本的最小合规形态。

合规要点（复制本文件改造时逐条保留）：
  - 仅标准库；argparse 定义参数；--help 可用
  - JSON 结果走 stdout（进对话），可选 --out 落盘到 OUTPUT_DIR
  - 退出码硬信号：0 成功 / 2 业务失败；不自动重试已发出的副作用
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def run(query: str) -> dict:
    # TODO: 替换为真实业务逻辑；关键事实缺失时返回 verdict=FAIL_* 并以退出码 2 收口
    return {{"verdict": "OK", "echo": query}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="{name} 工具")
    parser.add_argument("--query", required=True, help="输入")
    parser.add_argument("--out", default=os.environ.get("OUTPUT_DIR"), help="结果落盘目录（可选）")
    args = parser.parse_args(argv)

    try:
        result = run(args.query)
    except Exception as exc:  # 失败如实上报，不吞异常返回假成功
        print(json.dumps({{"verdict": "FAIL", "error": str(exc)}}, ensure_ascii=False))
        return 2

    print(json.dumps(result, ensure_ascii=False))
    if args.out:
        out = Path_dir(args.out) / "{name}_result.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def Path_dir(p: str) -> Path:
    d = Path(p)
    d.mkdir(parents=True, exist_ok=True)
    return d


if __name__ == "__main__":
    sys.exit(main())
'''

DELIVERY_MD = """# {name} 交付说明

版本：0.1 · 更新：{date} · 来源：{source}

- **内容：** 一句话说明技能给智能体提供什么能力、解决什么任务。

- **执行：** {exec_desc}

- **Python 依赖：** {deps}

- **环境变量：** `OUTPUT_DIR`（宿主注入的任务产物目录）。{env_extra}无密钥则写明"无任何密钥"。

- **系统依赖：** {sys_deps}

- **交付：** 结果如何呈现（stdout 字段 / 落盘文件 / 对话正文），失败与降级路径（退出码语义）。

- **一致性：** 目录名 == SKILL.md frontmatter name（DSH 目录包一致性硬约束）；若宿主另有注册库，则目录名 / name / 注册名三处同步。

已知边界：（写清不适用的场景、外部依赖波动、误用风险与防护。）

## 变更记录

- **v0.1（{date}）**：初版。
"""

SPEC_NOTE = """# 规范备忘（可删）

本骨架由 dsh-skill-dev 生成。交付前用校验器过一遍：

```bash
python3 '<dsh-skill-dev 目录>/scripts/validate_skill.py' '<本技能目录>'
```

规范细节见 dsh-skill-dev 技能：references/dsh-skill-spec.md（发现/frontmatter 硬约束）、
references/writing-style.md（description 与正文写法）、references/checklist.md（交付自查）。
"""


def slugify(name: str) -> str:
    s = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-")
    return s


def title_of(name: str) -> str:
    return " ".join(w.capitalize() for w in name.split("-"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="DSH 技能脚手架")
    parser.add_argument("skill_name", help="kebab-case 技能名")
    parser.add_argument("--type", choices=("script", "instruction"), default="instruction",
                        help="script=脚本驱动（带 scripts/ 示例）；instruction=纯指令（默认）")
    parser.add_argument("--desc", default="", help="description 初值（交付前必须打磨）")
    parser.add_argument("--path", default="", help="技能根目录，默认 ~/.dsh/skills（DSH 用户级发现根）")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在的 SKILL.md")
    parser.add_argument("--source", default="新建（dsh-skill-dev init）", help="交付说明的来源字段")
    args = parser.parse_args(argv)

    name = args.skill_name
    if not SKILL_NAME_RE.match(name):
        fixed = slugify(name)
        if not fixed:
            print(f"错误：{name!r} 无法规范化为 kebab-case", file=sys.stderr)
            return 2
        print(f"提示：技能名 {name!r} 不符合 kebab-case，已自动改为 {fixed!r}", file=sys.stderr)
        name = fixed

    root = Path(args.path).expanduser().resolve() if args.path else Path.home() / ".dsh" / "skills"
    target = root / name
    if (target / "SKILL.md").exists() and not args.force:
        print(f"错误：{target / 'SKILL.md'} 已存在（覆盖请加 --force）", file=sys.stderr)
        return 2
    target.mkdir(parents=True, exist_ok=True)

    desc = args.desc or f"TODO：一句话写清本技能做什么+何时用+触发词（决定目录注入与触发率，≤500 字符）"
    is_script = args.type == "script"
    usage = USAGE_SCRIPT.format(name=name) if is_script else USAGE_INSTRUCTION
    body = SKILL_MD.format(
        name=name,
        description=desc if len(desc) < 200 else desc[:197] + "…",
        title=title_of(name),
        purpose="TODO：2-4 句说明技能的目的与适用任务（写给读取本技能的模型）。",
        when_to_use="TODO：列 3-5 条具体触发场景（用户会怎么说话），与 frontmatter description 呼应。",
        usage=usage,
    )
    (target / "SKILL.md").write_text(body, encoding="utf-8")

    (target / "references").mkdir(exist_ok=True)
    (target / "references" / "spec-note.md").write_text(SPEC_NOTE, encoding="utf-8")

    if is_script:
        (target / "scripts").mkdir(exist_ok=True)
        (target / "scripts" / f"{name}.py").write_text(
            EXAMPLE_SCRIPT.format(name=name), encoding="utf-8")

    date = "2026-12-29"
    exec_desc = ("DSH 原生 `skill` 工具加载 SKILL.md，原生 `bash` 执行包内 `scripts/%s.py`；"
                 "无统一 CLI 包装，直接跑脚本。" % name) if is_script else \
                "DSH 原生 `skill` 工具加载 SKILL.md 全文（正文整段注入），模型按规范直接执行；" \
                "没有 scripts/，不走 Bash 执行。"
    deps = "仅 Python 标准库，无第三方依赖，无 requirements.txt。" if is_script else "不适用（无脚本）。"
    sys_deps = "外网可达性等按实际填写；纯本地脚本可写「无特殊系统依赖」。" if is_script else "无（纯指令技能不执行外部命令）。"
    (target / "交付说明.md").write_text(
        DELIVERY_MD.format(name=name, date=date, source=args.source,
                           exec_desc=exec_desc, deps=deps, sys_deps=sys_deps,
                           env_extra="脚本产物写这里；" if is_script else ""),
        encoding="utf-8")

    print(f"已生成 {target}")
    print("下一步：1) 打磨 SKILL.md 的 description/何时使用/使用方式；2) 填充实现；"
          "3) 用 validate_skill.py 校验；4) 完善 交付说明.md。")

    # 自检：能导入同目录校验器就跑一遍（骨架必须可被发现；TODO 占位允许软告警）
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import validate_skill  # noqa: E402
        issues, _, info, _ = validate_skill.validate_skill(target)
        hard = [i for i in issues if i["level"] == "hard"]
        soft = [i for i in issues if i["level"] == "soft"]
        print(f"自检：硬失败 {len(hard)}，软告警 {len(soft)}（骨架应硬失败为 0）")
        for i in hard:
            print(f"  ✗ {i['code']} {i['message']}")
        return 1 if hard else 0
    except ImportError:
        print("提示：未找到 validate_skill.py（应与 init_skill.py 同目录），跳过自检。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
