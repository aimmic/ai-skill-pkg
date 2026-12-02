# AI Skill Package

本仓库按用途归类 Skill。BPM 分类位于 `skills/bpm/`，包含适用于 Codex、Cursor 和 Claude Code 的两个 XML Skill。

| Skill | 用途 |
| --- | --- |
| `bpm-export-xml` | 导出 BPM 表单、页面和规则的 XML，并为表单和页面生成 HTML 开发文件。 |
| `bpm-import-xml` | 同步已有 BPM 页面、表单的内容或规则的 Java 源码，按需预览，支持备份和版本冲突检查。 |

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
   - 所选 Skill 的 `scripts/` 目录下的 `.py` 文件，以及 `skills/bpm/shared/bpm_transport.py`，一并放到目标的 `scripts/` 中。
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
4. 在 Codex 中显式使用 `$bpm-export-xml` 或 `$bpm-import-xml`。在 Cursor、Claude Code 中使用对应的 `/bpm-export-xml` 或 `/bpm-import-xml`。明确要求写入时直接导入，脚本会在写入前自动预检。需要先人工核对差异时，单独请求预览。

详细说明见 [导出配置与部署](skills/bpm/bpm-export-xml/references/setup.md) 和 [导入配置与部署](skills/bpm/bpm-import-xml/references/setup.md)。

## 页面导出和导入示例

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

编辑导出的 `.html`，保留 `BPM-EXPORT` 区块标记和同名的 `.xml` 基线。导入成功后，脚本会在基线有差异时自动更新原 XML。后续继续编辑同一个 `.html` 并导入，无需重新导出。表单使用相同流程，将示例中的页面编号换成 `F_` 开头的表单编号。

| 步骤 | Codex | Cursor、Claude Code |
| --- | --- | --- |
| 直接导入（写入前自动预检） | `$bpm-import-xml P_SparkPlatform_aiProjectMainContent` | `/bpm-import-xml P_SparkPlatform_aiProjectMainContent` |
| 只预览拟写入的变更 | `$bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` | `/bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` |
| 只导入正文 | `$bpm-import-xml 只导入页面 P_SparkPlatform_aiProjectMainContent 的正文` | `/bpm-import-xml 只导入页面 P_SparkPlatform_aiProjectMainContent 的正文` |
| 只导入脚本 | `$bpm-import-xml 只导入页面 P_SparkPlatform_aiProjectMainContent 的 JSHEADER` | `/bpm-import-xml 只导入页面 P_SparkPlatform_aiProjectMainContent 的 JSHEADER` |

也可以让 Skill 对照本地 XML 基线选择字段。在 Codex 中可以这样写。

> `$bpm-import-xml 请对照本地 XML 基线，只导入页面 P_SparkPlatform_aiProjectMainContent 中我改过的字段。遇到版本冲突就停下来告诉我。`

普通导入默认检查正文和脚本。按字段写入需要部署[新版服务端导入规则](skills/bpm/bpm-import-xml/references/setup.md#初始化与按字段导入)。

### 直接运行脚本

从 BPM 项目根目录执行。将命令中的 Skill 目录替换为对应 Skill 的实际安装路径。Linux 上将 `python` 换成 `python3`。按编号导入时，确保导入配置的输入目录与导出文件所在的输出根目录一致，默认都是项目的 `aicoding`。

```sh
# 导出页面
python "<导出 Skill 目录>/scripts/export_xml.py" --target-num P_SparkPlatform_aiProjectMainContent

# 修改导出的 HTML 后直接写入 BPM，写入前会自动预检
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_SparkPlatform_aiProjectMainContent --apply
```

只需预览时，将导入命令的 `--apply` 换成 `--dry-run`。只有确认要写入时才执行 `--apply`。

## Java 规则导出和导入示例

在同一 BPM 环境中导出 `R_Demo_BExample` 的原始 XML 作为导入基线，并编辑 BPM 项目中的 `R_Demo_BExample.java`。按编号导入时，脚本在 `java_source_root` 下查找唯一的同名 Java 源码。该配置项默认是项目根目录下的 `src/twbpm/src`，也接受绝对路径。正式提交时，服务端编译校验后保存 `RuleCode`。

```sh
python "<导出 Skill 目录>/scripts/export_xml.py" --target-num R_Demo_BExample
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num R_Demo_BExample --apply
```

有明确的源码路径时，可直接指定该文件，省去目录搜索。文件必须位于 `java_source_root` 内。文件名与规则编号不同时，使用 `--target-num` 或 `--baseline` 确定要同步的规则。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" "<Java 源码绝对路径>" --baseline "<基线 XML 绝对路径>" --apply
```

> `$bpm-import-xml 用「<Java 源码绝对路径>」同步规则 R_Demo_BExample，先预览差异。`

导入成功后会按需更新规则 XML 基线。后续继续编辑项目中的 Java 源文件并直接执行 `--apply`，无需重复导出规则 XML。需要先人工查看差异时，单独执行 `--dry-run`。规则返回 `publish_required: true` 时，按 BPM 的发布流程更新并核对已编译类。

部署新版服务端导入规则并配置设计角色。部署、权限和编译模式见[导入配置与部署](skills/bpm/bpm-import-xml/references/setup.md)。

## 批量导入页面、表单和规则

把要处理的对象编号放入 UTF-8 JSON 清单。每项须有 `target_num`，`type` 可省略。对象沿用按编号导入的本地基线和开发文件布局。

```json
[
  {"target_num": "P_Demo_MainPage"},
  {"target_num": "F_Demo_MainForm"},
  {"target_num": "R_Demo_BExample"}
]
```

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --targets-file "<清单绝对路径>" --dry-run
python "<导入 Skill 目录>/scripts/import_xml.py" --targets-file "<清单绝对路径>" --apply
```

> `$bpm-import-xml 按「<清单绝对路径>」批量预览，按顺序列出每项变更和冲突。`

批量默认预览。执行 `--apply` 时，每个对象独立预检和提交，某项失败后仍处理后续对象。报告按清单顺序列出结果。参数和清单格式详见[批量导入](skills/bpm/bpm-import-xml/references/setup.md#批量导入)。

## 导入进阶用法

- **复用预览结果**。`--dry-run` 发现可提交的变更时会返回 `plan` 路径。核对差异后执行 `import_xml.py --plan "<plan.json 路径>" --apply`，省去一次服务器预读。计划与原对象、BPM 环境和本地文件版本绑定。期间文件或所选服务端字段有冲突时，重新预览。
- **初始化本地文件**。执行 `import_xml.py --target-num P_SparkPlatform_aiProjectMainContent --init`，在默认的 `aicoding` 目录生成 XML 基线和开发 HTML。表单用 `F_` 编号，规则用 `R_` 编号且仅生成 XML。规则继续编辑项目中的 Java 源码。同编号有多个对象时可加 `--appid <应用ID>`。初始化只读取 BPM，已有本地对象目录会被保留。
- **仅导入指定字段**。表单和页面支持 `--only body` 和 `--only jsheader`，可搭配 `--dry-run` 或 `--apply`。默认仍同步正文与脚本。

`--init` 和 `--only` 需要在目标环境部署新版 `R_S001_BImportXml`。完整命令和冲突行为见[导入配置与部署](skills/bpm/bpm-import-xml/references/setup.md#初始化与按字段导入)。
