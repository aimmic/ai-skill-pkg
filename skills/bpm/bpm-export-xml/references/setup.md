# 配置、部署和安装

## 部署服务端规则

从 `ai-skill-pkg` 仓库取用服务端源码 `skills/bpm/bpm-export-xml/assets/R_S001_BExportXml.java`。

在 BPM 设计器的 S001 应用中新建业务规则：

| 配置 | 值 |
| --- | --- |
| 规则编号 | `R_S001_BExportXml` |
| 规则名称 | 对象完整 XML 导出 |
| 所属应用 / WF_Appid | `S001` |
| 规则类型 / RuleType | 业务规则 / `2` |
| Java 类 / ClassPath | `cn.linkey.rulelib.S001.R_S001_BExportXml` |

可以将源码粘贴到设计器，使用平台的在线编译方式保存并编译；也可以随平台构建部署类文件，选择使用已编译类（`CompileFlag=1`）。按当前环境既有流程刷新规则配置缓存。仅添加 `.java` 文件还不能被 `rule?wf_num=...` 调用，数据库中必须存在对应的 `BPM_RuleList` 配置。已部署的旧版规则须更新源码并重新编译。

规则拒绝空用户和 Anonymous 用户，直接读取设计表中的目标记录，不应用列表搜索或筛选。HTTP 模式沿用原 S001 应用访问与过滤器权限；WebService 走平台已有的系统接口凭据认证和规则 Roles 检查，不经过 Action 的应用权限和过滤器链，应为导出规则配置适合的 Roles，并使用具有该角色的执行用户。

## 接口参数

| 参数 | 说明 |
| --- | --- |
| `target_num` | 目标对象编号：`F_` 表单、`P_` 页面、`R_` 规则；非空时忽略另两个参数 |
| `WF_OrUnid` | 单个唯一记录 ID；没有目标编号时必填 |
| `target_type` | `form`、`page`、`rule`；没有目标编号时必填 |

| 类型 | 表 | 编号查询字段 |
| --- | --- | --- |
| `form` | `BPM_FORMLIST` | `FORMNUMBER` |
| `page` | `BPM_PAGELIST` | `PAGENUM` |
| `rule` | `BPM_RULELIST` | `RULENUM` |

非空 `target_num` 根据前缀选择表，绑定编号查询；同编号多条记录按 `WF_LASTMODIFIED` 降序取最新一条。空时间排最后，时间相同时按 `WF_ORUNID` 降序确定一条。没有编号时，根据 `target_type` 选择表并按 `WF_ORUNID` 精确查询；不会替换成该对象的其它版本。表和字段来自固定映射，查询值使用参数绑定。

默认 WebService 通过已有 `/WF_RunRulePort` 的 SOAP 1.1 `runRule` 操作调用，无需修改 `Action.java`、`web.xml` 或 `WF_RunRule.java`。SOAP 命名空间为 `http://server.ws.linkey.cn/`，五个参数如下：

| SOAP 参数 | 值 |
| --- | --- |
| `rulenum` | `R_S001_BExportXml`，可通过 `--rule` 指定 |
| `params` | JSON 字符串，如 `{"target_num":"P_Demo_MainPage"}` 或 `{"WF_OrUnid":"记录ID","target_type":"page"}` |
| `userid` | 独立凭据文件中的执行用户 |
| `sysid` | 独立凭据文件中的系统接口账号 |
| `syspwd` | 独立凭据文件中的系统接口密码 |

平台会验证 `BPM_BusinessSystem` 中的系统接口账号、密码，并检查执行用户是否满足导出规则配置的 Roles。无需浏览器 Cookie 或 Bpm-Token。服务地址必须是 SOAP POST 端点，不含 `?wsdl`。认证、网关或规则运行失败时停止，不自动回退到 HTTP。

