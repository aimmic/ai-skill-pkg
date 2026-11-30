---
name: bpm-import-xml
description: 仅在显式调用 $bpm-import-xml（Codex）或 /bpm-import-xml（Cursor、Claude Code）时，将本地 HTML 标记区块或 XML 内容字段同步到已有 BPM 页面、表单，支持预览、备份和版本冲突检查。
disable-model-invocation: true
---

# BPM XML 导入

仅在用户显式调用本 Skill 时执行同步。与 bpm-export-xml 配套，但脚本、配置及安装包独立，不依赖另一 Skill 已安装。普通讨论和修改本 Skill 不触发远端写入。

第一版只同步已有页面的 `PAGEBODY`、`JSHEADER`，或已有表单的 `FORMBODY`、`JSHEADER`；保留服务器当前的其它配置。拒绝规则、导航树、新对象创建和整条设计配置覆盖。要扩展这些能力时先实现对应保存和编译流程，不改调其它旧接口绕过限制。

## 调用

使用本 `SKILL.md` 所在目录中 `scripts/import_xml.py` 的绝对路径。Windows 使用 Python 3.9+ 的 `python`，无需第三方依赖。

```text
python "<Skill目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --dry-run
python "<Skill目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --apply
python "<Skill目录>/scripts/import_xml.py" "D:/项目/页面.html" --apply
python "<Skill目录>/scripts/import_xml.py" "D:/项目/修改后.xml" --baseline "D:/项目/原始导出.xml" --apply
python "<Skill目录>/scripts/import_xml.py" --target-num P_Demo_MainPage --transport http --apply
```

1. 确定目标文件或对象编号。提供 HTML 时使用同名 XML 作为原始基线，也可 `--baseline` 指定；XML 输入必须明确提供另一份原始基线，不能把修改后的 XML 同时当基线。只有对象编号时，在配置 `input_base_dir` 下按 `WF_APPID/page或form/编号/编号.xml` 唯一定位，优先使用旁边的 HTML。找不到或多个匹配时报错，不猜编号、记录 ID 或目标环境。
2. 用户明确要求导入（例如用本 Skill 指定页面编号且未要求预览）时，直接执行一次 `--apply`，由脚本完成预检和提交。用户只要求预览时用 `--dry-run`，需要完整候选 XML 时加 `--candidate`。脚本不指定模式时默认为只读预览。
3. HTML 使用导出的 `BPM-EXPORT:PAGEBODY或FORMBODY:BEGIN/END` 与 `BPM-EXPORT:JSHEADER:BEGIN/END` 标记。保留全部标记和脚本外壳。保留正文、脚本内容及源码空白。脚本去掉导出外壳后回写，不额外解码 HTML 实体。标记缺失、重复、交叉或脚本结构非法时停止。
4. 脚本从原始 XML 提取记录 ID、编号、类型和应用，要求服务端精确匹配；比较基线与服务器受管理字段。统一的 LF 和 CRLF 换行视为等价，待写字段沿用服务器的统一换行格式。正文或脚本有实际版本冲突时保留快照和差异，停止同步。核对并合并实际变更后才能再次提交。
5. `--apply` 在写入服务器或更新本地基线前保存服务器完整快照与原始基线。服务端在同一事务中锁行、检查旧字段 SHA-256、保存并验证后提交，再清除缓存。客户端核对提交响应的请求 ID、对象和两个字段。需要在提交后发起独立读取时使用 `--apply --readback`。服务器已是目标内容时复用预检快照。核验后仅在记录字段有差异时原子更新本地基线 XML，保留开发 HTML。
6. 失败后查看 `remote_status`。`not_attempted` 表示未发送写入请求，`rejected` 表示服务端明确拒绝写入，`unknown` 表示提交结果未确认，`committed` 表示事务已提交。`unknown` 或提交后的失败先做只读确认，通过预览确认服务器已是目标内容后，可再次执行 `--apply` 补齐落后的基线。结合 `error_code` 和 `request_id` 排查。

## 配置与认证

默认 WebService，调用 `<base_url>/WF_RunRulePort` 的 `R_S001_BImportXml`。`--rule` 指的是执行同步的服务端规则，不是目标对象编号。源码以 UTF-8 + Base64 传输，避免平台 `Rdb.formatArg()` 修改单引号。

配置优先级：显式 `--config`，否则 `~/.config/bpm-import-xml/config.json`、`项目/skills/bpm-import-xml/config/config.json`、本 Skill 的 `config/config.json`，取第一份，不合并。服务端首次注册、配置字段、事务与部署约束见 [配置与部署](references/setup.md)。

WebService 按生效配置的 `credentials_file` 或 `--credentials-file` 读取凭据。项目级安装默认共用项目根目录下的 `.config/bpm/credentials.json`，用户级安装默认共用 `~/.config/bpm/credentials.json`。凭据包含 `sysid`、`syspwd`、`userid`，缺失或错误时停止。按 [配置与部署](references/setup.md#配置) 在本地填写。不要在聊天中索要或显示凭据，不读浏览器凭据数据库。

`--transport http` 默认使用同目录的 `cookie.txt`。如需使用 `BPM_IMPORT_COOKIE`，从生效配置移除 `cookie_file`。所有请求固定使用配置的地址和协议，写入最多发送一次，重定向直接报错。随包配置的 `verify_ssl` 默认为 `false`。使用 HTTPS 时，默认跳过证书和域名校验。可设置 `verify_ssl: true`，或使用 `--verify-tls` 或 `--ca-file` 开启校验。

## 结果与安装

报告目标环境、对象、变更字段、记录数，以及核验结果、快照来源 `verification_source` 和基线更新状态 `baseline_updated`。用 `files`（或失败时的 `saved_files`）报告实际文件的绝对路径、字节数和 `roles` 所列用途，并报告可用的 `request_id` 和 `error_code`。可按需要读取 `changes.diff` 解释源码差异，SOAP 报文、接口原文和凭据仅用于本地处理。

有差异时，在 XML 旁的 `.bpm-import/<UTC时间-随机ID>/` 保存原始基线和服务器原值。预览有待写字段或出现预检冲突时生成 `changes.diff`。正式导入有备份且核验成功时保存核验快照。单次运行中逐字节一致的 XML 只存一份，原有名称由 `roles` 映射到实际路径。服务器、稿件和基线都一致时，默认 `files=[]`。`--backup-dir` 可指定备份根目录，历史备份按运行目录保留。

三种工具使用同一套脚本与配置。从源仓库运行统一安装器 `skills/bpm/install_bpm_skills.py --skill import`。默认项目级安装需要 `--project-root`，用户级安装使用 `--scope user`。Codex 使用 `$bpm-import-xml`，Cursor、Claude Code 使用 `/bpm-import-xml`。详细安装命令见 [配置与部署](references/setup.md#安装)。网络或安装目录权限按当前工具正常授权机制处理。
