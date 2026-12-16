# 配置与部署

## 首次部署

Skill 使用现有 `WF_RunRulePort`，不修改 `Action.java`、`web.xml` 或 WebService 本身。需要在 BPM 设计器 S001 应用中新建并注册业务规则：

| 属性 | 值 |
| --- | --- |
| 编号 | `R_S001_BImportXml` |
| 名称 | 页面、表单和规则源码同步 |
| 所属应用 | `S001` |
| 规则类型 | 业务规则 / `2` |
| Java 类 | `cn.linkey.rulelib.S001.R_S001_BImportXml` |
| Roles | 可选，按平台访问控制策略配置 |

从 `ai-skill-pkg` 仓库取用服务端源码 `skills/bpm/bpm-import-xml/assets/R_S001_BImportXml.java`。在设计器中粘贴、保存并编译，或部署编译类并使用平台对应配置；随后按既有流程刷新规则配置缓存。只增加 Java 源文件或安装 Skill 不代表线上规则已经部署。

两种调用方式都要求非匿名身份。SOAP 由 `WF_RunRule` 认证接口凭据，并在规则配置了 `Roles` 时检查执行用户的角色。`R_S001_BImportXml` 本身无需配置 `Roles`。

确认新部署的规则时可用 `--dry-run` 预览。用户明确要求同步具体对象时直接执行 `--apply`，由脚本完成提交前的预检。

## 同步范围和原始基线

每次处理一个已有对象，按 `WF_ORUNID` 精确定位，不按“最新版本”另选记录；还要求对象编号、应用和类型一致。

| 类型 | 数据表 | 编号字段 | 内容字段 |
| --- | --- | --- | --- |
| page | BPM_PAGELIST | PAGENUM | PAGEBODY、JSHEADER |
| form | BPM_FORMLIST | FORMNUMBER | FORMBODY、JSHEADER |
| rule | BPM_RULELIST | RULENUM | RuleCode |

XML 只是原始基线与传输后的完整快照，客户端不会提交整个 XML 覆盖对象。标题、HTMLHEADER、角色权限等保留服务端当前值。规则源码同步适用于原始 XML 含 `RuleCode` 字段且目标有有效 `ClassPath` 的已有规则。普通规则通常使用 `cn.linkey.rulelib.<WF_Appid>.<RuleNum>`，JavaBean 使用目标记录已配置的类路径。

HTML 来源于导出 Skill。XML 输入须有独立原始基线，例如先复制原始 XML 为 `original.xml`，修改另一份 `edited.xml`，再执行 `import_xml.py edited.xml --baseline original.xml --apply`。不能用修改后的 XML 自己校验自己的版本。成功同步后脚本会在基线有差异时更新原文件，并保留编辑文件。后续可以继续复用这两份文件，无需重新导出 XML。

正文和脚本的空值允许提交。HTML 外壳不能包含其它需同步的逻辑；标记外的改动不会提交。脚本字段不支持内嵌字面 `</script>`，需按 HTML 脚本语法转义。XML 输入也只提取对应的内容字段。XML 补丁使用 Expat 获取 UTF-8 字节位置，保留其它字段、CDATA 和排版的原始字节。

## 配置

Python 3.9+ 标准库，无第三方客户端依赖。配置优先级：

1. `--config` 显式文件。
2. `~/.config/bpm-import-xml/config.json`。
3. 项目 `skills/bpm-import-xml/config/config.json`。
4. 已安装 Skill 的 `config/config.json`。

只使用第一份存在的配置。项目根目录优先取 `--project-root` 或配置中的 `project_root`，否则从当前目录向上查找最近的 Git 项目根目录。命令行相对路径以执行目录为准。配置中的相对路径以配置目录为准，`java_source_root` 的相对路径以 BPM 项目根目录为准。

主要字段：`base_url`、`rule`、`transport`、`webservice_url`、`credentials_file`、`cookie_file`、`input_base_dir`、`java_source_root`、`verify_ssl`、`ca_file`、`timeout`、`max_mb`。兼容导出配置中的 `output_base_dir`（未指定 `input_base_dir` 时用于查找输入）、`project_root` 和环境头配置。

随包配置的 `credentials_file` 默认指向 `~/.config/bpm/credentials.json`。项目级安装器将安装配置指向项目根目录下的 `.config/bpm/credentials.json`，并在项目文件缺失时从用户目录复制。更新保留已有的项目凭据，用户目录没有凭据时可在项目中按示例自行配置。自定义配置可通过 `credentials_file` 指定实际路径。`cookie_file` 默认指向生效的 `config.json` 同目录下的 `cookie.txt`。