WebService 将 Request、Response 初始化为空；本包规则此时从 `params` 取目标参数，直接返回完整 `<documents>` XML 字符串。SOAP 外层为 `Envelope/Body/runRuleResponse/return`，`return` 是经过 SOAP 字符串转义的内层 XML。客户端只解析一次 SOAP 层，保留内层 XML 文本并以 UTF-8 保存，不重新序列化、不额外 HTML 解码。错误返回 `<error code="...">` 字符串，由客户端拒绝保存。SOAP 模式不依赖 `X-BPM-Record-Count`，直接验证内层 XML 恰好包含一条记录。

兼容 HTTP 模式（`--transport http`）时，URL 中的 `wf_num` 是平台路由，固定指向导出规则；目标编号放在 POST 请求体：

```text
POST <BPM应用根地址>/rule?wf_num=R_S001_BExportXml
Content-Type: application/x-www-form-urlencoded; charset=UTF-8

target_num=F_S001_A001
```

按 ID 和类型导出时，同一个 URL 的请求体改为：

```text
WF_OrUnid=记录ID&target_type=rule
```

以上两种 HTTP 写法都要求 POST，参数按表单 URL 编码。不要把 URL 的路由编号替换成目标编号。仅有 URL 路由不算提供目标；需要导出规则自身时，在请求体中显式发送 `target_num=R_S001_BExportXml`。通过引擎直接调用时，也可在 `params` 中提供上述目标参数。

HTTP 模式成功返回 HTTP 200、`application/xml;charset=UTF-8`、`X-BPM-Record-Count: 1` 和完整 `<documents><Items><WFItem ...>` XML，包含该记录的全部字段和来源表 `WF_OrTableName`。仅输出记录字段，不收集附件二进制文件。HTTP 模式下参数缺失或非法返回 400，未找到目标返回 404，查询或导出失败返回 500；无登录身份返回 401，非 POST 返回 405。错误响应为 `<error>` XML，不保存到本机。

目标编号参数使用 `target_num`，不兼容旧请求体中的 `wf_num`，旧命令行参数 `--wf-num` 改为 `--target-num`。每次仅返回一条对象记录，不再接受 `GridNum`、多个 ID 或列表全量查询。规则不创建服务器文件。更新后需重新部署兼容 WebService 的规则；旧版规则直接操作 HTTP Response，不能通过 SOAP 正常执行。

## 本机配置

需要 Python 3.9 或更高版本。将 `config/config.example.json` 复制到本机配置路径，将 `base_url` 改为实际 BPM 应用地址。省略 `output_base_dir` 时，默认导出到实际项目根目录下的 `aicoding`。

显式 `--config` 指定配置时只读取该文件。否则依次查找 `~/.config/bpm-export-xml/config.json`、当前项目的 `skills/bpm-export-xml/config/config.json`、当前 Skill 目录中的 `config/config.json`，使用第一个存在的文件，不合并多个配置。跨工具共用本机配置时，可把 `config/config.example.json` 复制到上述共享路径，并按共享配置所在目录调整凭据和 Cookie 路径。

支持的配置字段：`base_url`、`rule`、`transport`、`webservice_url`、`credentials_file`、`output_base_dir`、`project_root`、`cookie_file`、`cookie_env`、`authorization_env`、`headers_env`、`ca_file`、`verify_ssl`、`timeout`、`max_mb`。`transport` 省略时为 `webservice`，也支持 `http`；CLI 的 `--transport` 优先。`webservice_url` 为空时取 `<base_url>/WF_RunRulePort`，可用 `--webservice-url` 覆盖。`verify_ssl` 必须是 JSON 布尔值，省略时为 `false`。`rule` 表示执行导出的规则，不是目标编号；目标通过命令参数提供。不要在主配置中直接加入 `sysid`、`syspwd`、`cookie`、`token` 等凭据字段。

相对配置路径按执行目录解析；配置内的相对 `credentials_file`、`output_base_dir`、`project_root`、`cookie_file`、`ca_file` 按配置文件目录解析。CLI 传入的路径按执行目录解析。

