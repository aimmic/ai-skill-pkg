# 配置与部署

## 首次部署

Skill 使用现有 `WF_RunRulePort`，不修改 `Action.java`、`web.xml` 或 WebService 本身。需要在 BPM 设计器 S001 应用中新建并注册业务规则：

| 属性 | 值 |
| --- | --- |
| 编号 | `R_S001_BImportXml` |
| 名称 | 页面表单内容同步 |
| 所属应用 | `S001` |
| 规则类型 | 业务规则 / `2` |
| Java 类 | `cn.linkey.rulelib.S001.R_S001_BImportXml` |
| Roles | WebService 按平台配置检查角色。直接 HTTP 调用须显式设置有权修改设计的角色 |

从 `ai-skill-pkg` 仓库取用服务端源码 `skills/bpm/bpm-import-xml/assets/R_S001_BImportXml.java`。在设计器中粘贴、保存并编译，或部署编译类并使用平台对应配置；随后按既有流程刷新规则配置缓存。只增加 Java 源文件或安装 Skill 不代表线上规则已经部署。

两种调用方式都要求非匿名身份。SOAP 由 `WF_RunRule` 认证接口凭据，并检查实际调用规则已配置的 `Roles`。`Roles` 留空时，平台不执行角色检查。直接 HTTP 调用由导入规则检查 `R_S001_BImportXml` 的 `Roles`，并要求用户属于其中至少一个角色。

确认新部署的规则时可用 `--dry-run` 预览。用户明确要求同步具体对象时直接执行 `--apply`，由脚本完成提交前的预检。

## 同步范围和原始基线

每次处理一个已有对象，按 `WF_ORUNID` 精确定位，不按“最新版本”另选记录；还要求对象编号、应用和类型一致。

| 类型 | 数据表 | 编号字段 | 内容字段 |
| --- | --- | --- | --- |
| page | BPM_PAGELIST | PAGENUM | PAGEBODY、JSHEADER |
| form | BPM_FORMLIST | FORMNUMBER | FORMBODY、JSHEADER |

XML 只是原始基线与传输后的完整快照，客户端不会提交整个 XML 覆盖对象。标题、HTMLHEADER、角色权限等保留服务端当前值。第一版不支持规则源码、编译、导航树、对象创建或跨环境迁移。

HTML 来源于导出 Skill。XML 输入须有独立原始基线，例如先复制原始 XML 为 `original.xml`，修改另一份 `edited.xml`，再执行 `import_xml.py edited.xml --baseline original.xml --apply`。不能用修改后的 XML 自己校验自己的版本。成功同步后刷新原始基线，保留编辑文件。

正文和脚本的空值允许提交。HTML 外壳不能包含其它需同步的逻辑；标记外的改动不会提交。脚本字段不支持内嵌字面 `</script>`，需按 HTML 脚本语法转义。XML 内容也仅修改两个字段。XML 补丁使用 Expat 获取 UTF-8 字节位置，保留其它字段、CDATA 和排版的原始字节。

## 配置

Python 3.9+ 标准库，无第三方客户端依赖。配置优先级：

1. `--config` 显式文件。
2. `~/.config/bpm-import-xml/config.json`。
3. 项目 `skills/bpm-import-xml/config/config.json`。
4. 已安装 Skill 的 `config/config.json`。

只使用第一份存在的配置。项目根目录由 `--project-root` 或当前目录向上最近的 `.git` 确定。配置内相对路径相对该配置目录，命令行路径相对执行目录。

主要字段：`base_url`、`rule`、`transport`、`webservice_url`、`credentials_file`、`cookie_file`、`input_base_dir`、`verify_ssl`、`ca_file`、`timeout`、`max_mb`。兼容导出配置中的 `output_base_dir`（未指定 `input_base_dir` 时用于查找输入）、`project_root` 和环境头配置。

随包配置的 `credentials_file` 默认指向 `~/.config/bpm/credentials.json`。项目级安装器将安装配置指向项目根目录下的 `.config/bpm/credentials.json`，并在项目文件缺失时从用户目录复制。更新保留已有的项目凭据，用户目录没有凭据时可在项目中按示例自行配置。自定义配置可通过 `credentials_file` 指定实际路径。`cookie_file` 默认指向生效的 `config.json` 同目录下的 `cookie.txt`。

默认 WebService 使用 `credentials.json`。从 `config/credentials.example.json` 创建本地文件，只填写三个非空字符串 `sysid`、`syspwd`、`userid`。可用 `--credentials-file` 覆盖路径。HTTP 模式使用的 `cookie.txt` 以 UTF-8 保存 Cookie 请求头的值。