默认 WebService 使用 `credentials.json`。从 `config/credentials.example.json` 创建本地文件，只填写三个非空字符串 `sysid`、`syspwd`、`userid`。可用 `--credentials-file` 覆盖路径。HTTP 模式使用的 `cookie.txt` 以 UTF-8 保存 Cookie 请求头的值。

默认 SOAP POST `<base_url>/WF_RunRulePort`，不要使用 `?wsdl` 地址。仅发送接口凭据。显式 `--transport http` 时，POST `<base_url>/rule?wf_num=R_S001_BImportXml`，使用 `--cookie-file`、配置 `cookie_file` 或 `BPM_IMPORT_COOKIE`。若使用 `BPM_IMPORT_COOKIE`，从生效配置移除 `cookie_file`。还支持 `BPM_IMPORT_AUTHORIZATION`、`BPM_IMPORT_HEADERS`，可用 `cookie_env`、`authorization_env`、`headers_env` 更换名称。WebService 不读取这些头和文件，HTTP 不读取接口凭据。

随包配置的 `verify_ssl` 默认为 `false`，使用 HTTPS 时默认跳过证书和域名校验。可设置 `verify_ssl: true` 开启校验。`--verify-tls` 显式开启校验，`--ca-file` 使用可信 CA，`--insecure` 仅对当前请求跳过校验。非空 CA 与 insecure 不能并用。TLS 警告会出现在结果中。

预检、写入和可选回读均使用配置指定的地址和协议。重定向直接报错，写请求最多发送一次。超时或响应无效时先只读核对数据库状态。

`--timeout` 优先于配置 `timeout`，默认 60 秒。它限制每个对象的累计网络请求耗时，包含连接准备、代理、DNS、TLS、等待响应头和读取响应体。预检、提交和可选回读各用剩余时长，批量时每个对象重新计时。XML 校验和本地文件操作另计。达到总时限时，脚本终止本地网络进程。已发出的写入可能仍由服务端完成，应按 `remote_status` 和 `request_id` 核对。

标准错误流（stderr）实时输出每行一条的 `event: timing` JSON。用 `action` 区分初始化、读取和提交，用 `phase` 和 `status` 找到停住的阶段，完成事件在 `seconds` 中包含耗时。提交前的 `read` 是预检，提交后的 `read` 是独立回读。成功结果仍通过 stdout 返回。阶段日志只输出动作、阶段、状态和耗时。

## 导入修改后的页面或表单

以 SparkPlatform 应用的页面 `P_SparkPlatform_aiProjectMainContent` 为例。在 BPM 项目中使用已安装的 Skill，导出和导入应配置为同一个 BPM 环境。

编辑导出的 `.html`，保留 `BPM-EXPORT` 区块标记和同名的 `.xml` 基线。表单使用相同流程，将示例中的页面编号换成 `F_` 开头的表单编号。

| 步骤 | Codex | Cursor、Claude Code |
| --- | --- | --- |
| 直接导入（写入前自动预检） | `$bpm-import-xml P_SparkPlatform_aiProjectMainContent` | `/bpm-import-xml P_SparkPlatform_aiProjectMainContent` |
| 只预览拟写入的变更 | `$bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` | `/bpm-import-xml 预览 P_SparkPlatform_aiProjectMainContent 的导入变更` |

从 BPM 项目根目录执行。将命令中的 Skill 目录替换为对应 Skill 的实际安装路径。Linux 上将 `python` 换成 `python3`。按编号导入时，确保导入配置的输入目录与导出文件所在的输出根目录一致，默认都是项目的 `aicoding`。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_SparkPlatform_aiProjectMainContent --apply
```

只需预览时，将 `--apply` 换成 `--dry-run`。成功导入后直接复用同一份 HTML 和 XML 基线。

## 导入修改后的 Java 规则

更新两个 Skill，并在目标环境部署新版 `R_S001_BImportXml`。用导出 Skill 取得原始规则 XML，直接编辑 BPM 项目中的 Java 源文件。导入配置项 `java_source_root` 默认为 `"src/twbpm/src"`。只按编号或 XML 基线导入时，脚本在该目录及其子目录查找唯一的 `<编号>.java`。找不到或找到多个匹配文件时停止。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num R_Demo_BExample --apply
```

规则 XML 不在默认导出目录时，使用 `--baseline` 指定基线 XML。也可直接传入规则 XML 基线路径。需要先比较内容时使用 `--dry-run`。提交有变更的源码时，BPM 所用 JDK 按服务端依赖编译，确认生成的类与目标类路径一致。编译失败时保留原来的源码。校验阶段丢弃编译产物，并跳过注解处理。