## 认证

WebService 使用独立的凭据文件，格式参见 `config/credentials.example.json`。填写 `sysid`（业务系统接口账号）、`syspwd`（接口密码）、`userid`（执行规则的用户），三个值都必须为非空字符串。它们不是浏览器登录密码或 Cookie。从 `credentials.example.json` 创建本机的凭据文件。真实凭据文件已加入 Git 忽略。

凭据路径优先使用 `--credentials-file`，其次使用配置的 `credentials_file`。两者均未指定时，先查找当前项目的 `skills/bpm-export-xml/config/credentials.json`，不存在时查找脚本所属 Skill 的同一路径。随包配置默认指向 `~/.config/bpm/credentials.json`。项目级安装器将安装配置指向项目根目录下的 `.config/bpm/credentials.json`，并在项目文件缺失时从用户目录复制。更新保留已有的项目凭据，用户目录没有凭据时可在项目中按示例自行配置。独立的自定义配置可通过 `credentials_file` 指定实际路径。

WebService 模式不读取 Cookie 文件、Cookie/Authorization 环境变量或 HTTP 模式的自定义请求头。凭据缺失、空值、格式错误时在发送请求前停止，不输出凭据或 SOAP 报文。

显式使用 `--transport http` 时，认证方式沿用原实现：环境变量 `BPM_EXPORT_COOKIE` 存完整 Cookie 请求头的值。不要从浏览器数据库提取凭据，也不要在聊天中索要或回显其值。

随包配置通过 `cookie_file` 引用生效配置同目录的 `cookie.txt`。文件以 UTF-8 保存完整 Cookie 请求头值，不含 `Cookie:` 前缀，不是 Netscape Cookie jar，已加入 Git 忽略。可用 `--cookie-file` 覆盖配置路径；若同时设置 Cookie 文件和 Cookie 环境变量，以文件为准。

环境本身支持 Authorization 时，设置 `BPM_EXPORT_AUTHORIZATION`，内容为完整头值（如 `Bearer ...`）。是否接受此头取决于 BPM 的既有认证实现。

额外的网关或 CSRF 头可通过 `BPM_EXPORT_HEADERS` 配置，为头名称到值的 JSON 对象，不能覆盖 Host、Content-Type 等协议头。可通过 `cookie_env`、`authorization_env`、`headers_env` 配置其它环境变量名。不输出这些值。

HTTP 模式需确保执行脚本的终端继承了环境变量。登录失效后更新会话，不无限重试。两种模式均拒绝重定向、HTML、JSON、无效或截断 XML、对象编号或 ID 不匹配以及超限响应；SOAP 还拒绝 Fault、空结果、结构不符或多个返回值。HTTP 模式未设置认证头时仍会发送请求，供已通过本机代理等方式建立身份的环境使用。

HTTP 调用模式（`--transport http`）先使用配置的 `base_url` 或 CLI `--base-url` 中的协议。连接失败、非成功 HTTP 状态（含重定向和认证失败）、响应格式错误或 XML 校验失败时，再切换另一协议请求一次：HTTPS 失败后尝试 HTTP，HTTP 失败后尝试 HTTPS。仅替换 URL 的协议，主机、显式端口、路径和查询参数不变，继续使用相同的 POST 参数、Cookie 和其它请求头；不跟随服务端重定向。未指定端口时使用各协议的默认端口（HTTPS 443、HTTP 80），指定端口时保持原端口。

两次请求共用 `--timeout` 或配置 `timeout` 指定的网络总时限（默认 60 秒），每次请求分别使用响应大小上限。只有时限内还有剩余时间时才切换协议。HTTPS 请求（包括从 HTTP 切换而来）使用本次配置的 TLS 校验方式，实际跳过校验时会在 `warnings` 标记。首次请求成功时停止尝试。任一次通过 XML 校验后才保存文件，协议切换成功会在 `warnings` 标记。两次均失败且未到总时限时，错误按尝试顺序列出脱敏原因。到达总时限时，错误报告最后进入的阶段。配置或 Cookie 文件读取失败、输出路径及文件保存失败均直接返回错误。WebService 模式只请求一次。

