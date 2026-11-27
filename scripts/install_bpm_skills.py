#!/usr/bin/env python3
"""Install the BPM XML skills from this repository into Codex, Cursor, or Claude Code."""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


SKILLS_ROOT = Path(__file__).resolve().parents[1] / "skills" / "bpm"
SKILLS = {
    "export": ("bpm-export-xml", "R_S001_BExportXml.java"),
    "import": ("bpm-import-xml", "R_S001_BImportXml.java"),
}
EXCLUDED_FILES = {"config/credentials.json", "config/cookie.txt"}
CODEX_METADATA = Path("agents/openai.yaml")
BACKUP_IGNORE_RULES = (b"**/aicoding/**/.bpm-export/", b"**/aicoding/**/.bpm-import/")


def resolve_project_root(value):
    if not value:
        raise ValueError("项目安装需要 --project-root。")
    root = Path(value).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("项目目录不存在：" + str(root))
    return root


def tool_roots(tool, project_root, codex_layout, user_home):
    root = project_root
    if root is None:
        root = Path(user_home).expanduser().resolve() if user_home else Path.home()
    codex = root / (".agents" if codex_layout == "agents" else ".codex") / "skills"
    if project_root is None and codex_layout == "codex" and not user_home and os.environ.get("CODEX_HOME"):
        codex = Path(os.environ["CODEX_HOME"]).expanduser().resolve() / "skills"
    roots = {"codex": codex, "cursor": root / ".cursor" / "skills", "claude": root / ".claude" / "skills"}
    return roots if tool == "all" else {tool: roots[tool]}


def package_files(source, required_rule):
    files = []
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if ("__pycache__" in relative.parts or path.suffix == ".pyc"
                or relative.as_posix().casefold() in EXCLUDED_FILES):
            continue
        if path.is_symlink():
            raise ValueError("Skill 源包不应包含符号链接：" + str(path))
        if path.is_file():
            files.append(relative)
    rule_path = Path("assets", required_rule)
    if Path("SKILL.md") not in files or rule_path not in files:
        raise ValueError("Skill 源包不完整：" + str(source))
    return sorted(relative for relative in files if relative != rule_path)


def plan_copies(source, target, files, update):
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("目标目录不能与源目录重叠：" + str(target))
    directories = {target, *target.parents}
    for relative in files:
        directories.update((target / relative).parents)
    for directory in sorted(directories):
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError("目标目录必须是普通目录：" + str(directory))

    changes = []
    for relative in files:
        destination = target / relative
        exists = destination.exists()
        if destination.is_symlink() or (exists and not destination.is_file()):
            raise ValueError("目标文件类型冲突：" + str(destination))
        if not exists:
            changes.append((relative, "add"))
        elif destination.read_bytes() != (source / relative).read_bytes():
            if not update:
                raise ValueError("目标已有不同内容，需显式 --update：" + str(destination))
            changes.append((relative, "update"))
    return changes


def update_project_gitignore(project_root, dry_run):
    path = project_root / ".gitignore"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(".gitignore 必须是普通文件：" + str(path))
    existing = path.read_bytes() if path.exists() else b""
    existing_lines = existing.removeprefix(b"\xef\xbb\xbf").splitlines()
    missing = [rule for rule in BACKUP_IGNORE_RULES if rule not in existing_lines]
    if missing and not dry_run:
        newline = b"\r\n" if b"\r\n" in existing else b"\n"
        separator = newline if existing_lines and not existing.endswith(b"\n") else b""
        temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".gitignore.", delete=False)
        temp_path = Path(temp.name)
        try:
            with temp:
                temp.write(existing + separator + newline.join(missing) + newline)
            if path.exists():
                shutil.copymode(path, temp_path)
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)
    return {"path": str(path), "rules": [rule.decode("ascii") for rule in missing]}


def install(selected, roots, *, project_root=None, update=False, dry_run=False):
    plans = []
    for selection in selected:
        skill, required_rule = SKILLS[selection]
        source = (SKILLS_ROOT / skill).resolve()
        files = package_files(source, required_rule)
        files_without_codex_metadata = [relative for relative in files if relative != CODEX_METADATA]
        for tool, root in roots.items():
            target = root / skill
            tool_files = files if tool == "codex" else files_without_codex_metadata
            changes = plan_copies(source, target, tool_files, update)
            plans.append((tool, source, target, len(tool_files), changes))

    summary = {"status": "planned" if dry_run else "ok", "installations": []}
    if project_root is not None:
        summary["gitignore"] = update_project_gitignore(project_root, dry_run)
    for tool, source, target, count, changes in plans:
        if not dry_run:
            for relative, action in changes:
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                if action == "add":
                    with (source / relative).open("rb") as input_file, destination.open("xb") as output_file:
                        shutil.copyfileobj(input_file, output_file)
                    shutil.copystat(source / relative, destination)
                else:
                    if destination.is_symlink():
                        raise ValueError("目标文件类型冲突：" + str(destination))
                    shutil.copy2(source / relative, destination)
        summary["installations"].append({
            "tool": tool,
            "skill": target.name,
            "path": str(target),
            "files": count,
            "changes": [{"path": relative.as_posix(), "action": action} for relative, action in changes],
        })
    return summary


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="从仓库安装 BPM XML Skill 到 Codex、Cursor、Claude Code。")
    parser.add_argument("--skill", choices=["all", *SKILLS], default="all", help="选择导出、导入或两者，默认为 all")
    parser.add_argument("--tool", choices=["all", "codex", "cursor", "claude"], default="all")
    parser.add_argument("--scope", choices=["user", "project"], default="project", help="默认项目级安装，用户级安装使用 user")
    parser.add_argument("--project-root", help="项目级安装目标目录，必填")
    parser.add_argument("--codex-layout", choices=["agents", "codex"], default="agents")
    parser.add_argument("--user-home", help="指定用户目录，用于迁移或隔离验证")
    parser.add_argument("--update", action="store_true", help="允许覆盖本包内的同名文件，保留目标目录中的额外文件")
    parser.add_argument("--dry-run", action="store_true", help="仅检查并列出文件和 Git 忽略规则的变更")
    args = parser.parse_args(argv)
    try:
        project_root = resolve_project_root(args.project_root) if args.scope == "project" else None
        roots = tool_roots(args.tool, project_root, args.codex_layout, args.user_home)
        selected = SKILLS if args.skill == "all" else (args.skill,)
        summary = install(selected, roots, project_root=project_root, update=args.update, dry_run=args.dry_run)
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "error", "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
