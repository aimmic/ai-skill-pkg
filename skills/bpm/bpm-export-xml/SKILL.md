---
name: bpm-export-xml
description: 仅在用户显式调用 $bpm-export-xml（Codex）或 /bpm-export-xml（Cursor、Claude Code）时，导出 BPM 表单、页面、规则的完整 XML，并为表单和页面生成同目录的 HTML 开发文件。
disable-model-invocation: true
---

# BPM XML 导出

仅在用户使用当前工具对应的命令明确调用本 Skill 时执行导出：Codex 使用 `$bpm-export-xml`，Cursor、Claude Code 使用 `/bpm-export-xml`。普通自然语言请求、提到 Skill 名称、讨论或修改本 Skill 都不触发下载。显式调用后，可在同一次导出任务中补充对象编号、记录 ID 等必要参数。

使用本包的 Python 脚本请求 `R_S001_BExportXml`，默认通过 BPM WebService 调用，每次导出一个对象。提取 SOAP 返回的完整 XML 字符串并以 UTF-8 保存，不通过模型转录、重新序列化或 HTML 解码；兼容 HTTP 模式保存原始 XML 响应字节。

表单、页面同时生成与 XML 同目录、同名的 `.html`：表单使用 `FORMBODY` 和 `JSHEADER`，页面使用 `PAGEBODY` 和 `JSHEADER`。正文原文放入 HTML 正文区块，`JSHEADER` 原文放入 `<script>` 区块；两部分使用 `BPM-EXPORT:字段名:BEGIN/END` 注释标记，开发时保留标记。读取 XML 字段值，不再对内容做 HTML 实体解码，不格式化或改写字段文本。规则仅导出完整 XML，作为导入时的版本基线。

## 快速导出

显式调用已提供对象编号时，直接执行一次脚本调用。不要在脚本前读取 Skill、配置、凭据或目标文件，也不要先发送探测请求。使用本 `SKILL.md` 所在目录下脚本的绝对路径，并把用户给的编号作为单独的参数传入。脚本会自行读取配置和凭据、请求 BPM、校验响应、备份旧文件并保存结果。

### 首次访问 BPM 前

按编号或记录 ID 导出时，只为实际脚本命令处理网络权限。

1. 先根据当前工具的权限状态判断脚本能否访问本次配置的 BPM 地址。当前执行环境允许访问，或已有覆盖本次命令的授权时，直接在获准的环境运行。
2. 已知默认环境限制访问、且工具需要审批时，通过当前工具的命令审批机制为准备执行的实际 Python 命令申请本次所需的网络权限。获准后用获准的方式发起首次调用。无需先在受限环境运行脚本或额外发送探测请求。
3. 审批被拒绝或工具无法提供所需权限时，停止并报告网络权限阻塞。纯本地文件检查和参数准备可以照常进行。

```powershell
python "<本 Skill 绝对目录>/scripts/export_xml.py" --target-num "<对象编号>"
```

按 ID 导出时，将 `--target-num` 换成 `--id "<记录 ID>" --target-type form|page|rule`，类型取其中一个。参数不足时只补齐缺失项。

脚本退出码为 `0` 且返回 `status: ok` 时，直接根据 `records`、`files` 和 `warnings` 汇报。常规调用按这一步完成。不要为成功结果额外读取配置、文件或复算 SHA-256。失败时使用脚本返回的脱敏信息排查。

## 进阶参数与排查

下列细节供指定配置、覆盖参数或处理失败时使用。

1. 确定 BPM 应用根地址和目标参数。有对象编号时使用 `--target-num`，忽略 `--id` 和 `--target-type`；没有编号时必须同时使用 `--id` 和 `--target-type`。不要猜测编号或记录 ID。

| 目标类型 | 编号前缀 | 数据表 | 编号字段 |
| --- | --- | --- | --- |
| `form`（表单） | `F_` | `BPM_FORMLIST` | `FORMNUMBER` |
| `page`（页面） | `P_` | `BPM_PAGELIST` | `PAGENUM` |
| `rule`（规则） | `R_` | `BPM_RULELIST` | `RULENUM` |

按编号查询时，同编号记录按 `WF_LASTMODIFIED` 降序取最新一条，空时间排在最后；时间相同时按 `WF_ORUNID` 降序确定一条。按 ID 和类型查询时取该 ID 对应的记录。没有找到对象时报错。接口每次返回一条记录，不再接受列表编号或多个 ID。

2. 显式 `--config` 优先；否则依次查找 `~/.config/bpm-export-xml/config.json`、`项目根目录/skills/bpm-export-xml/config/config.json`、本 Skill 目录的 `config/config.json`，使用第一个存在的配置。调用方式 `transport` 默认为 `webservice`。WebService 凭据文件包含非空 `sysid`、`syspwd`、`userid`，路径由生效配置的 `credentials_file` 或 `--credentials-file` 指定。项目级安装默认共用项目根目录下的 `.config/bpm/credentials.json`，用户级安装默认共用 `~/.config/bpm/credentials.json`。凭据缺失或错误时停止，不自动改用 Cookie。不要要求用户在聊天中发送凭据，不读取浏览器凭据数据库，不输出凭据。首次配置、服务端部署和详细契约见 [配置与部署](references/setup.md)。

WebService 使用 `<base_url>/WF_RunRulePort`，可通过 `webservice_url` 或 `--webservice-url` 指定服务端点，不填 `?wsdl` 查询地址。仅发送接口凭据，不读取或携带 HTTP 模式的 Cookie、Authorization、自定义环境请求头。显式 `--transport http` 可切换原调用方式，读取 `BPM_EXPORT_COOKIE`、`BPM_EXPORT_AUTHORIZATION` 或配置的 Cookie 文件。随包配置的 `cookie_file` 指向生效配置同目录的 `cookie.txt`。

