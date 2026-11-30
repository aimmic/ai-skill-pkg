# AI Skill Package

本仓库按用途归类 Skill。BPM 分类位于 `skills/bpm/`，包含适用于 Codex、Cursor 和 Claude Code 的两个 XML Skill。

| Skill | 用途 |
| --- | --- |
| `bpm-export-xml` | 导出 BPM 表单、页面和规则的 XML。表单和页面同时生成 HTML 开发文件。 |
| `bpm-import-xml` | 预览并同步已有 BPM 页面或表单的正文和脚本，支持备份和版本冲突检查。 |

## 安装 BPM Skills

使用 Git 克隆本仓库，或在 GitHub 仓库页面选择 **Code → Download ZIP** 并解压。下面的安装命令都从 `ai-skill-pkg` 源码目录运行。

```sh
git clone https://github.com/aimmic/ai-skill-pkg.git
cd ai-skill-pkg
```

### 有 Python 环境

使用统一安装器 `skills/bpm/install_bpm_skills.py`。需要 Python 3.9 或更高版本。Windows 使用 `python --version` 检查版本，Linux 使用 `python3 --version`。安装、导入和导出脚本均使用 Python 标准库，无需 `pip install`。

#### 安装到用户目录

下列命令为 Codex、Cursor 和 Claude Code 安装两个 Skill。每组第一条只预览，确认输出中的目标目录后再执行第二条。Codex 默认使用 `.agents/skills`。如果使用 `.codex/skills`，将 `--codex-layout agents` 改为 `--codex-layout codex`。

**Windows（PowerShell）**

```powershell
python skills/bpm/install_bpm_skills.py --scope user --codex-layout agents --dry-run
python skills/bpm/install_bpm_skills.py --scope user --codex-layout agents
```

**Linux**

```bash
python3 skills/bpm/install_bpm_skills.py --scope user --codex-layout agents --dry-run
python3 skills/bpm/install_bpm_skills.py --scope user --codex-layout agents
```

#### 安装到指定项目

将示例路径换成实际 BPM 项目根目录。在命令末尾加 `--dry-run` 可以先预览。项目级安装会为项目根目录的 `.gitignore` 补齐备份目录和项目凭据的忽略规则。

**Windows（PowerShell）**

```powershell
python skills/bpm/install_bpm_skills.py --scope project --project-root "D:\work\bpm-project"
```

**Linux**

```bash
python3 skills/bpm/install_bpm_skills.py --scope project --project-root "$HOME/work/bpm-project"
```

#### 安装参数与更新

| 参数 | 说明 |
| --- | --- |
| `--skill` | 可选 `all`、`export`、`import`，默认安装两个 Skill。 |
| `--tool` | 可选 `all`、`codex`、`cursor`、`claude`，默认安装到三种工具的目录。 |
| `--scope` | 可选 `project`、`user`，默认为项目级。 |
| `--project-root <目录>` | 项目级安装必填。 |
| `--codex-layout` | 可选 `agents`、`codex`，默认使用 `agents`。对应目录见下表。 |
| `--user-home <目录>` | 用户级安装使用指定目录作为安装目标的主目录。项目级安装使用该目录查找共享凭据。 |
| `--dry-run` | 预览待新增或更新的文件，以及项目级安装需补齐的忽略规则。 |
| `--update` | 允许覆盖内容不同的同名文件，保留目标中的额外文件和已有认证文件。 |

更新时，在克隆的源码目录执行 `git pull`，或重新下载并解压 ZIP。沿用原来的安装参数并加 `--update`，可同时加 `--dry-run` 预览。若修改过安装目录里的 `config/config.json`，更新前先备份，或按下文将自定义配置放到独立的本机配置目录。旧版安装命令可将脚本路径改为 `skills/bpm/install_bpm_skills.py`，继续沿用原参数。

### 无 Python 环境

可以用 PowerShell 脚本自动安装，也可以手动复制 Skill 文件。**实际执行 XML 导入和导出时，仍需要 Python 3.9+。**

#### 方式一：使用 PowerShell 安装脚本

Windows 使用 Windows PowerShell 5.1 或 PowerShell 7，Linux 使用已安装的 PowerShell 7（`pwsh`）。从 `ai-skill-pkg` 源码根目录运行。示例默认安装两个 Skill 到 Codex、Cursor 和 Claude Code。