导入成功即表示数据库中的 `RuleCode` 已同步。后续继续编辑原 Java 源文件，并复用同一路径的 XML 基线。`CompileFlag=0` 的规则由平台运行时编译。其它编译模式返回 `publish_required: true`，需按 BPM 现有流程发布或核对首次编译，并按环境刷新类缓存。`CompileFlag` 和 `ClassPath` 保持原值。

也可以直接指定 Java 源码。解析后的路径必须是 `java_source_root` 内的现有 `.java` 文件。脚本直接读取该文件并跳过源码目录递归搜索，因此可以从重名文件中指定要用的那一份。只传源码路径时，脚本用文件名（去掉 `.java`）查找对应的规则 XML。文件名与规则编号不同时，用 `--target-num` 查找该规则的本地基线，或用 `--baseline` 直接指定基线。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" "<Java 源码绝对路径>" --baseline "<基线 XML 绝对路径>" --apply
```

## 批量导入

将已有本地基线的页面、表单和规则写入同一份 UTF-8 JSON 清单。清单是非空数组，`target_num` 必填且不能重复。`type` 可省略，脚本按 `P_`、`F_`、`R_` 前缀推断类型。如果提供 `type`，它必须与编号前缀匹配。脚本先校验整份清单，再按编号和现有目录布局查找各对象的 XML、HTML 或 Java 文件。

```json
[
  {"type": "page", "target_num": "P_Demo_MainPage"},
  {"target_num": "F_Demo_MainForm"},
  {"target_num": "R_Demo_BExample"}
]
```

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --targets-file "<清单绝对路径>" --dry-run
python "<导入 Skill 目录>/scripts/import_xml.py" --targets-file "<清单绝对路径>" --apply
```

省略模式时只预览。批量共用一次 BPM 客户端初始化，按清单顺序执行。每个对象独立预检、备份、提交并核验。单项冲突或失败后继续处理后续对象，已成功提交的对象保留。JSON 报告中的 `results` 按清单顺序列出每项结果，`total`、`succeeded`、`failed` 给出汇总。存在失败项时退出码为 `1`。预览生成的 `plan` 可按对象单独提交。

`--targets-file` 用于按编号批量同步，适用默认字段范围。`--init`、`--only`、`--plan`、`--target-num`、`--baseline` 和单独的输入路径用于单对象命令。

## 复用预览计划

预览有待写字段且无冲突时，报告中的 `plan` 指向备份目录中的 `plan.json`。核对 `changes.diff` 后，在同一项目和 BPM 环境执行以下命令。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --plan "<plan.json 路径>" --apply
```

保留同目录的 `server-before.xml`。计划记录 BPM 连接、对象身份、文件路径、所选字段和校验哈希。客户端会重新检查本地文件及快照，并复用预览的服务器内容。服务端仍会锁行、校验所选字段哈希并核验持久化结果。计划校验失败或服务端报告版本冲突时，重新预览并确认。计划提交的 `server-before.xml` 是预览时取得的快照。使用 `--readback` 时，提交后仍会额外读取一次。

## 初始化与按字段导入

这两项功能需要部署新版 `R_S001_BImportXml`。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num F_Demo_MainForm --init
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --init --appid Demo
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num R_Demo_BExample --init
```

`--init` 从服务器读取唯一的目标对象，将文件写进 `input_base_dir` 下的 `应用/类型/编号/`。未配置 `input_base_dir` 时沿用 `output_base_dir` 或项目的 `aicoding`。表单与页面同时生成 XML 和带区块标记的 HTML，规则只生成 XML。同编号有多条记录时，可用 `--appid` 指定应用。应用内仍有重号时，沿用按记录 ID 导出并通过 `--baseline` 指定基线的流程。初始化会保留已存在的对象目录。成功后按常规方式编辑文件并执行 `--apply`。

表单和页面可指定仅处理正文或脚本。以下是两个独立用法。

```sh
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num F_Demo_MainForm --only body --apply
python "<导入 Skill 目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --only jsheader --dry-run
```

`--only` 只校验、传输并更新所选字段的内容。服务器上另一字段的值会保留，本地 XML 也会保留该字段上次同步时的基线，便于后续全量导入检测冲突。`server-after.xml` 仍记录服务器实际返回的完整快照。默认同步正文和脚本，规则始终同步 `RuleCode`。

## 服务契约

SOAP 使用现有 `runRule(rulenum, params, userid, sysid, syspwd)`，`params` 为 JSON；HTTP 使用相同名称的表单字段。

