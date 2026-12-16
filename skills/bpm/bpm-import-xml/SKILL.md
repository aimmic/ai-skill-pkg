---
name: bpm-import-xml
description: 仅在显式调用 $bpm-import-xml（Codex）或 /bpm-import-xml（Cursor、Claude Code）时，将本地 HTML、XML 或项目中的 Java 源码同步到已有 BPM 页面、表单或规则，支持预览、备份和版本冲突检查。
disable-model-invocation: true
---

# BPM XML 导入

仅在用户显式调用本 Skill 时执行同步。与 bpm-export-xml 配套，但脚本、配置及安装包独立，不依赖另一 Skill 已安装。普通讨论和修改本 Skill 不触发远端写入。

同步已有页面的 `PAGEBODY`、`JSHEADER`，表单的 `FORMBODY`、`JSHEADER`，或规则的 `RuleCode`。规则源码按目标记录的 `ClassPath` 由服务端 JDK 校验编译。编译产物按 BPM 既有流程发布，详见[配置与部署](references/setup.md)。

## 调用

使用本 `SKILL.md` 所在目录中 `scripts/import_xml.py` 的绝对路径。Windows 使用 Python 3.9+ 的 `python`，无需第三方依赖。显式调用且参数已经完整时，直接执行一次脚本命令，不要先读取 Skill、配置、凭据、基线或源码文件，也不要发送网络探测请求。脚本会自行完成本地预检和所需的 BPM 请求。

### 首次访问 BPM 前

初始化 `--init`、预览 `--dry-run` 和正式导入 `--apply` 都会访问 BPM。批量以及从计划提交同样适用。只为实际脚本命令处理网络权限。

1. 先根据当前工具的权限状态判断脚本能否访问本次配置的 BPM 地址。当前执行环境允许访问，或已有覆盖本次命令的授权时，直接在获准的环境运行。
2. 已知默认环境限制访问、且工具需要审批时，通过当前工具的命令审批机制为准备执行的实际 Python 命令申请本次所需的网络权限。获准后用获准的方式发起首次调用。无需先在受限环境运行脚本或额外发送探测请求。
3. 审批被拒绝或工具无法提供所需权限时，停止并报告网络权限阻塞。纯本地文件检查和参数准备可以照常进行。

```text
python "<Skill目录>/scripts/import_xml.py" --target-num F_Demo_MainForm --apply
python "<Skill目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --apply
python "<Skill目录>/scripts/import_xml.py" --target-num R_Demo_BExample --apply
```

以下命令是按需使用的独立示例。

```text
python "<Skill目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --dry-run
python "<Skill目录>/scripts/import_xml.py" "D:/项目/页面.html" --apply
python "<Skill目录>/scripts/import_xml.py" --target-num R_Demo_BExample --baseline "D:/导出/R_Demo_BExample.xml" --apply
python "<Skill目录>/scripts/import_xml.py" "D:/项目/src/twbpm/src/demo/Rule.java" --baseline "D:/导出/R_Demo_BExample.xml" --apply
python "<Skill目录>/scripts/import_xml.py" "D:/项目/修改后.xml" --baseline "D:/项目/原始导出.xml" --apply
python "<Skill目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --transport http --apply
```

1. 确定目标文件或对象编号。按编号在 `input_base_dir` 下查找唯一的 `WF_APPID/page|form|rule/编号/编号.xml`，也可用 `--baseline` 指定原始 XML。表单和页面默认使用同目录的 `.html`，传入修改后的 XML 时须指定独立基线。明确提供规则的 `.java` 路径时直接使用该文件，解析后的路径须位于 `java_source_root` 内。未提供源码路径时，按编号在该目录下查找唯一的 `<编号>.java`。文件名不是规则编号时，使用 `--target-num` 或 `--baseline` 确定目标。源码根目录默认为项目下的 `src/twbpm/src`，可以配置为绝对路径或相对于项目根目录的路径。
2. 用户明确要求导入，或显式调用本 Skill 时仅指定对象编号且未要求预览，直接执行一次 `--apply`，由脚本完成预检、提交和结果核验。不要在 `--apply` 前单独执行预览或读取远端状态。用户要求预览或先核对差异时，只执行 `--dry-run`，需要完整候选 XML 时加 `--candidate`。脚本不指定模式时默认为只读预览。有变更且无冲突时，预览返回 `plan`。用户确认写入该预览时，用 `--plan "<plan.json 路径>" --apply`，保持同一 BPM 环境。计划失效或服务端有冲突时重新预览。
3. HTML 使用导出的 `BPM-EXPORT:PAGEBODY或FORMBODY:BEGIN/END` 与 `BPM-EXPORT:JSHEADER:BEGIN/END` 标记。保留全部标记和脚本外壳。保留正文、脚本内容及源码空白。脚本去掉导出外壳后回写，不额外解码 HTML 实体。标记缺失、重复、交叉或脚本结构非法时停止。Java 直接使用 UTF-8 源码，无需标记。
4. 脚本从原始 XML 提取记录 ID、编号、类型和应用，要求服务端精确匹配；比较基线与服务器受管理字段。统一的 LF 和 CRLF 换行视为等价，待写字段沿用服务器的统一换行格式。受管理字段有实际版本冲突时保留快照和差异，停止同步。核对并合并实际变更后才能再次提交。
5. `--apply` 在写入服务器或更新本地基线前保存服务器完整快照与原始基线。服务端在同一事务中锁行、检查旧字段 SHA-256、保存并验证后提交，再清除缓存。客户端核对提交响应的请求 ID、对象和待同步字段。Java 编译校验仅在提交新源码时执行。需要在提交后发起独立读取时使用 `--apply --readback`。服务器已是目标内容时复用预检快照。核验后仅在记录字段有差异时原子更新本地基线 XML，保留开发文件。成功后继续编辑原有 HTML 或 Java 源码并再次执行 `--apply`，无需重新导出 XML。规则结果中 `publish_required: true` 表示还应按平台流程发布并核对运行版本。
6. 失败后查看 `remote_status`。`not_attempted` 表示未发送写入请求，`rejected` 表示服务端明确拒绝写入，`unknown` 表示提交结果未确认，`committed` 表示事务已提交。`unknown` 或提交后的失败先做只读确认，通过预览确认服务器已是目标内容后，可再次执行 `--apply` 补齐落后的基线。结合 `error_code` 和 `request_id` 排查。