每组第一条命令预览目标目录和变更清单，第二条命令正式安装。核对预览结果后，再运行对应的安装命令。安装到项目时，将 `-ProjectRoot` 换成实际的 BPM 项目根目录。

**Windows**

```powershell
# 安装到用户目录
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Scope user -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Scope user

# 安装到指定项目
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -ProjectRoot "D:\work\bpm-project" -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -ProjectRoot "D:\work\bpm-project"
```

使用 PowerShell 7 时，可将 `powershell.exe` 换成 `pwsh.exe`。`-ExecutionPolicy Bypass` 只作用于本次启动的 PowerShell 进程。

**Linux**

```bash
# 安装到用户目录
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Scope user -DryRun
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Scope user

# 安装到指定项目
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -ProjectRoot "$HOME/work/bpm-project" -DryRun
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -ProjectRoot "$HOME/work/bpm-project"
```

| PowerShell 参数 | 说明 |
| --- | --- |
| `-Skill` | 可选 `all`、`export`、`import`，默认安装两个 Skill。 |
| `-Tool` | 可选 `all`、`codex`、`cursor`、`claude`，默认安装到三种工具的目录。 |
| `-Scope` | 可选 `project`、`user`，默认安装到项目目录。 |
| `-ProjectRoot <目录>` | 项目级安装必填。 |
| `-CodexLayout` | 默认 `agents`，使用 `.codex/skills` 时指定 `-CodexLayout codex`。用户级 `codex` 布局支持 `CODEX_HOME`。 |
| `-UserHome <目录>` | 指定用户级安装的主目录，或项目级安装的共享凭据来源。 |
| `-DryRun` | 仅预览文件和 `.gitignore` 的变更。 |
| `-Update` | 允许覆盖内容不同的同名文件，保留已配置的认证文件和目标目录中的额外文件。 |

项目级安装会补齐项目根目录的 `.gitignore` 规则。更新时先执行 `git pull` 或重新下载 ZIP，再沿用原参数并加 `-Update`。可以先同时加 `-DryRun` 预览。 如果修改过安装目录里的 `config/config.json`，更新前先备份，或把自定义配置放到独立的本机配置目录。

#### 方式二：手动复制文件

Windows 和 Linux 都可以通过文件管理器或终端操作。

1. 按下表选择目标工具和安装范围。`~` 代表当前用户主目录，`<项目根目录>` 代表 BPM 项目根目录。Codex 选择实际使用的一种布局即可。

   | 工具 | 用户级目录 | 项目级目录 |
   | --- | --- | --- |
   | Codex（`agents` 布局） | `~/.agents/skills/` | `<项目根目录>/.agents/skills/` |
   | Codex（`codex` 布局） | `~/.codex/skills/`，设置 `CODEX_HOME` 时使用其下的 `skills/` | `<项目根目录>/.codex/skills/` |
   | Cursor | `~/.cursor/skills/` | `<项目根目录>/.cursor/skills/` |
   | Claude Code | `~/.claude/skills/` | `<项目根目录>/.claude/skills/` |

2. 在解压或克隆后的 `ai-skill-pkg` 源码目录中，找到要安装的 Skill。只安装一个时选对应的一行，安装两个时按两行操作。表中的 `<目标目录>` 是第 1 步选定的 `skills` 目录。

   | 要安装的功能 | 源目录 | 在目标目录下创建的子目录 |
   | --- | --- | --- |
   | 导出 XML | `skills/bpm/bpm-export-xml/` | `<目标目录>/bpm-export-xml/` |
   | 导入 XML | `skills/bpm/bpm-import-xml/` | `<目标目录>/bpm-import-xml/` |