HTTP 调用模式先使用配置地址或 `--base-url` 指定的协议；若连接、HTTP 状态、响应格式或 XML 校验失败，再切换另一协议请求一次：HTTPS 失败后尝试 HTTP，HTTP 失败后尝试 HTTPS。切换时保留主机、显式端口、路径、查询参数、POST 参数和认证头，HTTPS 仍使用本次配置的 TLS 校验方式。任一次成功且 XML 校验通过后保存文件；切换成功会在 `warnings` 标记，两次均失败时汇总两次脱敏错误。每次导出最多请求两次。配置、凭据文件和本地保存错误不触发协议切换；WebService 模式不切换协议。

随包配置的 `verify_ssl` 默认为 `false`。使用 HTTPS 时，默认跳过证书和域名校验。可设置 `verify_ssl: true` 或使用 `--verify-tls` 开启校验。内部 CA 环境使用配置 `ca_file` 或 `--ca-file` 指定可信 CA 的 PEM 文件，同时开启校验；配置内相对路径按配置文件目录解析。`--insecure` 可在本次请求跳过校验，覆盖 `verify_ssl: true`，但不能与非空 CA 文件同时使用。脚本仅设置本次请求的 SSL 上下文，`warnings` 会标识实际跳过校验的 HTTPS 请求。证书处理与登录状态是两个独立问题；出现 302 时检查登录会话和地址，不自动跟随门户跳转、转发凭据或改为匿名访问。

3. Windows 使用 `python`，其他系统使用可用的 Python 3。Python 需为 3.9 或以上，无第三方依赖。

`--timeout`（或配置 `timeout`）设定整个网络请求的总时限，默认 60 秒，包含域名解析、连接、TLS 握手、等待响应头和读取响应体。HTTP 模式的两次协议尝试共用这段时间。超时后脚本报告最后进入的阶段并退出。阶段日志实时写入本机终端的标准错误流（stderr），成功结果仍由标准输出（stdout）返回。配置读取、响应校验和本地保存也会记录耗时。

WebService 的 `rulenum` 指向导出规则，`params` 为包含 `target_num` 或 ID + 类型的 JSON 字符串；执行用户与系统接口凭据从独立文件读取。HTTP 模式的 URL 参数 `wf_num=R_S001_BExportXml` 用于平台执行导出规则，POST 表单的 `target_num` 是目标对象编号。`--rule` 仅用于指定执行导出的规则编号，不能代替 `--target-num`。未指定目标时不会默认导出规则自身。

输出根目录读取配置的 `output_base_dir`；没有配置或值为空时使用 `项目根目录/aicoding`。项目根目录优先用 `--project-root` 或配置的 `project_root`，否则从执行目录向上查找最近的 `.git`，找不到时使用执行目录。

从 XML 顶层字段生成 `根目录/WF_APPID/对象类型/对象编号/对象编号.xml`：对象类型目录根据来源表确定，表单使用 `form`，页面使用 `page`，规则使用 `rule`。表单编号取 `FORMNUMBER`，页面编号取 `PAGENUM`，规则编号取 `RULENUM`，字段名称不区分大小写。不要从记录 ID 或 XML 内嵌的 HTML 推测目录。目录信息缺失或非法时停止。

`--output-dir` 可覆盖配置中的根目录，仍追加上述子目录。用户明确指定 XML 文件路径时使用 `--output`，表单、页面同时在该 XML 旁生成同名 `.html`。参数值须按当前 shell 正确引用，不把用户输入直接拼接成可执行代码。

4. 校验响应并检查全部目标后保存。表单或页面缺少正文或 `JSHEADER` 字段时报错，字段存在但值为空时允许生成。目标 XML 或开发文件已存在时，先把旧文件移到同目录的 `.bpm-export/`，保留原文件名，直接替换同名备份，再写入新文件。首次导出时无需创建 `.bpm-export/`。目标目录受工具权限限制时，使用当前工具的正常授权机制。
5. 成功后根据脚本 `files` 报告 XML 和开发文件的绝对路径、记录数和文件大小；顶层 `path` 和 `sha256` 始终对应 XML，`transport` 表示实际调用方式。失败时报告脚本的脱敏错误，不输出 SOAP 报文、凭据文件或响应正文；若 `saved_files` 非空，列出已保存文件。不得把 SOAP 外层、Fault、登录页面、JSON 错误或不完整响应保存成 XML，不擅自改用原 B019/B020 接口。

## 首次配置与部署

首次使用、修改默认地址/目录、部署规则或在其它工具安装时，阅读 [配置与部署](references/setup.md)。部署所需的 Java 规则源码从 `ai-skill-pkg` 仓库取用，路径见上述说明。规则尚未部署时，明确说明此步骤尚未完成。

同步修改后的 HTML 或项目中的 Java 源码请显式使用独立的 `bpm-import-xml` Skill，见 [导入](references/setup.md#开发文件回写与同步)。当前 Skill 仅执行导出和生成开发文件。

## 工具调用

- Codex：`$bpm-export-xml`。
- Cursor：`/bpm-export-xml`。
- Claude Code：`/bpm-export-xml`。

Codex 通过 `agents/openai.yaml` 的 `policy.allow_implicit_invocation: false` 关闭隐式调用；Cursor、Claude Code 通过本文件头部的 `disable-model-invocation: true` 关闭自动调用。不得根据自然语言自行选择本 Skill 执行导出。

三种工具执行同一套脚本、配置查找规则和目录规则。文件保存在脚本执行所在机器；远程开发环境中的脚本会保存到远程机器。
