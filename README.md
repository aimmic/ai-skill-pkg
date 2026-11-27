# AI Skill Package

本仓库按用途归类 Skill。BPM 分类位于 `skills/bpm/`，包含适用于 Codex、Cursor 和 Claude Code 的两个 XML Skill。

| Skill | 用途 |
| --- | --- |
| `bpm-export-xml` | 导出 BPM 表单、页面和规则的 XML。表单和页面同时生成 HTML 开发文件。 |
| `bpm-import-xml` | 预览并同步已有 BPM 页面或表单的正文和脚本，支持备份和版本冲突检查。 |

## 安装 BPM Skills

需要 Git 和 Python 3.9 或更高版本。安装、导入和导出脚本均使用 Python 标准库。

```sh
git clone https://github.com/aimmic/ai-skill-pkg.git
cd ai-skill-pkg
python skills/bpm/install_bpm_skills.py --skill all --scope user --codex-layout codex --dry-run
python skills/bpm/install_bpm_skills.py --skill all --scope user --codex-layout codex
```

`--skill export` 或 `--skill import` 可只安装其中一个。`--tool codex`、`--tool cursor` 或 `--tool claude` 可指定工具。Codex 使用 `.agents/skills` 布局时，省略 `--codex-layout codex` 或改为 `--codex-layout agents`。

装到指定业务项目时，从本仓库运行下列命令，将路径替换为实际项目根目录。项目级安装会补齐 `aicoding` 下的备份目录忽略规则。

```sh
python skills/bpm/install_bpm_skills.py --project-root "<BPM 项目根目录>" --dry-run
python skills/bpm/install_bpm_skills.py --project-root "<BPM 项目根目录>"
```

以后在本仓库执行 `git pull`，然后用原来的安装参数加 `--update`。可以先加 `--dry-run` 看待更新文件。

从旧版升级时，将原命令中的脚本路径改为 `skills/bpm/install_bpm_skills.py`，安装参数可继续沿用。

## 配置和调用

1. 将各 Skill 的 `config/config.example.json` 复制到 `~/.config/<Skill名>/config.json`，把 `base_url` 改为自己的 BPM 应用地址。也可以通过 `--config` 指定本机配置文件。
2. WebService 模式下，将 `config/credentials.example.json` 复制到生效配置同目录的 `credentials.json`，填写本机凭据。HTTP 模式的认证设置见各 Skill 的配置说明。
3. 如果 BPM 服务端尚未部署相应规则，从仓库的 `skills/bpm/<Skill名>/assets/` 获取 Java 规则源码，并按部署说明在目标 BPM 环境部署。
4. 在 Codex 中显式使用 `$bpm-export-xml` 或 `$bpm-import-xml`。在 Cursor、Claude Code 中使用对应的 `/bpm-export-xml` 或 `/bpm-import-xml`。导入时先执行预览，再确认是否写入。

详细说明见 [导出配置与部署](skills/bpm/bpm-export-xml/references/setup.md) 和 [导入配置与部署](skills/bpm/bpm-import-xml/references/setup.md)。