3. 打开选中的源目录，把下列文件复制到第 2 步创建的同名子目录，并保留路径层级。例如，导出 Skill 的入口文件放在 `<目标目录>/bpm-export-xml/SKILL.md`。

   - `SKILL.md`
   - `scripts/` 目录下的所有 `.py` 文件，放到目标的 `scripts/` 中。
   - `references/` 整个目录。
   - `config/` 中的 `config.json`、`config.example.json` 和 `credentials.example.json`，放到目标的 `config/` 中。
   - 安装到 Codex 时，额外复制 `agents/openai.yaml`，放到目标的 `agents/` 中。

   复制完成后，按 [配置和调用](#配置和调用) 在本机准备 `credentials.json` 或 `cookie.txt`。

4. 安装到项目时，在项目根目录的 `.gitignore` 中补齐以下规则。用户级安装可跳过这一步。

   ```gitignore
   **/aicoding/**/.bpm-export/
   **/aicoding/**/.bpm-import/
   /.config/bpm/credentials.json
   ```

5. 手动更新时，从新版本源码复制上述文件。覆盖已有文件前先检查差异，保留已有的认证文件和自定义配置。

## 配置和调用

1. 将各 Skill 的 `config/config.example.json` 复制到 `~/.config/<Skill名>/config.json`，把 `base_url` 改为自己的 BPM 应用地址。也可以通过 `--config` 指定本机配置文件。
2. WebService 模式下，用户级安装默认使用 `~/.config/bpm/credentials.json`。项目级安装将两个 Skill 指向项目根目录下的 `.config/bpm/credentials.json`，首次从用户目录复制凭据，后续安装和更新保留已有的项目凭据。若源文件不存在，安装完成后可按 `config/credentials.example.json` 在项目中配置凭据。自定义配置通过 `credentials_file` 指定实际路径。HTTP 模式的认证设置见各 Skill 的配置说明。
3. 如果 BPM 服务端尚未部署相应规则，从仓库的 `skills/bpm/<Skill名>/assets/` 获取 Java 规则源码，并按部署说明在目标 BPM 环境部署。
4. 在 Codex 中显式使用 `$bpm-export-xml` 或 `$bpm-import-xml`。在 Cursor、Claude Code 中使用对应的 `/bpm-export-xml` 或 `/bpm-import-xml`。导入时先执行预览，再确认是否写入。

详细说明见 [导出配置与部署](skills/bpm/bpm-export-xml/references/setup.md) 和 [导入配置与部署](skills/bpm/bpm-import-xml/references/setup.md)。

## 导出和导入示例

以 SparkPlatform 应用的页面 `P_SparkPlatform_aiProjectMainContent` 为例。在 BPM 项目中使用已安装的 Skill，导出和导入应配置为同一个 BPM 环境。

### 导出页面

| 工具 | 调用示例 |
| --- | --- |
| Codex | `$bpm-export-xml P_SparkPlatform_aiProjectMainContent` |
| Cursor、Claude Code | `/bpm-export-xml P_SparkPlatform_aiProjectMainContent` |

使用默认输出目录时，导出的 XML 和 HTML 位于项目下的同一目录。

```text
aicoding/SparkPlatform/page/P_SparkPlatform_aiProjectMainContent/
  P_SparkPlatform_aiProjectMainContent.xml
  P_SparkPlatform_aiProjectMainContent.html
```

### 导入修改后的页面

编辑导出的 `.html`，保留 `BPM-EXPORT` 区块标记和同名的原始 `.xml`。导入时使用 `.xml` 作为版本比对基线。

| 步骤 | Codex | Cursor、Claude Code |
| --- | --- | --- |
| 预览拟写入的变更 | `$bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` | `/bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` |
| 核对预览后写入 BPM | `$bpm-import-xml 确认导入 P_SparkPlatform_aiProjectMainContent，写入 BPM` | `/bpm-import-xml 确认导入 P_SparkPlatform_aiProjectMainContent，写入 BPM` |
| 直接导入（跳过预览，写入前仍会预检） | `$bpm-import-xml P_SparkPlatform_aiProjectMainContent` | `/bpm-import-xml P_SparkPlatform_aiProjectMainContent` |

### 直接运行脚本

从 BPM 项目根目录执行。将命令中的 Skill 目录替换为对应 Skill 的实际安装路径。Linux 上将 `python` 换成 `python3`。按编号导入时，确保导入配置的输入目录与导出文件所在的输出根目录一致，默认都是项目的 `aicoding`。

```sh
# 导出页面
python "<导出 Skill 目录>/scripts/export_xml.py" --target-num P_SparkPlatform_aiProjectMainContent

# 修改导出的 HTML 后预览导入
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_SparkPlatform_aiProjectMainContent --dry-run

# 核对预览后正式写入 BPM
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_SparkPlatform_aiProjectMainContent --apply
```