首次准备本地文件时，可用 `--target-num <编号> --init` 从 BPM 读取 XML，表单和页面同时生成 HTML。规则仍编辑项目里的 Java 源码。同编号有多个对象时可用 `--appid <应用ID>` 限定范围。已有对象目录时继续使用本地文件。

用户只要求同步表单或页面的正文或脚本时，使用 `--only body` 或 `--only jsheader`。预览和提交使用同一字段范围，使用 `--plan` 时由计划恢复范围。`--init`、`--only` 的服务端要求见[配置与部署](references/setup.md#初始化与按字段导入)。

用户明确要求只导入自己改过的字段时，先比较本地开发文件与同一对象的 XML 基线。提取字段和比较换行时沿用脚本规则。只改了一个字段时使用对应的 `--only`，两个字段都改过时使用默认范围，没有本地改动时直接报告。无法确定字段范围时暂停写入并说明原因。明确只要求预览时仍使用 `--dry-run`。

用户提供对象清单时，将页面、表单和规则编号写入 UTF-8 JSON 数组，每项包含 `target_num`，可选 `type`（`page`、`form` 或 `rule`）。使用 `--targets-file "<清单路径>" --dry-run`，明确要求批量写入时使用 `--apply`。批量按清单顺序独立处理各对象，单项失败后继续，按 `results` 汇报每项结果及可用的 `plan`。清单中的对象沿用按编号导入的本地目录布局。需要指定源码、基线或字段时，使用单对象命令。完整示例见[批量导入](references/setup.md#批量导入)。

## 配置与认证

默认 WebService，调用 `<base_url>/WF_RunRulePort` 的 `R_S001_BImportXml`。`--rule` 指的是执行同步的服务端规则，不是目标对象编号。源码以 UTF-8 + Base64 传输，避免平台 `Rdb.formatArg()` 修改单引号。

配置优先级：显式 `--config`，否则 `~/.config/bpm-import-xml/config.json`、`项目/skills/bpm-import-xml/config/config.json`、本 Skill 的 `config/config.json`，取第一份，不合并。服务端首次注册、配置字段、事务与部署约束见 [配置与部署](references/setup.md)。

WebService 按生效配置的 `credentials_file` 或 `--credentials-file` 读取凭据。项目级安装默认共用项目根目录下的 `.config/bpm/credentials.json`，用户级安装默认共用 `~/.config/bpm/credentials.json`。凭据包含 `sysid`、`syspwd`、`userid`，缺失或错误时停止。按 [配置与部署](references/setup.md#配置) 在本地填写。不要在聊天中索要或显示凭据，不读浏览器凭据数据库。

`--transport http` 默认使用同目录的 `cookie.txt`。如需使用 `BPM_IMPORT_COOKIE`，从生效配置移除 `cookie_file`。所有请求固定使用配置的地址和协议，写入最多发送一次，重定向直接报错。随包配置的 `verify_ssl` 默认为 `false`。使用 HTTPS 时，默认跳过证书和域名校验。可设置 `verify_ssl: true`，或使用 `--verify-tls` 或 `--ca-file` 开启校验。

## 结果与安装

每个对象默认有 60 秒的网络总时限，可用 `--timeout` 或配置 `timeout` 调整。预检、提交和可选回读共用这段时间，批量时每个对象单独计时。终端的标准错误流（stderr）实时显示请求、响应头、响应体读取和校验的阶段耗时。

报告目标环境、对象、所选和变更字段、记录数，以及可用的核验结果、快照来源 `verification_source` 和基线更新状态 `baseline_updated`。用 `files`（或失败时的 `saved_files`）报告实际文件的绝对路径、字节数和可用的 `roles`，并报告可用的 `plan`、`request_id` 和 `error_code`。可按需要读取 `changes.diff` 解释源码差异，SOAP 报文、接口原文和凭据仅用于本地处理。

有差异时，在 XML 旁的 `.bpm-import/<UTC时间-随机ID>/` 保存原始基线和服务器原值。预览有待写字段或出现预检冲突时生成 `changes.diff`。正式导入有备份且核验成功时保存核验快照。单次运行中逐字节一致的 XML 只存一份，原有名称由 `roles` 映射到实际路径。服务器、稿件和基线都一致时，默认 `files=[]`。`--backup-dir` 可指定备份根目录，历史备份按运行目录保留。

三种工具使用同一套脚本与配置。从源仓库运行统一安装器 `skills/bpm/install_bpm_skills.py --skill import`。默认项目级安装需要 `--project-root`，用户级安装使用 `--scope user`。Codex 使用 `$bpm-import-xml`，Cursor、Claude Code 使用 `/bpm-import-xml`。详细安装命令见 [配置与部署](references/setup.md#安装)。安装目录权限按当前工具正常授权机制处理。
