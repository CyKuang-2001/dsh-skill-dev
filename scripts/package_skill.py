#!/usr/bin/env python3
"""DSH/WorkBuddy 技能包交付打包器：校验门禁 + zip 出包，一步完成。

用法：
    python3 package_skill.py <技能目录|扁平.md> [--dist DIR] [--name NAME]
                            [--version VER] [--relaxed] [--dry-run] [--json]

行为：
    1) 终校验：同目录 validate_skill.py 的硬校验全量执行；
       默认软告警必须清零（等价 --strict），--relaxed 才放行软告警；
       硬失败>0 → 拒绝出包。
    2) 出包：zip 根为 <name>/ 目录形态（解压到 ~/.workbuddy/skills/、
       ~/.dsh/skills/ 等发现根即可被 DSH 目录包发现）。
    3) 命名：<name>-v<版本>.zip；版本取 --version，否则从 交付说明.md
       的「版本：<ver>」解析，再否则 0.0.0。--name 可覆盖注册名
       （仅影响 zip 目录名，不改源文件——改了就是三处绑定破坏，慎用）。

排除项：__pycache__/ *.pyc .DS_Store Thumbs.db .git/ .svn/ node_modules/
        dist/ forge-* 目录 ._* ——防止把开发残渣与依赖装进交付包。

退出码：0 出包成功；1 校验未过拒包；2 用法/IO 错误。
纯 Python 标准库（zipfile / argparse / json / re）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

# 复用同目录校验器（作为脚本运行时直接导入，不复制校验逻辑）
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from validate_skill import SKILL_NAME_RE, validate_skill
except ImportError as exc:
    print(f"错误：无法导入同目录 validate_skill.py（应与本脚本同级）：{exc}", file=sys.stderr)
    sys.exit(2)

EXCLUDE_DIRS = {"__pycache__", ".git", ".svn", ".hg", "node_modules", ".idea", ".vscode"}
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".~lock"}
EXCLUDE_DIR_RE = re.compile(r"^(dist|build|forge-.+)$")


def should_skip(rel_parts: tuple[str, ...], name: str) -> bool:
    for part in rel_parts[:-1]:
        if part in EXCLUDE_DIRS or EXCLUDE_DIR_RE.match(part):
            return True
    if name in EXCLUDE_NAMES or name.startswith("._"):
        return True
    return any(name.endswith(sfx) for sfx in EXCLUDE_SUFFIXES)


def resolve_version(skill_dir: Path, override: str | None) -> str:
    if override:
        return override
    note = skill_dir / "交付说明.md"
    if note.exists():
        m = re.search(r"版本[：:]\s*v?([0-9]+(?:\.[0-9]+)*)", note.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return "0.0.0"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="DSH/WorkBuddy 技能包打包器（校验门禁 + zip）")
    parser.add_argument("target", help="技能目录（含 SKILL.md）或扁平 .md 技能文件")
    parser.add_argument("--dist", default="", help="zip 输出目录，默认 <技能目录同级>/dist")
    parser.add_argument("--name", default="", help="覆盖 zip 内技能名（须 kebab-case；慎用，会破坏三处绑定核对）")
    parser.add_argument("--version", default="", help="版本号（默认从 交付说明.md 解析，取不到用 0.0.0）")
    parser.add_argument("--relaxed", action="store_true", help="放行软告警（默认软告警必须清零）")
    parser.add_argument("--dry-run", action="store_true", help="只跑校验门禁，不出包")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    args = parser.parse_args(argv)

    def out(payload: dict, code: int) -> int:
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        return code

    def say(text: str) -> None:
        # --json 时抑制人类可读输出，保证 stdout 是纯 JSON（供程序消费）
        if not args.json:
            print(text)

    target = Path(args.target).resolve()
    if not target.exists():
        print(f"错误：路径不存在 {target}", file=sys.stderr)
        return 2

    # —— 定位技能本体目录与校验 ——
    issues, _fixes, info, _ = validate_skill(target)
    hard = [i for i in issues if i["level"] == "hard"]
    soft = [i for i in issues if i["level"] == "soft"]
    # 目录包/扁平都支持：打包时扁平 .md 归一为 <name>/<name>.md 根内形态
    skill_name = (args.name or info.get("name") or target.stem).strip()
    if args.name and not SKILL_NAME_RE.match(args.name):
        print(f"错误：--name {args.name!r} 不是 kebab-case", file=sys.stderr)
        return 2

    if hard or (soft and not args.relaxed):
        for i in hard:
            print(f"  ✗ 拒包 {i['code']} {i['message']} @ {i['where']}", file=sys.stderr)
        for i in soft:
            print(f"  ✗ 拒包(告警未清) {i['code']} {i['message']}", file=sys.stderr)
        msg = f"校验未通过：硬失败 {len(hard)}，软告警 {len(soft)}——修复后重试（或 --relaxed 放行软告警）"
        print(f"错误：{msg}", file=sys.stderr)
        return out({"verdict": "REJECT", "hard": len(hard), "soft": len(soft),
                    "issues": hard + soft}, 1)

    if args.dry_run:
        say(f"门禁通过（dry-run 未出包）：{skill_name} 硬 0 / 软 {len(soft)}")
        return out({"verdict": "DRY_PASS", "name": skill_name, "soft": len(soft)}, 0)

    # —— 组装 zip ——
    version = resolve_version(target if target.is_dir() else target.parent, args.version or None)
    dist = Path(args.dist).resolve() if args.dist else target.parent / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    zip_path = dist / f"{skill_name}-v{version}.zip"

    files_added = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        if target.is_dir():
            for f in sorted(target.rglob("*")):
                if not f.is_file():
                    continue
                rel = f.relative_to(target)
                if should_skip(rel.parts, f.name):
                    continue
                zf.write(f, f"{skill_name}/{rel.as_posix()}")
                files_added.append(str(rel))
        else:
            if should_skip((), target.name):
                print("错误：目标文件在排除名单内", file=sys.stderr)
                return 2
            zf.write(target, f"{skill_name}/{target.name}")
            files_added.append(target.name)

    if "SKILL.md" not in "".join(files_added) and not any(f.endswith(".md") for f in files_added):
        print("错误：包内没有技能主文件（内部状态异常）", file=sys.stderr)
        zip_path.unlink(missing_ok=True)
        return 2

    say(f"✓ 已出包 {zip_path}")
    say(f"  技能名 {skill_name} · 版本 {version} · 文件 {len(files_added)} 个 · "
        f"软告警 {len(soft)}{'（--relaxed 放行）' if soft and args.relaxed else ''}")
    say("  安装：解压到 ~/.workbuddy/skills/ 或 ~/.dsh/skills/（zip 根即 <name>/ 目录）")
    if len(skill_name) and skill_name != (info.get("name") or skill_name):
        say(f"  ⚠ 注意：--name 覆盖（{skill_name}）与 frontmatter name（{info.get('name')}）不一致，"
            "三处绑定已被打破，注册库需同步")
    return out({"verdict": "PACKAGED", "path": str(zip_path), "name": skill_name,
                "version": version, "files": files_added, "soft": len(soft),
                "soft_relaxed": bool(soft and args.relaxed)}, 0)


if __name__ == "__main__":
    sys.exit(main())