默认 SOAP POST `<base_url>/WF_RunRulePort`，不要使用 `?wsdl` 地址。仅发送接口凭据。显式 `--transport http` 时，POST `<base_url>/rule?wf_num=R_S001_BImportXml`，使用 `--cookie-file`、配置 `cookie_file` 或 `BPM_IMPORT_COOKIE`。若使用 `BPM_IMPORT_COOKIE`，从生效配置移除 `cookie_file`。还支持 `BPM_IMPORT_AUTHORIZATION`、`BPM_IMPORT_HEADERS`，可用 `cookie_env`、`authorization_env`、`headers_env` 更换名称。WebService 不读取这些头和文件，HTTP 不读取接口凭据。

随包配置的 `verify_ssl` 默认为 `false`，使用 HTTPS 时默认跳过证书和域名校验。可设置 `verify_ssl: true` 开启校验。`--verify-tls` 显式开启校验，`--ca-file` 使用可信 CA，`--insecure` 仅对当前请求跳过校验。非空 CA 与 insecure 不能并用。TLS 警告会出现在结果中。

预检、写入和可选回读均使用配置指定的地址和协议。重定向直接报错，写请求最多发送一次。超时或响应无效时先只读核对数据库状态。

## 导入修改后的页面

以 SparkPlatform 应用的页面 `P_SparkPlatform_aiProjectMainContent` 为例。在 BPM 项目中使用已安装的 Skill，导出和导入应配置为同一个 BPM 环境。

编辑导出的 `.html`，保留 `BPM-EXPORT` 区块标记和同名的原始 `.xml`。导入时使用 `.xml` 作为版本比对基线。

| 步骤 | Codex | Cursor、Claude Code |
| --- | --- | --- |
| 预览拟写入的变更 | `$bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` | `/bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` |
| 核对预览后写入 BPM | `$bpm-import-xml 确认导入 P_SparkPlatform_aiProjectMainContent，写入 BPM` | `/bpm-import-xml 确认导入 P_SparkPlatform_aiProjectMainContent，写入 BPM` |
| 直接导入（跳过预览，写入前仍会预检） | `$bpm-import-xml P_SparkPlatform_aiProjectMainContent` | `/bpm-import-xml P_SparkPlatform_aiProjectMainContent` |

从 BPM 项目根目录执行。将命令中的 Skill 目录替换为对应 Skill 的实际安装路径。Linux 上将 `python` 换成 `python3`。按编号导入时，确保导入配置的输入目录与导出文件所在的输出根目录一致，默认都是项目的 `aicoding`。

```sh
# 修改导出的 HTML 后预览导入
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_SparkPlatform_aiProjectMainContent --dry-run

# 核对预览后正式写入 BPM，或直接执行本命令跳过预览
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_SparkPlatform_aiProjectMainContent --apply
```

## 服务契约

SOAP 使用现有 `runRule(rulenum, params, userid, sysid, syspwd)`，`params` 为 JSON；HTTP 使用相同名称的表单字段。

共同参数：`action=read或apply`、`target_type=page或form`、`target_num`、`record_id`、`appid`。身份字段限 200 字符内的字母、数字、下划线、点和连字符。`apply` 另带：

- `pagebody_b64` 或 `formbody_b64`：UTF-8 正文的标准 Base64。
- `jsheader_b64`：UTF-8 脚本的标准 Base64。
- `expected_pagebody_sha256` 或 `expected_formbody_sha256`、`expected_jsheader_sha256`：预检时服务器原值的 SHA-256，小写十六进制。
- `request_id`：本次操作唯一标识，记录审计日志。

Base64 避免平台 WebService 的单引号替换影响源码。每个解码字段上限 16 MiB，客户端请求和响应默认上限 64 MiB，可用 `--max-mb` 调整，最多 1024 MiB；字段 16 MiB 限制不变。服务器日志沿用平台既有行为：WF_RunRule 会记录参数和规则返回值，Base64 是编码而非加密，部署时按现有设计源码日志的访问要求管理。

成功返回完整 `documents/Items/WFItem` XML，顶层 `status=read、applied或unchanged`，`request_id` 为本次操作标识。CR 以 XML 字符引用保留，避免 XML 解析规范化。失败返回 `<error code="..."/>`；HTTP 配套 400、401、403、404、409 或 500，SOAP 以 return 字符串传回。

## 事务、缓存和失败恢复

服务端使用独立连接、关闭自动提交、锁定目标行，再读取最新文档检查身份和两个字段哈希。Oracle、MySQL、达梦使用 `FOR UPDATE`，SQL Server 使用 `UPDLOCK, ROWLOCK`。通过平台 `Document.save(conn, table)` 保存，保留其 XMLDATA 与实体列的更新机制；在同一连接中再次读取核对内容，成功才 commit，失败 rollback。