## HTTPS 证书与导出失败排查

随包配置的 `"verify_ssl"` 默认为 `false`，使用 HTTPS 时默认跳过服务器证书和域名校验。设置 `"verify_ssl": true` 或使用 `--verify-tls` 可开启校验，并使用本机 Python 的信任配置。

非空 `ca_file` 或 `--ca-file` 也会开启校验，即使 `verify_ssl` 为 `false`。内部 CA 未受信任时，从管理员等可信渠道取得 CA 根证书及必要的中间证书，保存为 PEM 文件并加载。该方式在现有信任配置上补充 CA，仍校验域名和证书有效性。证书文件不是登录凭据，也不能代替 Cookie。

```text
python "<Skill目录>/scripts/export_xml.py" --target-num P_Demo_MainPage --ca-file "<本机路径>/ca-chain.pem"
```

上面的 CA 文件须由用户在本机准备，WebService 凭据仍从独立文件读取。不要将未校验连接返回的服务器证书自动作为可信 CA。无需修改导出规则来解决客户端的证书问题。

按默认配置导出时直接运行：

```text
python "<Skill目录>/scripts/export_xml.py" --target-num P_Demo_MainPage
```

`--insecure` 保留为本次请求跳过校验的显式选项，可覆盖 `verify_ssl: true`。`--insecure`、`--verify-tls`、`--ca-file` 三个 CLI 选项互斥；`--insecure` 也不能与配置的非空 `ca_file` 同时使用。默认跳过和显式跳过均只作用于本次请求的 SSL 上下文；HTTPS 请求的成功或失败 JSON 都通过 `warnings` 标识实际跳过校验。HTTP 请求不产生证书提示。不修改 Python 全局 SSL 工厂，不自动重试切换校验方式。

| 现象 | 含义与处理 |
| --- | --- |
| HTTPS 证书校验失败 | 尚未收到 HTTP 响应，先加载受信任的 CA；配置 Cookie 不能解决此错误 |
| WebService 系统接口账号或密码不正确 | 更新独立凭据文件中的 sysid、syspwd |
| WebService 执行用户无权限 | 检查 userid 及导出规则的 Roles |
| SOAP Fault、空返回或规则运行失败 | 检查规则注册和新版部署，服务端详细错误见日志 |
| HTTP 302 等重定向 | SOAP 模式检查服务端点及网关配置；HTTP 模式检查应用根地址和登录会话 |
| HTTP 401 / 403 | SOAP 模式检查网关访问权限；HTTP 模式检查登录会话及规则访问权限 |
| HTTP 404 / 500 | 检查目标记录、导出规则的注册部署和服务端日志 |

证书处理与认证独立。脚本不会跟随登录重定向，错误也不会输出跳转参数或凭据。规则会拒绝空用户及 `Anonymous`；HTTP 模式的 `Action` 仍保留平台登录检查，WebService 使用已有接口认证机制，不修改平台登录流程。

## 导出和保存

先将下例中的 Skill 目录替换为实际安装路径：

```text
python "<Skill目录>/scripts/export_xml.py" --target-num F_S001_A001
python "<Skill目录>/scripts/export_xml.py" --target-num P_Demo_MainPage
python "<Skill目录>/scripts/export_xml.py" --target-num R_S001_BExportXml
python "<Skill目录>/scripts/export_xml.py" --id "记录ID" --target-type rule
python "<Skill目录>/scripts/export_xml.py" --transport http --target-num F_S001_A001
```

有非空 `--target-num` 时，忽略 `--id` 和 `--target-type`，不会校验或发送后两者。没有编号时，ID 和类型缺一即报错，不发送请求。

