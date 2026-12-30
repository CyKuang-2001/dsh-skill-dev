#!/usr/bin/env python3
"""DSH 技能包规范校验器（含 --fix 自动修复）。

校验对象是「DSH 发现语义下能否被加载」+「目录名 == frontmatter name 一致性」，
规则来源：deepseek-harness packages/skill/{skill,skill-filesystem,tool-skill} 源码。

用法：
    python3 validate_skill.py <路径> [更多路径...] [--json] [--fix] [--strict]

<路径> 三种形态自动识别：
    - 目录内含 SKILL.md          → 校验这一个技能（目录包）
    - .md 文件                    → 校验这一个技能（扁平式）
    - 技能根目录（含多个子技能）  → 逐一发现并校验全部（目录包 + 扁平 .md）

检查项（H=硬失败，S=软告警；括号内为 DSH 源码后果）：
    H1 技能文件不存在（DSH 静默跳过无 SKILL.md 的目录）
    H2 首行不是 '---' / frontmatter 未闭合     H3 YAML 非法或非键值映射
    H4 缺 name 或非 kebab-case                 H5 目录名 ≠ frontmatter name（一致性）
    H6 缺 description                          H7 驼峰废弃键（DSH 抛 unsupported 整文件忽略）
    H8 调用键值非合法布尔（DSH 抛 TypeError）  H9 scripts/*.py 语法错误
    S1 description>500（目录截断）  S2 调用键 truthy 值  S3 whenToUse 键形错（解析的是驼峰）
    S4 正文空  S5 正文>16000 字符  S6 引用资源不存在（resourceBase 解析失败）
    S7 脚本读取失败  S8 三方依赖未声明  S9 绝对路径泄漏  S10 扁平/目录同名竞争
    S11 疑似密钥  S12 嵌套 SKILL.md（深层永不被发现）  S13 裸 python 命令  S14 无 PyYAML 降级

退出码（硬信号）：
    0  全部通过（允许软告警；--strict 下软告警也计入失败）
    1  存在硬失败（DSH 会忽略该技能，或目录名/name 一致性被破坏）
    2  用法错误 / 路径不存在 / 目标下没有可发现的技能
    --fix 自动修复安全项（仅改 SKILL.md frontmatter，不动文件/目录名），修复后重新校验。

纯 Python 标准库；若环境装有 PyYAML 则优先使用，否则自动降级为内置子集解析器
（降级时软告警 S10 提示校验保真度下降，不会误报硬失败）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:  # 可选加速/精确路径：装了就用，没装用内置子集解析
    import yaml as _pyyaml  # type: ignore
except ImportError:  # pragma: no cover
    _pyyaml = None

# ---------------- DSH 规范常量（与源码逐条对应） ----------------

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")  # packages/skill/skill/src/index.ts SKILL_NAME
CATALOG_DESC_LIMIT = 500        # dsh-tool-skill catalogDescriptionMaxLength 默认值
BODY_SOFT_LIMIT = 16000         # 正文软上限（字符），超出建议拆分到 references/
LEGACY_INVOCATION = {           # 出现即整文件被 DSH 丢弃（rejectLegacyInvocationKey throws）
    "disableModelInvocation": ("disable-model-invocation", False),   # (规范键, 取值是否取反)
    "modelInvocable": ("disable-model-invocation", True),
    "userInvocable": ("user-invocable", False),
}
CANON_INVOCATION = ("disable-model-invocation", "user-invocable")
BOOL_TRUE = {"true", "yes", "on", "1"}    # frontmatterBoolean 接受的字符串形态
BOOL_FALSE = {"false", "no", "off", "0"}

TRUTHY_NOTE = "DSH 兼容该写法，但建议写字面量布尔"

# ---------------- 结果结构 ----------------

def _hard(code: str, msg: str, where: str) -> dict:
    return {"level": "hard", "code": code, "message": msg, "where": where}


def _soft(code: str, msg: str, where: str) -> dict:
    return {"level": "soft", "code": code, "message": msg, "where": where}


def _fix(code: str, msg: str, where: str) -> dict:
    return {"level": "fix", "code": code, "message": msg, "where": where}


def _line_no(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


# ---------------- frontmatter：切分 ----------------

def split_frontmatter(raw: str):
    """复刻 parseFrontmatter：首行恰为 '---'，找恰为 '---' 的闭合行。

    返回 dict：{ok, fm_text, fm_start(偏移), body_start(偏移), error}
    """
    first_end = raw.find("\n")
    if first_end < 0:
        return {"ok": False, "error": "文件不足一行，没有 frontmatter"}
    first_line = raw[:first_end].rstrip("\r")
    if first_line != "---":
        hint = ""
        if first_line.strip() == "---":
            hint = "（首行 '---' 前后有多余空白，DSH 要求恰好 '---'）"
        elif raw.startswith("\ufeff"):
            hint = "（文件带 UTF-8 BOM，DSH 要求首行恰为 '---'）"
        return {"ok": False, "error": f"缺少 YAML frontmatter：首行不是 '---'{hint}"}
    start = first_end + 1
    pos = start
    while pos <= len(raw):
        nl = raw.find("\n", pos)
        end = len(raw) if nl < 0 else nl
        line = raw[pos:end].rstrip("\r")
        if line == "---":
            body_start = len(raw) if nl < 0 else nl + 1
            return {"ok": True, "fm_text": raw[start:pos], "fm_start": start,
                    "body_start": body_start}
        if nl < 0:
            break
        pos = nl + 1
    return {"ok": False, "error": "frontmatter 没有闭合的 '---' 行"}


# ---------------- frontmatter：解析（PyYAML 或内置子集） ----------------

def _mini_scalar(value: str):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    low = value.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~", ""):
        return None
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if value.startswith("[") and value.endswith("]"):
        return [s.strip().strip("\"'") for s in value[1:-1].split(",") if s.strip()]
    return value


def _mini_yaml(text: str):
    """内置 YAML 子集解析器：顶层 key: value、块标量(| |- > >-)、缩进列表。

    仅够校验所需（顶层标量字段 + 知道某键存在）；复杂嵌套存为原始文本。
    解析失败抛 ValueError。
    """
    data: dict = {}
    lines = text.split("\n")
    i, n = 0, len(lines)
    while i < n:
        line = lines[i].rstrip("\r")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if line != line.lstrip():
            raise ValueError(f"顶层键出现缩进：{stripped!r}")
        m = re.match(r"^([^:\s][^:]*):(?:\s+(.*))?$", line)
        if not m:
            raise ValueError(f"无法解析的 YAML 行：{line!r}")
        key = m.group(1).strip().strip("\"'")
        rest = (m.group(2) or "").strip()
        i += 1
        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            block, fold = rest[0] == ">", []
            while i < n and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            data[key] = ("" if fold else "\n").join(block)
            continue
        if rest == "":
            # 嵌套结构（map/list）或空值：消费缩进块，存标记，不误报
            nested = []
            while i < n and (lines[i].startswith(("  ", " \t", "\t")) or not lines[i].strip()):
                nested.append(lines[i])
                i += 1
            data[key] = nested if nested else None
            continue
        data[key] = _mini_scalar(rest)
    return data


def parse_frontmatter(raw: str):
    """返回 (fm: dict|None, split: dict, used_pyyaml: bool, error: str|None)。"""
    split = split_frontmatter(raw)
    if not split.get("ok"):
        return None, split, False, split["error"]
    text = split["fm_text"]
    if _pyyaml is not None:
        try:
            parsed = _pyyaml.safe_load(text)
        except Exception as exc:  # yaml.YAMLError 及各种
            return None, split, True, f"YAML 解析失败：{exc}"
        if not isinstance(parsed, dict):
            return None, split, True, "frontmatter YAML 不是键值映射（不能是数组/标量/多文档）"
        return parsed, split, True, None
    try:
        parsed = _mini_yaml(text)
    except ValueError as exc:
        return None, split, False, f"YAML 解析失败（内置子集解析器）：{exc}"
    return parsed, split, False, None


# ---------------- 布尔与字符串字段（复刻 DSH 语义） ----------------

def string_field(data: dict, key: str):
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def invocation_bool_issue(data: dict, key: str):
    """复刻 frontmatterBoolean：返回 (ok, truthy_or_None, note)。"""
    if key not in data:
        return None
    value = data[key]
    if isinstance(value, bool):
        return (True, value, None)
    if value in (1, "1"):
        return (True, True, TRUTHY_NOTE)
    if value in (0, "0"):
        return (True, False, TRUTHY_NOTE)
    if isinstance(value, str) and value.lower() in BOOL_TRUE | BOOL_FALSE:
        return (True, value.lower() in BOOL_TRUE, TRUTHY_NOTE)
    return (False, None, None)


# ---------------- 单技能校验 ----------------

def validate_skill(path: Path):
    """path = 技能目录（含 SKILL.md）或扁平 .md 文件。返回 (issues, fixes, info, fixed_bytes|None)。"""
    issues: list[dict] = []
    fixes: list[dict] = []
    info = {}

    if path.is_dir():
        skill_file, kind, base = path / "SKILL.md", "directory", path
        flat_name = path.name + ".md"
        if (path.parent / flat_name).exists():
            issues.append(_soft("S9", f"同级存在扁平文件 {flat_name}，与目录包同名候选会按注册顺序竞争，二选一", str(path.parent / flat_name)))
    else:
        skill_file, kind = path, "flat"
        # 复刻 discover.ts：扁平 .md 的 resourceBase 是所在根目录，不是文件自身目录
        base = path.parent
        if not path.name.endswith(".md"):
            issues.append(_hard("H0", "扁平技能必须是 .md 文件", str(path)))
            return issues, fixes, info, None

    try:
        raw = skill_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        issues.append(_hard("H1", f"技能文件不存在：{skill_file.name}（DSH 静默跳过无 SKILL.md 的目录）", str(skill_file)))
        return issues, fixes, info, None
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(_hard("H1", f"无法读取技能文件：{exc}", str(skill_file)))
        return issues, fixes, info, None

    fm, split, used_pyyaml, error = parse_frontmatter(raw)
    if not used_pyyaml and error is None:
        issues.append(_soft("S14", "未安装 PyYAML，已用内置子集解析器（常见 frontmatter 均覆盖；复杂 YAML 建议装 PyYAML 后复跑）", str(skill_file)))
    if fm is None:
        if error.startswith("缺少") or error.startswith("frontmatter 没有"):
            issues.append(_hard("H2", error, f"{skill_file}:1"))
        else:
            issues.append(_hard("H3", error, f"{skill_file}:{_line_no(raw, split.get('fm_start', 0)) if split.get('ok') else 1}"))
        return issues, fixes, info, None

    fm_text, fm_start = split["fm_text"], split["fm_start"]

    def where(key: str) -> str:
        m = re.search(rf"^{re.escape(key)}\s*:", fm_text, re.M)
        return f"{skill_file}:{_line_no(raw, fm_start + m.start())}" if m else str(skill_file)

    # ---- H4 name ----
    name = string_field(fm, "name")
    if name is None:
        issues.append(_hard("H4", "缺少 frontmatter 字段 name（或不是非空字符串）——DSH 会整文件忽略", str(skill_file)))
    elif not SKILL_NAME_RE.match(name):
        issues.append(_hard("H4", f"name 不合规：{name!r}，必须 kebab-case（^[a-z0-9]+(?:-[a-z0-9]+)*$）——DSH 会整文件忽略", where("name")))

    # ---- H6 description ----
    desc = string_field(fm, "description")
    if desc is None:
        issues.append(_hard("H6", "缺少 frontmatter 字段 description（或不是非空字符串）——DSH 会整文件忽略", str(skill_file)))
    elif len(desc) > CATALOG_DESC_LIMIT:
        issues.append(_soft("S1", f"description 长 {len(desc)} 字符，目录注入时按 {CATALOG_DESC_LIMIT} 截断，触发率受损", where("description")))

    # ---- H7 / H8 调用策略 ----
    for legacy, (canon, invert) in LEGACY_INVOCATION.items():
        if legacy in fm:
            issues.append(_hard("H7", f"检测到已废弃驼峰键 {legacy}（DSH 抛 unsupported 并整文件忽略）；应改用 {canon}", where(legacy)))
    for key in CANON_INVOCATION:
        if key in fm:
            result = invocation_bool_issue(fm, key)
            if result and not result[0]:
                issues.append(_hard("H8", f"{key} 不是合法布尔值：{fm[key]!r}（DSH 抛 TypeError 整文件忽略）", where(key)))
            elif result and result[2]:
                issues.append(_soft("S2", f"{key}: {fm[key]!r} —— {TRUTHY_NOTE}", where(key)))

    # ---- S2 whenToUse 键形 ----
    for wrong in ("when-to-use", "when_to_use"):
        if wrong in fm:
            issues.append(_soft("S3", f"{wrong!r} 不会被 DSH 读取（源码解析的是驼峰 whenToUse），会被静默忽略", where(wrong)))
    if "whenToUse" in fm and not isinstance(fm["whenToUse"], str):
        issues.append(_soft("S3", "whenToUse 必须是字符串，否则候选被标记为非法定义", where("whenToUse")))

    # ---- 正文质量 ----
    body = raw[split["body_start"]:].strip()
    if not body:
        issues.append(_soft("S4", "SKILL.md 正文为空：加载后模型得不到任何指令", str(skill_file)))
    elif len(body) > BODY_SOFT_LIMIT:
        issues.append(_soft("S5", f"正文约 {len(body)} 字符（>{BODY_SOFT_LIMIT}），建议把细节拆到 references/ 按需读取", str(skill_file)))

    # ---- H5 目录名 == frontmatter name（DSH 目录包一致性） ----
    dir_name = path.name if kind == "directory" else path.stem
    if name and SKILL_NAME_RE.match(name) and not SKILL_NAME_RE.match(dir_name):
        issues.append(_hard("H5", f"目录/文件名 {dir_name!r} 不是 kebab-case，无法与 frontmatter name 保持一致", str(path)))
    elif name and SKILL_NAME_RE.match(name) and dir_name != name and SKILL_NAME_RE.match(dir_name):
        issues.append(_hard("H5", f"目录名 {dir_name!r} ≠ frontmatter name {name!r}（DSH 目录包要求目录名 == name；若有注册库，改名须三处同步）", str(path)))

    # ---- S6 引用资源存在性（相对技能目录 base 解析，复刻 resourceBase 语义） ----
    ref_pat = re.compile(r"(?:^|[\s`\"'(=])(?:<[^>]*>)?((?:scripts|references|assets|templates|playbooks)/[\w./一-鿿-]+)")
    for m in ref_pat.finditer(body):
        rel = m.group(1).rstrip(".,;:、。）)")
        target = (base / rel) if kind == "directory" else (base / path.stem.lstrip() / rel)
        # 扁平式的资源按惯例放 <根>/<name>/ 下；找不到再按根目录试一次
        if not target.exists() and kind == "flat":
            target = base / rel
        if not target.exists():
            issues.append(_soft("S6", f"正文引用了 {rel}，但相对技能资源基底不存在", f"{skill_file}:{_line_no(raw, split['body_start'] + m.start())}"))

    # ---- H9 scripts/*.py 语法 ----
    scripts_dir = base if kind == "flat" else path
    py_files = sorted((path / "scripts").glob("*.py")) if kind == "directory" else []
    for py in py_files:
        try:
            compile(py.read_text(encoding="utf-8"), str(py), "exec")
        except SyntaxError as exc:
            issues.append(_hard("H9", f"脚本语法错误：{exc.msg}（第 {exc.lineno} 行）", f"{py}:{exc.lineno}"))
        except (OSError, UnicodeDecodeError) as exc:
            issues.append(_soft("S7", f"无法读取脚本：{exc}", str(py)))

    # ---- S8 脚本三方依赖（try/except ImportError 可选导入降级，顶层硬依赖才告警） ----
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    local_stems = {p.stem for p in py_files} | {p.stem for p in path.glob("*.py")}
    third_party: set[str] = set()
    optional_mods: set[str] = set()
    for py in py_files:
        try:
            src = py.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        has_importerror_guard = "ImportError" in src
        for m in re.finditer(r"^([ \t]*)(?:from|import)\s+([A-Za-z_][\w.]*)", src, re.M):
            indent, mod = m.group(1), m.group(2).split(".")[0]
            if not mod or mod in stdlib or mod in local_stems or mod == "__future__":
                continue
            # 缩进导入且同文件有 ImportError 捕获：可选依赖的惯用形态，降级为可选
            if indent and has_importerror_guard:
                optional_mods.add(mod)
            else:
                third_party.add(mod)
    if third_party:
        issues.append(_soft("S8", f"脚本使用非标准库模块 {sorted(third_party)}：需在交付说明里声明依赖并确认运行容器可用，否则改走标准库", str(path / "scripts")))
    if optional_mods and not third_party:
        issues.append(_soft("S8", f"脚本含可选第三方导入 {sorted(optional_mods)}（try/ImportError 模式）：确认降级路径可用并在交付说明注明", str(path / "scripts")))

    # ---- S9 绝对路径泄漏（只抓不可移植的机器专属路径；交付说明按惯例允许写路径） ----
    # /Users/<user>、/home/<user>/ 是真实泄漏；~/<home> 与 ~/.<tool> 是 DSH 可移植安装根，不算；
    # 紧跟正则元字符（[ \ . +）的命中是校验器/脚本自身描述的模式串，排除。
    abs_pat = re.compile(
        r"(?:/Users/(?![\\[.*+])[A-Za-z0-9._-]{2,}/|/home/(?![\\[.*+])[a-z][a-z0-9_-]{2,}/"
        r"|(?<![\\\\A-Za-z0-9_])[A-Za-z]:\\\\(?![\\])[^\s'\"`,)]+)")
    scan_files = [skill_file]
    if kind == "directory":
        scan_files += sorted((path / "scripts").rglob("*")) if (path / "scripts").exists() else []
        scan_files += sorted((path / "references").rglob("*.md")) if (path / "references").exists() else []
    leaked = []
    for f in scan_files:
        if not f.is_file() or f.name == "交付说明.md":
            continue
        try:
            content = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        hits = sorted({m.group(0) for m in abs_pat.finditer(content)})
        # 技能自身安装位置与校验目标路径不算泄漏
        hits = [h for h in hits if str(path) not in h and h.rstrip("/") not in str(skill_file)]
        if hits:
            leaked.append((f, hits[:3]))
    if leaked:
        detail = "; ".join(f"{f.name}: {h}" for f, h in leaked[:3])
        issues.append(_soft("S9", f"疑似硬编码绝对路径（跨环境不可移植，改用相对路径/OUTPUT_DIR/环境变量）：{detail}", str(leaked[0][0])))

    # ---- S11 密钥泄漏 ----
    secret_pats = [
        re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
        re.compile(r"(?:ghp|gho|github_pat)_?[A-Za-z0-9_]{20,}"),
        re.compile(r"AKIA[0-9A-Z]{16}"),
        re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
        re.compile(r"eyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
        re.compile(r"(?i)(api[_-]?key|secret|token|passw(?:or)?d|access[_-]?key)\s*[:=]\s*['\"][^'\"]{12,}['\"]"),
    ]
    secret_hits = []
    for f in [skill_file] + py_files:
        if not f.is_file():
            continue
        try:
            content = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for pat in secret_pats:
            for m in pat.finditer(content):
                token = m.group(0)
                if "example" in token.lower() or "your_" in token.lower() or "xxx" in token.lower():
                    continue
                secret_hits.append((f, token[:24] + ("…" if len(token) > 24 else "")))
    if secret_hits:
        issues.append(_soft("S11", "疑似密钥/token 泄漏，发布前必须移除并改用环境变量："
                            + "; ".join(f"{f.name}:{t}" for f, t in secret_hits[:3]), str(secret_hits[0][0])))

    # ---- S12 嵌套 SKILL.md（DSH 只发现根的直接子层，深层永不被加载） ----
    if kind == "directory":
        nested = sorted(p for p in path.rglob("SKILL.md") if p != skill_file)[:3]
        if nested:
            rels = "、".join(str(p.relative_to(path)) for p in nested)
            issues.append(_soft("S12", f"子目录中还有 SKILL.md（{rels}）：DSH 不支持递归发现，这些文件永远不会被加载；"
                                "若是模板/样例请改名为 _template.md 之类或移入 assets/", str(path)))

    # ---- S13 裸 python 命令（容器常只有 python3） ----
    for m in re.finditer(r"`([^`\n]+)`", body):
        cmd = m.group(1).strip()
        if re.search(r"(?:^|[\s;&|])(?:\w+=\S+\s+)*python\s", cmd) and not re.search(r"python[23.]", cmd):
            issues.append(_soft("S13", f"命令用了裸 `python`：目标容器不一定有该别名，建议显式 python3（确认有别名可忽略）",
                                f"{skill_file}:{_line_no(raw, split['body_start'] + m.start())}"))
            break

    info = {"name": name, "kind": kind, "file": str(skill_file), "base": str(base)}

    fixed_bytes = apply_fixes(raw, fm, split, name, dir_name, kind) if fixes is not None else None
    return issues, fixes, info, fixed_bytes


# ---------------- --fix 自动修复（行级改写，保留其余字节） ----------------

def _replace_fm_line(fm_text: str, key: str, new_key: str | None, new_value: str) -> tuple[str, bool]:
    """把 `key: ...` 行替换为 `new_key: new_value`（new_key=None 表示保留键名）。返回 (text, changed)。"""
    pattern = re.compile(rf"^({re.escape(key)})\s*:.*$", re.M)
    m = pattern.search(fm_text)
    if not m:
        return fm_text, False
    key_out = new_key if new_key is not None else key
    return fm_text[:m.start()] + f"{key_out}: {new_value}" + fm_text[m.end():], True


def _yaml_bool_literal(value) -> str:
    return "true" if value else "false"


def apply_fixes(raw: str, fm: dict, split: dict, name, dir_name, kind):
    """对可安全修复项做行级改写，返回 (new_raw, applied:list[dict])；无可修返回 None。

    修复策略（保守，不做文件/目录改名）：
      F1 驼峰废弃键 → kebab 规范键（modelInvocable 取反语义）
      F2 字符串布尔 → 字面量布尔
      F3 when-to-use/when_to_use → whenToUse
      F4 name 非法 kebab → slug 化（仅当 slug 非空）
      F5 目录名合法但与 name 不一致 → frontmatter name := 目录名
    """
    fm_text = split["fm_text"]
    applied = []

    for legacy, (canon, invert) in LEGACY_INVOCATION.items():
        if legacy in fm:
            raw_val = fm[legacy]
            parsed = None
            if isinstance(raw_val, bool):
                parsed = raw_val
            elif raw_val in (1, "1") or (isinstance(raw_val, str) and raw_val.lower() in BOOL_TRUE):
                parsed = True
            elif raw_val in (0, "0") or (isinstance(raw_val, str) and raw_val.lower() in BOOL_FALSE):
                parsed = False
            if parsed is None:
                continue  # 值本身非法，交给人
            final_val = (not parsed) if invert else parsed
            # 规范键已存在时不重复插入（保留原有规范键，删除废弃行）
            if canon in fm:
                fm_text, ch = _replace_fm_line(fm_text, legacy, None, "")
                if ch:
                    fm_text = re.sub(rf"^{re.escape(legacy)}\s*:\s*\n", "", fm_text, count=1, flags=re.M)
                    applied.append({"code": "F1", "message": f"移除废弃键 {legacy}（规范键 {canon} 已存在）"})
            else:
                fm_text, ch = _replace_fm_line(fm_text, legacy, canon, _yaml_bool_literal(final_val))
                if ch:
                    applied.append({"code": "F1", "message": f"{legacy} → {canon}: {_yaml_bool_literal(final_val)}"
                                               + ("（语义已取反）" if invert else "")})

    for key in CANON_INVOCATION:
        if key in fm and not isinstance(fm[key], bool):
            result = invocation_bool_issue(fm, key)
            if result and result[0]:
                fm_text, ch = _replace_fm_line(fm_text, key, None, _yaml_bool_literal(result[1]))
                if ch:
                    applied.append({"code": "F2", "message": f"{key} 值规范化为字面量布尔"})

    for wrong in ("when-to-use", "when_to_use"):
        if wrong in fm:
            fm_text, ch = _replace_fm_line(fm_text, wrong, "whenToUse", str(fm[wrong]))
            if ch:
                applied.append({"code": "F3", "message": f"{wrong} → whenToUse（DSH 只解析驼峰键）"})

    # F5 优先：目录名合法且与 name 不一致 → name := 目录名（DSH provider 以目录名定位）
    if kind == "directory" and SKILL_NAME_RE.match(dir_name) and name and name != dir_name:
        fm_text, ch = _replace_fm_line(fm_text, "name", None, dir_name)
        if ch:
            applied.append({"code": "F5", "message": f"frontmatter name 对齐目录名 → {dir_name}（若宿主有注册库记录，需同步）"})
    # F4：name 非法 kebab → slug 化
    elif name and not SKILL_NAME_RE.match(name):
        slug = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-")
        if slug and slug != name:
            fm_text, ch = _replace_fm_line(fm_text, "name", None, slug)
            if ch:
                applied.append({"code": "F4", "message": f"name 规范化 {name!r} → {slug!r}（目录名若不一致请手动改目录）"})

    if not applied:
        return None
    new_raw = raw[:split["fm_start"]] + fm_text + raw[split["fm_start"] + len(split["fm_text"]):]
    return new_raw, applied


# ---------------- 根目录批量发现 ----------------

def discover_root(root: Path):
    """复刻 DSH 根扫描：直接子目录（含任意内容，SKILL.md 缺失后续校验会报）+ 直接 .md 文件。"""
    entries = []
    for child in sorted(root.iterdir()):
        if child.name.startswith("."):
            continue
        if child.is_dir():
            entries.append(child)
        elif child.name.endswith(".md"):
            entries.append(child)
    return entries


# ---------------- CLI ----------------

def run_one(path: Path, do_fix: bool):
    issues, fixes, info, fixed = validate_skill(path)
    if do_fix and fixed:
        new_raw, applied = fixed
        target = path / "SKILL.md" if path.is_dir() else path
        target.write_text(new_raw, encoding="utf-8")
        # 修复后重新校验
        issues, fixes, info, _ = validate_skill(path)
        return issues, info, applied
    return issues, info, []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="DSH 技能包规范校验器")
    parser.add_argument("paths", nargs="+", help="技能目录 / 扁平 .md / 技能根目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON（供程序消费）")
    parser.add_argument("--fix", action="store_true", help="自动修复可安全修复项（仅改 SKILL.md frontmatter，不改文件名/目录名）")
    parser.add_argument("--strict", action="store_true", help="软告警也计入失败（发版门禁用）")
    args = parser.parse_args(argv)

    results = []
    any_hard = any_soft = False
    for p in args.paths:
        path = Path(p).resolve()
        if not path.exists():
            print(f"错误：路径不存在 {path}", file=sys.stderr)
            return 2
        if path.is_dir() and not (path / "SKILL.md").exists():
            children = [c for c in discover_root(path)
                        if c.is_dir() or c.name.endswith(".md")]
            skills = [c for c in children if c.name != "SKILL.md" and (
                (c.is_dir() and (c / "SKILL.md").exists()) or (c.is_file() and c.name.endswith(".md")))]
            # 目录包的判定交给 validate_skill 本身（无 SKILL.md 的目录报 H1）
            scan = [c for c in children if c.is_dir() or c.name.endswith(".md")]
            if not scan:
                print(f"错误：{path} 下没有可发现的技能（目录包或扁平 .md）", file=sys.stderr)
                return 2
            _ = skills
            for child in scan:
                issues, info, applied = run_one(child, args.fix)
                results.append({"path": str(child), "issues": issues, "info": info, "fixes": applied})
        else:
            issues, info, applied = run_one(path, args.fix)
            results.append({"path": str(path), "issues": issues, "info": info, "fixes": applied})

    for r in results:
        for it in r["issues"]:
            if it["level"] == "hard":
                any_hard = True
            elif it["level"] == "soft":
                any_soft = True

    if args.json:
        verdict = "FAIL" if any_hard else ("WARN" if any_soft else "OK")
        print(json.dumps({"verdict": verdict, "strict": args.strict, "skills": results},
                         ensure_ascii=False, indent=2))
    else:
        for r in results:
            info = r["info"] or {}
            label = info.get("name") or Path(r["path"]).name
            hard = [i for i in r["issues"] if i["level"] == "hard"]
            soft = [i for i in r["issues"] if i["level"] == "soft"]
            status = "✗ FAIL" if hard else ("⚠ WARN" if soft else "✓ PASS")
            print(f"\n[{status}] {label}  ({r['path']})")
            for f in r["fixes"]:
                print(f"  [已修复 {f['code']}] {f['message']}")
            for i in hard:
                print(f"  ✗ {i['code']} {i['message']}")
                print(f"      @ {i['where']}")
            for i in soft:
                print(f"  ⚠ {i['code']} {i['message']}")
        total_hard = sum(1 for r in results for i in r["issues"] if i["level"] == "hard")
        total_soft = sum(1 for r in results for i in r["issues"] if i["level"] == "soft")
        print(f"\n共校验 {len(results)} 个技能：硬失败 {total_hard}，软告警 {total_soft}。")
        if any_hard:
            print("硬失败的技能会被 DSH 整文件忽略——修复后才能被发现/加载。")
        elif any_soft:
            print("无硬失败；软告警不阻断加载，但影响触发率与可移植性，发版前建议清零（--strict 可强制）。")
    return 1 if (any_hard or (args.strict and any_soft)) else 0


if __name__ == "__main__":
    sys.exit(main())