当前平台的 `Rdb.getNewConnection()` 在 Druid 分支实际返回线程连接，因此同步规则对 Druid 直接调用 `PoolManagerDruid.getNewConnection("default")`，避免提交调用方事务。已编译验证该 API 存在。使用其它数据库/平台版本时需验证对应驱动的锁行和文档保存行为。

实际写入并提交后清除 `RdbCache` 的 `TempCache/对象编号`，并写用户设计变更日志。目标字段已一致时直接返回快照，跳过缓存清理和设计变更日志。若部署多实例且缓存不是共享的，还需接入项目既有的各实例缓存刷新机制。规则不重建服务器磁盘上的 pagexml 镜像文件，运行数据以数据库为准。

备份保存在 `.bpm-import/<UTC时间-随机ID>`。预检发现差异时保存原始本地基线和服务器完整原值，预览有待写字段或遇到预检冲突时保存字段差异。预览加 `--candidate` 才生成完整候选 XML。单次运行中逐字节相同的 XML 只保存一次，结果中的 `path` 指向实际文件，`roles` 列出该文件对应的备份名称，例如同一份 `server-before.xml` 也可承担 `baseline-before.xml` 或 `server-after.xml` 的用途。三方一致时默认返回 `files=[]`，显式请求候选 XML 时仅生成候选文件。

`--apply` 有变更时默认按 `read → apply` 执行。客户端检查提交响应状态和请求 ID，再按对象身份和两个字段精确核对。默认核验提交快照（`verification_source=apply_response`），`--apply --readback` 可在提交后独立读取并核对（`post_commit_read`），预检已是目标内容时复用预检快照（`preflight_read`）。有备份时保存核验快照，报告用途为 `server-after.xml`。随后比较快照与基线解析出的全部记录字段，忽略 XML 根节点的 `status`、`request_id` 等响应属性。记录字段有差异时原子替换基线 XML，结果为 `baseline_updated=true`。字段一致时跳过基线写入，结果为 `baseline_updated=false`。

预检将字段内统一使用的 LF 与 CRLF 视作等价，并让待写字段沿用服务器的统一换行格式。混合换行或单独的 CR 按原文比较。提交使用服务器字段原值的 SHA-256。若预检发现实际版本冲突，或提交时服务端返回 `VERSION_CONFLICT`，则停止同步。请求 ID 用于追踪和匹配响应，写入失败后先只读核实服务器状态。

提交阶段收到 `VERSION_CONFLICT` 等明确拒绝时，报告 `remote_status=rejected` 和 `error_code`。`POST_COMMIT_FAILED` 表示已提交但后处理失败，报告 `remote_status=committed`。超时、无效响应和无法确认提交状态的 `SAVE_FAILED` 使用 `unknown`。报告中的 `request_id` 可与服务端审计关联。后两种情况先执行预览。如果服务器已是本地目标，可再次执行 `--apply` 核验并补齐基线。若服务器不同，先用备份和最新快照核对差异。

## 安装

先克隆 `ai-skill-pkg` 源仓库，或在 GitHub 仓库页面选择 **Code → Download ZIP** 并解压。安装命令均从源仓库根目录运行。

### 有 Python 环境

统一安装器需要 Python 3.9+。Windows 用 `python --version` 检查版本，Linux 用 `python3 --version`。脚本只使用 Python 标准库，无需 `pip install`。

以下命令只安装 `bpm-import-xml`，默认覆盖 Codex、Cursor 和 Claude Code。每组第一条安装到用户目录，第二条安装到指定项目。请把示例路径换成实际项目根目录。可以先在命令末尾加 `--dry-run`，检查目标目录和待新增或覆盖的文件。

**Windows（PowerShell）**

```powershell
python skills/bpm/install_bpm_skills.py --skill import --scope user
python skills/bpm/install_bpm_skills.py --skill import --scope project --project-root "D:\work\bpm-project"
```

**Linux**

```bash
python3 skills/bpm/install_bpm_skills.py --skill import --scope user
python3 skills/bpm/install_bpm_skills.py --skill import --scope project --project-root "$HOME/work/bpm-project"
```

- 要安装两个 Skill，使用 `--skill all`。只安装到一种工具时，指定 `--tool codex`、`--tool cursor` 或 `--tool claude`。
- Codex 默认使用 `agents` 布局。使用 `.codex/skills` 布局时加 `--codex-layout codex`。用户级安装可以用 `--user-home <目录>` 指定用户主目录，指定后，即使设置了 `CODEX_HOME`，也按指定目录定位。
- 更新时，先在克隆的源码目录执行 `git pull`，或重新下载并解压 ZIP。沿用原安装参数并加 `--update`，可同时加 `--dry-run` 预览。安装器会保留目标目录中的额外文件和已有认证文件。修改过安装目录内的 `config/config.json` 时，更新前先备份，或按本机配置说明使用独立配置文件。