输出根目录优先取 `--output-dir`，其次取配置的 `output_base_dir`。均未配置或配置为空时，使用 `项目根目录/aicoding`。项目根目录优先取 `--project-root`，其次取配置的 `project_root`，否则从工作目录向上找到最近的 `.git` 目录或文件；找不到时使用工作目录。全局安装时不会把 Skill 安装目录误当成项目根目录。

从响应 `<Items>` 的顶层 `WFItem` 字段生成路径，字段名称不区分大小写。对象类型目录根据来源表确定，固定使用小写 `form`、`page`、`rule`：

```text
<输出根目录>/<WF_APPID>/form/<FORMNUMBER>/<FORMNUMBER>.xml   # 表单
<输出根目录>/<WF_APPID>/form/<FORMNUMBER>/<FORMNUMBER>.html
<输出根目录>/<WF_APPID>/page/<PAGENUM>/<PAGENUM>.xml         # 页面
<输出根目录>/<WF_APPID>/page/<PAGENUM>/<PAGENUM>.html
<输出根目录>/<WF_APPID>/rule/<RULENUM>/<RULENUM>.xml         # 规则
```

例如 `WF_APPID=Demo`、`PAGENUM=P_Demo_MainPage` 默认保存为：

```text
<项目根目录>/aicoding/Demo/page/P_Demo_MainPage/P_Demo_MainPage.xml
```

WebService 保存 SOAP return 中完整 XML 字符串的 UTF-8 字节，HTTP 保存完整原始响应字节，保留格式和字段内容。编号不从记录 ID 或嵌入 HTML 推测。字段缺失或路径非法时停止。目标已存在时，脚本先将新内容写入临时文件，再把旧文件移到同目录的 `.bpm-export/`，保留原文件名并直接替换同名备份，随后安装新文件。每个文件只保留最近一次备份。旧命令中的 `--overwrite` 仍可使用，备份规则相同。网络或格式错误不会移动已有文件。

表单和页面从相同 XML 记录的字段生成 UTF-8 HTML 开发文件，字段名称不区分大小写：

| 类型 | 正文 | 脚本 |
| --- | --- | --- |
| 表单 | `FORMBODY` | `JSHEADER` |
| 页面 | `PAGEBODY` | `JSHEADER` |

HTML 提供 UTF-8 声明和基本文档结构，正文保留原字段内容，脚本原文放入 `<script type="text/javascript">`。各字段由 `<!-- BPM-EXPORT:字段名:BEGIN -->` 和 `<!-- BPM-EXPORT:字段名:END -->` 包围；`JSHEADER` 标记包围整个 script 元素。开发时保留边界标记。XML 解析只进行一次实体解码，支持 CDATA，不再对结果做 HTML 解码或格式化。开发文件未补充 BPM 平台的运行环境和依赖。

规则只保存 XML，`RuleCode` 用于导入时的版本比对。新版服务端将 CR 编码为 XML 字符引用，保留字段中的 CRLF。

正文或 `JSHEADER` 字段不存在时报错，两个文件均不写入。字段存在但内容为空时允许生成。保存前检查 XML 和开发文件目标和所需备份路径，再分别处理已有文件。写盘过程中失败时，`saved_files` 列出已成功保存的文件。若旧文件已移出而新文件写入失败，可从同目录的 `.bpm-export/` 找到旧文件。

用户明确指定 XML 文件时支持 `--output <文件路径>`，跳过自动目录；表单、页面同时在指定 XML 旁生成同名 `.html`。响应大小默认限制 64 MiB，可用 `--max-mb` 调整，单次上限最多 1024 MiB。SOAP 外层响应（包含字符串转义开销）和解包后的 XML 都受此限制。