所有请求使用 `action=init、read或apply`、`target_type=page、form或rule` 和 `target_num`。身份字段限 200 字符内的字母、数字、下划线、点和连字符。`init` 可带 `appid`，重号时返回 `AMBIGUOUS_TARGET`。`read` 与 `apply` 必须携带 `record_id` 和 `appid`。`apply` 还携带以下参数。

- `pagebody_b64` 或 `formbody_b64`：UTF-8 正文的标准 Base64。
- `jsheader_b64`：UTF-8 脚本的标准 Base64。
- `expected_pagebody_sha256` 或 `expected_formbody_sha256`、`expected_jsheader_sha256`：预检时服务器原值的 SHA-256，小写十六进制。
- 规则用 `rulecode_b64` 和 `expected_rulecode_sha256` 代替正文及脚本参数。
- `request_id`：本次操作唯一标识，记录审计日志。

表单和页面的 `apply` 支持可选的 `only=body或jsheader`。指定时仅发送对应字段的 Base64 内容和预期哈希。

Base64 避免平台 WebService 的单引号替换影响源码。每个解码字段上限 16 MiB，客户端请求和响应默认上限 64 MiB，可用 `--max-mb` 调整，最多 1024 MiB；字段 16 MiB 限制不变。服务器日志沿用平台既有行为：WF_RunRule 会记录参数和规则返回值，Base64 是编码而非加密，部署时按现有设计源码日志的访问要求管理。

成功返回完整 `documents/Items/WFItem` XML，顶层 `status=init、read、applied或unchanged`，`request_id` 为本次操作标识。CR 以 XML 字符引用保留，避免 XML 解析规范化。失败返回 `<error code="..."/>`。HTTP 配套 400、401、403、404、405、409、422、500 或 503，SOAP 以 return 字符串传回。

## 事务、缓存和失败恢复

服务端使用独立连接、关闭自动提交、锁定目标行，再读取最新文档检查身份和受管理字段哈希。Oracle、MySQL、达梦使用 `FOR UPDATE`，SQL Server 使用 `UPDLOCK, ROWLOCK`。通过平台 `Document.save(conn, table)` 保存，保留其 XMLDATA 与实体列的更新机制；在同一连接中再次读取核对内容，成功才 commit，失败 rollback。

当前平台的 `Rdb.getNewConnection()` 在 Druid 分支实际返回线程连接，因此同步规则对 Druid 直接调用 `PoolManagerDruid.getNewConnection("default")`，避免提交调用方事务。已编译验证该 API 存在。使用其它数据库/平台版本时需验证对应驱动的锁行和文档保存行为。

实际写入并提交后清除 `RdbCache` 的 `TempCache/对象编号`，规则另刷新 `BPM_RuleList_ALL`，并写用户设计变更日志。目标字段已一致时直接返回快照，跳过缓存清理和设计变更日志。若部署多实例且缓存不是共享的，还需接入项目既有的各实例缓存刷新机制。规则不重建服务器磁盘上的 pagexml 镜像文件，运行数据以数据库为准。

备份保存在 `.bpm-import/<UTC时间-随机ID>`。预检发现差异时保存原始本地基线和服务器完整原值，预览有待写字段或遇到预检冲突时保存字段差异。预览加 `--candidate` 才生成完整候选 XML。单次运行中逐字节相同的 XML 只保存一次，结果中的 `path` 指向实际文件，`roles` 列出该文件对应的备份名称，例如同一份 `server-before.xml` 也可承担 `baseline-before.xml` 或 `server-after.xml` 的用途。三方一致时默认返回 `files=[]`，显式请求候选 XML 时仅生成候选文件。

`--apply` 有变更时默认按 `read → apply` 执行。客户端检查提交响应状态和请求 ID，再按对象身份和所选字段精确核对。默认核验提交快照（`verification_source=apply_response`），`--apply --readback` 可在提交后独立读取并核对（`post_commit_read`），预检已是目标内容时复用预检快照（`preflight_read`）。有备份时保存核验快照，报告用途为 `server-after.xml`。随后生成下一次比较使用的基线。全量同步采用服务器快照，按字段导入保留未选字段原来的基线值。基线的记录字段有差异时原子替换 XML，结果为 `baseline_updated=true`。字段一致时跳过基线写入，结果为 `baseline_updated=false`。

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
   - 所选 Skill 的 `scripts/` 目录下的 `.py` 文件，以及 `skills/bpm/shared/bpm_transport.py`，一并放到目标的 `scripts/` 中。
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