### 无 Python 环境

可以用 PowerShell 脚本自动安装，也可以手动复制文件。实际执行 XML 导入时，仍需在运行脚本的环境中提供 Python 3.9+。

#### 方式一：使用 PowerShell 安装脚本

从 `ai-skill-pkg` 源码根目录运行。Windows 使用 Windows PowerShell 5.1 或 PowerShell 7，Linux 使用已安装的 PowerShell 7（`pwsh`）。用户级和项目级安装各有一组命令。每组第一条用于预览，第二条用于安装。核对预览结果后，再运行同组的安装命令。项目级安装时，将 `-ProjectRoot` 换成实际项目根目录。

**Windows**

```powershell
# 安装到用户目录
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill import -Scope user -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill import -Scope user

# 安装到指定项目
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill import -ProjectRoot "D:\work\bpm-project" -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill import -ProjectRoot "D:\work\bpm-project"
```

Windows 上的 PowerShell 7 可使用 `pwsh.exe`。`-ExecutionPolicy Bypass` 仅作用于本次启动的进程。

**Linux**

```bash
# 安装到用户目录
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill import -Scope user -DryRun
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill import -Scope user

# 安装到指定项目
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill import -ProjectRoot "$HOME/work/bpm-project" -DryRun
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill import -ProjectRoot "$HOME/work/bpm-project"
```

- `-Skill all` 安装两个 Skill。只装到一种工具时，使用 `-Tool codex`、`-Tool cursor` 或 `-Tool claude`。
- Codex 默认使用 `.agents/skills`，使用 `.codex/skills` 时加 `-CodexLayout codex`。用户级 `codex` 布局支持 `CODEX_HOME`，也可用 `-UserHome <目录>` 指定安装所用的用户主目录。
- 项目级安装会自动补齐下文的 `.gitignore` 规则。更新时先获取新版本源码，再沿用原参数并加 `-Update`。更新会保留已配置的认证文件和目标中的额外文件。 如果修改过安装目录里的 `config/config.json`，更新前先备份，或把自定义配置放到独立的本机配置目录。

#### 方式二：手动复制文件

1. 按下表选择工具和安装范围。`~` 代表用户主目录，`<项目根目录>` 代表 BPM 项目根目录。Codex 选择实际使用的一种布局即可。

   | 工具 | 用户级目录 | 项目级目录 |
   | --- | --- | --- |
   | Codex（`agents` 布局） | `~/.agents/skills/` | `<项目根目录>/.agents/skills/` |
   | Codex（`codex` 布局） | `~/.codex/skills/`，设置 `CODEX_HOME` 时使用其下的 `skills/` | `<项目根目录>/.codex/skills/` |
   | Cursor | `~/.cursor/skills/` | `<项目根目录>/.cursor/skills/` |
   | Claude Code | `~/.claude/skills/` | `<项目根目录>/.claude/skills/` |

2. 在解压或克隆后的 `ai-skill-pkg` 源码目录中，找到 `skills/bpm/bpm-import-xml/`。在第 1 步选定的 `skills` 目录下创建 `bpm-import-xml/` 子目录，即 `<目标目录>/bpm-import-xml/`。

3. 打开第 2 步找到的源目录，把下列文件复制到新建的 `bpm-import-xml/` 子目录，并保留路径层级。复制后，入口文件位于 `<目标目录>/bpm-import-xml/SKILL.md`。

   - `SKILL.md`
   - `scripts/` 目录下的所有 `.py` 文件，放到目标的 `scripts/` 中。
   - `references/` 整个目录。
   - `config/` 中的 `config.json`、`config.example.json` 和 `credentials.example.json`，放到目标的 `config/` 中。
   - 安装到 Codex 时，额外复制 `agents/openai.yaml`，放到目标的 `agents/` 中。

   复制完成后，按 [配置](#配置) 说明在本机准备 `credentials.json` 或 `cookie.txt`。

4. 手动更新时，从新版本源码复制第 3 步所列的文件。覆盖前先检查差异，保留已有认证文件和自定义配置。

### 项目级安装的 Git 忽略规则

统一安装器会在项目根目录的 `.gitignore` 中补齐以下规则。手动安装到项目时，请在 `.gitignore` 中添加缺失的规则。用户级安装可跳过这一步。

```gitignore
**/aicoding/**/.bpm-export/
**/aicoding/**/.bpm-import/
/.config/bpm/credentials.json
```

安装后，在 Codex 中使用 `$bpm-import-xml`，在 Cursor 或 Claude Code 中使用 `/bpm-import-xml`。Codex 通过 `policy.allow_implicit_invocation: false` 关闭隐式调用，Cursor 和 Claude Code 使用 `disable-model-invocation: true`。