成功退出码为 0，标准输出为 JSON，包括 `transport`、`selection`、记录数和 `files`；表单、页面各生成两个文件，规则生成一个 XML 文件，总记录数均为 1。文件信息含绝对路径、字节数、SHA-256，自动目录模式还含应用和编号。顶层 `path` 和 `sha256` 对应 XML，`bytes` 为全部文件总字节数。失败退出码为 1（参数语法错误为 2），错误 JSON 写到标准错误，不输出响应正文。

阶段耗时也写入标准错误，每行是一条 `event: timing` 的 JSON 事件。排查挂起时，`response_headers` 覆盖代理处理、DNS、连接、TLS 握手、发送请求和等待响应头，`response_read` 表示读取响应体。通过 `phase`、`status` 和 `seconds` 查看各阶段进度与耗时。日志事件不包含请求地址、凭据或响应正文。脚本只向终端输出这些事件。

### 页面导出示例

以 SparkPlatform 应用的页面 `P_SparkPlatform_aiProjectMainContent` 为例。在 BPM 项目中使用已安装的 Skill，导出和导入应配置为同一个 BPM 环境。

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

从 BPM 项目根目录执行。将命令中的 Skill 目录替换为对应 Skill 的实际安装路径。Linux 上将 `python` 换成 `python3`。

```sh
python "<导出 Skill 目录>/scripts/export_xml.py" --target-num P_SparkPlatform_aiProjectMainContent
```

## 开发文件回写与同步

开发完成后可显式使用独立的 [bpm-import-xml Skill](../../bpm-import-xml/SKILL.md)：表单正文回写 `FORMBODY`，页面正文回写 `PAGEBODY`，脚本回写 `JSHEADER`，规则从导入配置 `java_source_root` 指定的项目源码树读取 Java 文件并回写 `RuleCode`。导入 Skill 会预览差异、备份、检查版本并通过专用规则同步内容字段，其它设计配置保留服务器当前值；需先部署 `R_S001_BImportXml`。本导出 Skill 仍只导出，不执行回写或系统导入。

## 安装到三种工具

先克隆 `ai-skill-pkg` 源仓库，或在 GitHub 仓库页面选择 **Code → Download ZIP** 并解压。安装命令均从源仓库根目录运行。

### 有 Python 环境

统一安装器需要 Python 3.9+。Windows 用 `python --version` 检查版本，Linux 用 `python3 --version`。脚本只使用 Python 标准库，无需 `pip install`。

以下命令只安装 `bpm-export-xml`，默认覆盖 Codex、Cursor 和 Claude Code。每组第一条安装到用户目录，第二条安装到指定项目。请把示例路径换成实际项目根目录。可以先在命令末尾加 `--dry-run`，检查目标目录和待新增或覆盖的文件。

**Windows（PowerShell）**

```powershell
python skills/bpm/install_bpm_skills.py --skill export --scope user
python skills/bpm/install_bpm_skills.py --skill export --scope project --project-root "D:\work\bpm-project"
```

**Linux**

```bash
python3 skills/bpm/install_bpm_skills.py --skill export --scope user
python3 skills/bpm/install_bpm_skills.py --skill export --scope project --project-root "$HOME/work/bpm-project"
```

- 要安装两个 Skill，使用 `--skill all`。只安装到一种工具时，指定 `--tool codex`、`--tool cursor` 或 `--tool claude`。
- Codex 默认使用 `agents` 布局。使用 `.codex/skills` 布局时加 `--codex-layout codex`。用户级安装可以用 `--user-home <目录>` 指定用户主目录，指定后，即使设置了 `CODEX_HOME`，也按指定目录定位。
- 更新时，先在克隆的源码目录执行 `git pull`，或重新下载并解压 ZIP。沿用原安装参数并加 `--update`，可同时加 `--dry-run` 预览。安装器会保留目标目录中的额外文件和已有认证文件。修改过安装目录内的 `config/config.json` 时，更新前先备份，或按本机配置说明使用独立配置文件。

### 无 Python 环境

