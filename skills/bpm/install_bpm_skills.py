#!/usr/bin/env python3
"""Install the BPM XML skills from this repository into Codex, Cursor, or Claude Code."""

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


SKILLS_ROOT = Path(__file__).resolve().parent
SKILLS = {
    "export": ("bpm-export-xml", "R_S001_BExportXml.java"),
    "import": ("bpm-import-xml", "R_S001_BImportXml.java"),
}
EXCLUDED_FILES = {"config/credentials.json", "config/cookie.txt"}
CODEX_METADATA = Path("agents/openai.yaml")
CONFIG_FILE = Path("config/config.json")
TRANSPORT_FILE = Path("scripts/bpm_transport.py")
SHARED_TRANSPORT = SKILLS_ROOT / "shared" / TRANSPORT_FILE.name
SHARED_CREDENTIAL = Path(".config/bpm/credentials.json")
HOME_CREDENTIAL_SETTING = b'"credentials_file": "~/.config/bpm/credentials.json"'
# Installed config is at <project>/<tool>/skills/<skill>/config/config.json.
PROJECT_CREDENTIAL_SETTING = b'"credentials_file": "../../../../.config/bpm/credentials.json"'
PROJECT_IGNORE_RULES = (
    b"**/aicoding/**/.bpm-export/",
    b"**/aicoding/**/.bpm-import/",
    b"/.config/bpm/credentials.json",
)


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


def package_files(source, server_rule):
    files = {}
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if (relative == TRANSPORT_FILE or "__pycache__" in relative.parts or path.suffix == ".pyc"
                or relative.as_posix().casefold() in EXCLUDED_FILES):
            continue
        if path.is_symlink():
            raise ValueError("Skill 源包不应包含符号链接：" + str(path))
        if path.is_file():
            files[relative] = path
    rule_path = Path("assets", server_rule)
    if Path("SKILL.md") not in files:
        raise ValueError("Skill 源包不完整：" + str(source))
    files.pop(rule_path, None)
    if SHARED_TRANSPORT.parent.is_symlink() or SHARED_TRANSPORT.is_symlink() or not SHARED_TRANSPORT.is_file():
        raise ValueError("共享模块缺失或文件类型无效：" + str(SHARED_TRANSPORT))
    files[TRANSPORT_FILE] = SHARED_TRANSPORT
    return dict(sorted(files.items()))


def plan_copies(source, target, files, update, project_config):
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("目标目录不能与源目录重叠：" + str(target))
    directories = {target, *target.parents}
    for relative in files:
        directories.update((target / relative).parents)
    for directory in sorted(directories):
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError("目标目录必须是普通目录：" + str(directory))

    changes = []
    for relative, source_file in files.items():
        destination = target / relative
        exists = destination.exists()
        if destination.is_symlink() or (exists and not destination.is_file()):
            raise ValueError("目标文件类型冲突：" + str(destination))
        if not exists:
            changes.append((relative, "add"))
        elif destination.read_bytes() != (
            project_config if relative == CONFIG_FILE and project_config is not None
            else source_file.read_bytes()
        ):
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
    missing = [rule for rule in PROJECT_IGNORE_RULES if rule not in existing_lines]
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


def project_credential_plan(project_root, user_home):
    home = Path(user_home).expanduser().resolve() if user_home else Path.home()
    source = home / SHARED_CREDENTIAL
    target = project_root / SHARED_CREDENTIAL
    for path in (target.parent.parent, target.parent, target):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        expected_type = stat.S_ISREG if path == target else stat.S_ISDIR
        if (not expected_type(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("项目凭据路径必须使用普通目录和文件：" + str(path))
    action = "preserve" if target.is_file() else "copy" if source.is_file() else "missing"
    return source, target, action


def copy_project_credential(source, target, project_root):
    if any((root / ".git").exists() for root in (project_root, *project_root.parents)):
        result = subprocess.run(["git", "-C", str(project_root), "check-ignore", "-q", "--",
                                 SHARED_CREDENTIAL.as_posix()], check=False)
        if result.returncode != 0:
            raise ValueError("项目凭据路径未被 Git 忽略，请检查跟踪状态和忽略规则：" + str(target))
    credential = source.read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as output_file:
            output_file.write(credential)
    except OSError:
        target.unlink()
        raise


def install(selected, roots, *, project_root=None, user_home=None, update=False, dry_run=False):
    plans = []
    for selection in selected:
        skill, server_rule = SKILLS[selection]
        source = (SKILLS_ROOT / skill).resolve()
        files = package_files(source, server_rule)
        project_config = None
        if project_root is not None:
            config = (source / CONFIG_FILE).read_bytes()
            if config.count(HOME_CREDENTIAL_SETTING) != 1:
                raise ValueError("Skill 源包的默认凭据配置无效：" + str(source / CONFIG_FILE))
            project_config = config.replace(HOME_CREDENTIAL_SETTING, PROJECT_CREDENTIAL_SETTING)
        files_without_codex_metadata = {relative: path for relative, path in files.items()
                                        if relative != CODEX_METADATA}
        for tool, root in roots.items():
            target = root / skill
            tool_files = files if tool == "codex" else files_without_codex_metadata
            changes = plan_copies(source, target, tool_files, update, project_config)
            plans.append((tool, target, tool_files, changes, project_config))

    summary = {"status": "planned" if dry_run else "ok", "installations": []}
    if project_root is not None:
        source_credential, target_credential, action = project_credential_plan(project_root, user_home)
        summary["gitignore"] = update_project_gitignore(project_root, dry_run)
        summary["credential"] = {"path": str(target_credential), "action": action}
        if action == "copy" and not dry_run:
            copy_project_credential(source_credential, target_credential, project_root)
    for tool, target, tool_files, changes, project_config in plans:
        if not dry_run:
            for relative, action in changes:
                destination = target / relative
                source_file = tool_files[relative]
                destination.parent.mkdir(parents=True, exist_ok=True)
                if relative == CONFIG_FILE and project_config is not None:
                    if destination.is_symlink():
                        raise ValueError("目标文件类型冲突：" + str(destination))
                    with destination.open("xb" if action == "add" else "wb") as output_file:
                        output_file.write(project_config)
                elif action == "add":
                    with source_file.open("rb") as input_file, destination.open("xb") as output_file:
                        shutil.copyfileobj(input_file, output_file)
                    shutil.copystat(source_file, destination)
                else:
                    if destination.is_symlink():
                        raise ValueError("目标文件类型冲突：" + str(destination))
                    shutil.copy2(source_file, destination)
        summary["installations"].append({
            "tool": tool,
            "skill": target.name,
            "path": str(target),
            "files": len(tool_files),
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
    parser.add_argument("--user-home", help="指定用户目录，用于用户级目标或项目凭据来源")
    parser.add_argument("--update", action="store_true", help="允许覆盖本包内的同名文件，保留目标目录中的额外文件")
    parser.add_argument("--dry-run", action="store_true", help="仅检查并列出文件和 Git 忽略规则的变更")
    args = parser.parse_args(argv)
    try:
        project_root = resolve_project_root(args.project_root) if args.scope == "project" else None
        roots = tool_roots(args.tool, project_root, args.codex_layout, args.user_home)
        selected = SKILLS if args.skill == "all" else (args.skill,)
        summary = install(selected, roots, project_root=project_root, user_home=args.user_home,
                          update=args.update, dry_run=args.dry_run)
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "error", "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
