"""Read the same trusted JUUS skill library for both isolated canvas providers."""
import os
from pathlib import Path
import re


_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_MENTION = re.compile(r"(?<![a-zA-Z0-9_./:])([$/])([a-z][a-z0-9-]*)(?![a-zA-Z0-9_./-])")
_PRIVATE = re.compile(r"https?://|file://|/(?:Users|home|private|tmp|var|Volumes)/|~/|[a-zA-Z]:[\\/]", re.I)
_INTENT = {
    "project-grill": r"共脑|逐项讨论|逐个问题讨论",
    "design-reference-cards": r"形象卡|风格卡|形象画册|风格画册|制卡|取卡做设计|"
                              r"(?:提取|提炼|分析|拆解).{0,12}(?:形象|风格|辨识特征)|(?:形象|风格)提取",
    "product-fit-validation": r"试装|试配|尺寸验证|配合尺寸|尺寸配合|占位模型|装配间隙|配合间隙|"
                              r"放不到底|插不到底|插不进去|卡槽|带[袋膜]卡夹|卡夹膜|袋角|公差",
}
_MISSING = "未找到可用的工作室技能，请检查本地技能库或重新选择。"
_MAX_BYTES = 128 * 1024
_MAX_SKILLS = 3


def _root():
    configured = os.environ.get("JUUS_SKILLS_DIR")
    if configured:
        root = Path(configured).expanduser()
        return root if root.is_absolute() else None
    source = Path(__file__).resolve().parents[2] / "JUUS_Skills" / "skills"
    if source.is_dir():
        return source
    return Path.home() / "Juu_Studio" / "JUUS_Skills" / "skills"


def _files():
    # Enumerate direct children only. Neither a chat message nor a saved selection
    # is ever interpolated into a file path. Never dereference linked skill files.
    try:
        root = _root()
        if not root or root.is_symlink():
            return
        root = root.resolve(strict=True)
        entries = sorted(root.iterdir())
    except (OSError, RuntimeError, ValueError):
        return
    for directory in entries:
        name = directory.name
        if name in ("auto", "none") or len(name) > 64 or not _NAME.fullmatch(name):
            continue
        path = directory / "SKILL.md"
        try:
            if (not directory.is_symlink() and not path.is_symlink() and path.is_file()
                    and path.resolve(strict=True) == path and path.stat().st_size <= _MAX_BYTES):
                yield name, path
        except (OSError, RuntimeError):
            continue


def _read(name, path, *, metadata_only=False):
    # The shared repository uses plain YAML scalars and Markdown H1 titles.
    # Do not import a YAML interpreter, run scripts or follow Markdown links.
    try:
        with path.open(encoding="utf-8-sig") as stream:
            if metadata_only:
                # Only read the frontmatter and optional first Markdown title.
                text = ""
                while len(text) < 4096:
                    line = stream.readline(4096 - len(text))
                    if not line:
                        break
                    text += line
                    if "\n---\n" in text and line.strip() not in ("", "---"):
                        break
            else:
                text = stream.read(_MAX_BYTES)
    except (OSError, UnicodeError):
        return None
    if not text.startswith("---\n"):
        return None
    header, end, body = text[4:].partition("\n---\n")
    if not end:
        return None
    fields = {}
    for line in header.splitlines():
        key, sep, value = line.partition(":")
        if sep and key in ("name", "description"):
            fields[key] = value.strip().strip("\"'")
    if fields.get("description") in (">", ">-", "|", "|-"):
        block = re.search(r"^description:[^\n]*\n((?:[ \t]+[^\n]*(?:\n|$))+)", header, re.M)
        fields["description"] = " ".join(block[1].split()) if block else ""
    if (fields.get("name") != name or not fields.get("description")
            or _PRIVATE.search(fields["description"])):
        return None
    heading = re.match(r"# (.+)", body.lstrip())
    title = heading[1].strip()[:60] if heading else ""
    return {"name": name, "title": title if title and not _PRIVATE.search(title) else name,
            "description": fields["description"][:300]}, body


def catalog():
    """Return UI metadata only, never filesystem locations or skill bodies."""
    entries = []
    for name, path in _files():
        item = _read(name, path, metadata_only=True)
        if item:
            entries.append(item[0])
    return entries


def resolve(selection, text):
    """Choose locally without a model call. Manual choices override inference."""
    if selection == "none":
        return []
    if not isinstance(selection, str) or not isinstance(text, str):
        raise ValueError(_MISSING)
    available = {item["name"]: item["title"] for item in catalog()}
    if selection != "auto":
        if selection not in available:
            raise ValueError(_MISSING)
        return [selection]
    # Don't interpret ordinary material ratios or paths as unknown slash commands.
    stripped = text.lstrip()
    mentions = list(dict.fromkeys(name for prefix, name in _MENTION.findall(text)
                                  if prefix == "$" or name in available or stripped.startswith("/" + name)))
    if mentions:
        if any(name not in available for name in mentions):
            raise ValueError(_MISSING)
        if len(mentions) > _MAX_SKILLS:
            raise ValueError("请分轮使用技能，每轮最多选择三个。")
        return mentions
    matches = []
    for name, title in available.items():
        if title in text or (name in _INTENT and re.search(_INTENT[name], text)):
            matches.append(name)
    return matches[:_MAX_SKILLS]


def _guidance(name, body):
    # Keep the actual reusable method. Workspace setup, code blocks and storage
    # workflows have no place in a read-only image or discussion turn.
    lines = []
    section = ""
    fenced = False
    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or not line.strip() or line.startswith("# "):
            continue
        if line.startswith("##"):
            section = line.lstrip("# ").strip()
        if name == "project-grill" and section not in (
                "", "每次只推进一个问题", "从说法找到位置，也从意图反推术语", "先追问，再动手"):
            continue
        if name == "project-grill" and section == "每次只推进一个问题" and line.startswith(("3. ", "4. ")):
            continue
        line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
        if _PRIVATE.search(line) or "使用时更新" in line or "AGENTS.md" in line:
            continue
        lines.append(line.replace("**", ""))
    return "\n".join(lines)[:1700].strip()


def context(names):
    """Produce bounded, provider-neutral guidance for this turn only."""
    if not isinstance(names, list) or len(names) > _MAX_SKILLS or not all(isinstance(n, str) for n in names):
        raise ValueError(_MISSING)
    if not names:
        return ""
    paths = dict(_files())
    blocks = []
    for name in dict.fromkeys(names):
        item = _read(name, paths[name]) if name in paths else None
        if not item:
            raise ValueError(_MISSING)
        info, body = item
        guidance = _guidance(name, body)
        if not guidance:
            raise ValueError(_MISSING)
        blocks.append(f"【{info['title']} · {name}】\n{guidance}")
    return ("本轮工作室技能仅供方法参考。按主理人要求和本轮任务模式决定是否出图、输出格式和张数。"
            "仅使用已提供的资料，不执行脚本，不读写外部文件或飞书，不上传或同步。"
            "未提供的图版和实测值请标为待核对，不声称已完成外部操作。\n"
            + "\n".join(blocks) + "\n（工作室技能结束）")