可以用 PowerShell 脚本自动安装，也可以手动复制文件。实际执行 XML 导出时，仍需在运行脚本的环境中提供 Python 3.9+。

#### 方式一：使用 PowerShell 安装脚本

从 `ai-skill-pkg` 源码根目录运行。Windows 使用 Windows PowerShell 5.1 或 PowerShell 7，Linux 使用已安装的 PowerShell 7（`pwsh`）。用户级和项目级安装各有一组命令。每组第一条用于预览，第二条用于安装。核对预览结果后，再运行同组的安装命令。项目级安装时，将 `-ProjectRoot` 换成实际项目根目录。

**Windows**

```powershell
# 安装到用户目录
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill export -Scope user -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill export -Scope user

# 安装到指定项目
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill export -ProjectRoot "D:\work\bpm-project" -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\skills\bpm\install_bpm_skills.ps1 -Skill export -ProjectRoot "D:\work\bpm-project"
```

Windows 上的 PowerShell 7 可使用 `pwsh.exe`。`-ExecutionPolicy Bypass` 仅作用于本次启动的进程。

**Linux**

```bash
# 安装到用户目录
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill export -Scope user -DryRun
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill export -Scope user

# 安装到指定项目
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill export -ProjectRoot "$HOME/work/bpm-project" -DryRun
pwsh -NoProfile -File ./skills/bpm/install_bpm_skills.ps1 -Skill export -ProjectRoot "$HOME/work/bpm-project"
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

2. 在解压或克隆后的 `ai-skill-pkg` 源码目录中，找到 `skills/bpm/bpm-export-xml/`。在第 1 步选定的 `skills` 目录下创建 `bpm-export-xml/` 子目录，即 `<目标目录>/bpm-export-xml/`。

3. 打开第 2 步找到的源目录，把下列文件复制到新建的 `bpm-export-xml/` 子目录，并保留路径层级。复制后，入口文件位于 `<目标目录>/bpm-export-xml/SKILL.md`。

   - `SKILL.md`
   - 所选 Skill 的 `scripts/` 目录下的 `.py` 文件，以及 `skills/bpm/shared/bpm_transport.py`，一并放到目标的 `scripts/` 中。
   - `references/` 整个目录。
   - `config/` 中的 `config.json`、`config.example.json` 和 `credentials.example.json`，放到目标的 `config/` 中。
   - 安装到 Codex 时，额外复制 `agents/openai.yaml`，放到目标的 `agents/` 中。

   复制完成后，按 [认证](#认证) 说明在本机准备 `credentials.json` 或 `cookie.txt`。

4. 手动更新时，从新版本源码复制第 3 步所列的文件。覆盖前先检查差异，保留已有认证文件和自定义配置。

### 项目级安装的 Git 忽略规则

统一安装器会在项目根目录的 `.gitignore` 中补齐以下规则。手动安装到项目时，请在 `.gitignore` 中添加缺失的规则。用户级安装可跳过这一步。

```gitignore
**/aicoding/**/.bpm-export/
**/aicoding/**/.bpm-import/
/.config/bpm/credentials.json
```

本 Skill 仅供显式调用。Codex 的 `agents/openai.yaml` 设置 `policy.allow_implicit_invocation: false`；共享 `SKILL.md` 的 frontmatter 设置 `disable-model-invocation: true`，供 Cursor、Claude Code 关闭自动调用。普通自然语言要求导出不会触发本 Skill。原生命令为 Codex 的 `$bpm-export-xml`、Cursor 和 Claude Code 的 `/bpm-export-xml`；`$bpm-export-xml` 在 Claude Code 中不是原生斜杠命令。

目录和格式参考（仅在需要核对工具兼容性时查阅）：

- Codex：`https://developers.openai.com/codex/skills`
- Cursor：`https://cursor.com/docs/context/skills`
- Claude Code：`https://code.claude.com/docs/en/skills`
