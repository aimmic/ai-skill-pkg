#!/usr/bin/env python3
"""Fetch standard BPM XML and save it locally; Python 3.9+, standard library only."""

import argparse
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import ssl
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
import xml.etree.ElementTree as ET


DEFAULT_RULE = "R_S001_BExportXml"
DEFAULT_CONFIG = Path.home() / ".config" / "bpm-export-xml" / "config.json"
PACKAGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "config.json"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
SERVICE_NS = "http://server.ws.linkey.cn/"
TARGETS = {
    "form": ("BPM_FORMLIST", "formnumber", "F_"),
    "page": ("BPM_PAGELIST", "pagenum", "P_"),
    "rule": ("BPM_RULELIST", "rulenum", "R_"),
}
BODY_FIELDS = {"form": "formbody", "page": "pagebody"}
BACKUP_DIR_NAME = ".bpm-export"


class ExportError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # An expired session commonly redirects to SSO. Never forward credentials.
        return None


def find_project_root(start=None):
    current = Path(start or Path.cwd()).expanduser().resolve()
    for directory in (current, *current.parents):
        if (directory / ".git").exists():
            return directory
    return current


def default_config(project_root=None):
    project = Path(project_root).expanduser().resolve() if project_root else find_project_root()
    for candidate in (DEFAULT_CONFIG, project / "skills" / "bpm-export-xml" / "config" / "config.json", PACKAGED_CONFIG):
        if candidate.is_file():
            return candidate
    return DEFAULT_CONFIG


def load_config(path, explicit=False):
    path = Path(path).expanduser().resolve()
    if not path.exists() and not explicit:
        return {}, path
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ExportError("无法读取配置文件，需使用 UTF-8 JSON：" + str(path)) from None
    if not isinstance(result, dict):
        raise ExportError("配置文件的根节点必须是 JSON 对象。")
    allowed = {"base_url", "rule", "output_base_dir", "project_root", "cookie_file", "cookie_env",
               "authorization_env", "headers_env", "timeout", "max_mb", "ca_file", "verify_ssl",
               "transport", "webservice_url", "credentials_file"}
    if set(result) - allowed:
        raise ExportError("配置包含不支持的字段；请参照 config/config.example.json，不要将凭据直接写入配置。")
    for key, value in result.items():
        if key == "verify_ssl":
            if not isinstance(value, bool):
                raise ExportError("配置字段 verify_ssl 必须是布尔值 true 或 false。")
        elif key not in {"timeout", "max_mb"} and not isinstance(value, str):
            raise ExportError("配置字段 " + key + " 必须是字符串。")
    return result, path


def select_target(number=None, record_id=None, target_type=None):
    number = (number or "").strip()
    if number:
        if (len(number) <= 200 and not any(ord(c) < 32 or ord(c) == 127 for c in number)
                and any(number.startswith(prefix) and len(number) > 2 for _, _, prefix in TARGETS.values())):
            # target_num takes priority: do not validate or send the other two parameters.
            return {"target_num": number}
        raise ExportError("--target-num 必须是以 F_、P_ 或 R_ 开头的有效目标对象编号。")
    record_id = (record_id or "").strip()
    target_type = (target_type or "").strip().lower()
    if not record_id or not target_type:
        raise ExportError("未指定 --target-num 时，必须同时提供 --id 和 --target-type。")
    if target_type not in TARGETS:
        raise ExportError("--target-type 只支持 form、page、rule。")
    if len(record_id) > 200 or "," in record_id or any(ord(c) < 32 or ord(c) == 127 for c in record_id):
        raise ExportError("--id 必须是单个有效记录 ID。")
    return {"WF_OrUnid": record_id, "target_type": target_type}


def target_kind(selection):
    if "target_num" in selection:
        return next(kind for kind, (_, _, prefix) in TARGETS.items() if selection["target_num"].startswith(prefix))
    return selection["target_type"]


def build_url(base_url, rule):
    if not base_url or not isinstance(base_url, str):
        raise ExportError("请设置 base_url 或 --base-url（BPM 应用根地址）。")
    parts = urlsplit(base_url.strip())
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.query
            or parts.fragment or parts.username is not None or parts.password is not None):
        raise ExportError("BPM 地址需为 HTTP(S) 应用根地址，不含账号、查询参数或片段。")
    if not re.fullmatch(r"R_[A-Za-z0-9_]+", rule):
        raise ExportError("规则编号格式无效。")
    path = parts.path.rstrip("/") + "/rule"
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode({"wf_num": rule}), ""))


def positive_number(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ExportError(name + " 必须为正数。") from None
    if not math.isfinite(number) or number <= 0:
        raise ExportError(name + " 必须为正数。")
    return number


def webservice_url(base_url, endpoint=None):
    # Reuse the same URL restrictions as the HTTP endpoint, including no embedded credentials.
    if not endpoint:
        parts = urlsplit(build_url(base_url, DEFAULT_RULE))
        path = parts.path.rsplit("/", 1)[0] + "/WF_RunRulePort"
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    parts = urlsplit(endpoint.strip())
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.query or parts.fragment
            or parts.username is not None or parts.password is not None):
        raise ExportError("webservice_url 需为不含账号、查询参数或片段的 HTTP(S) 服务地址，不使用 ?wsdl 地址。")
    return urlunsplit(parts)


def load_credentials(supplied=None, config=None, config_path=None, project_root=None):
    configured = (config or {}).get("credentials_file")
    if supplied or configured:
        path = Path(supplied or configured).expanduser()
        if not supplied and not path.is_absolute() and config_path:
            path = config_path.parent / path
    else:
        project = Path(project_root).expanduser().resolve() if project_root else find_project_root()
        path = project / "skills/bpm-export-xml/config/credentials.json"
        if not path.is_file():
            path = PACKAGED_CONFIG.parent / "credentials.json"
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ExportError("无法读取 WebService 凭据文件，请填写 skills/bpm-export-xml/config/credentials.json，"
                          "或通过 --credentials-file 指定 UTF-8 JSON 文件；未发送请求。") from None
    keys = {"sysid", "syspwd", "userid"}
    if (not isinstance(result, dict) or set(result) != keys
            or any(not isinstance(value, str) or not value.strip() or len(value) > 4096
                   or any(ord(char) < 32 for char in value) for value in result.values())):
        raise ExportError("WebService 凭据文件必须包含非空字符串 sysid、syspwd、userid，且不含其它字段或控制字符；未发送请求。")
    return result


def soap_request(rule, selection, credentials):
    # Validate the rule separately from the JSON target parameters; ElementTree escapes all XML values.
    if not re.fullmatch(r"R_[A-Za-z0-9_]+", rule):
        raise ExportError("规则编号格式无效。")
    envelope = ET.Element("{" + SOAP_NS + "}Envelope")
    ET.SubElement(envelope, "{" + SOAP_NS + "}Header")
    body = ET.SubElement(envelope, "{" + SOAP_NS + "}Body")
    operation = ET.SubElement(body, "{" + SERVICE_NS + "}runRule")
    values = {"rulenum": rule, "params": json.dumps(selection, ensure_ascii=False), **credentials}
    for name in ("rulenum", "params", "userid", "sysid", "syspwd"):
        ET.SubElement(operation, name).text = values[name]
    return ET.tostring(envelope, encoding="utf-8", xml_declaration=True)


def soap_result(data):
    try:
        text = data.decode("utf-8-sig")
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
            raise ExportError("SOAP 响应包含不允许的 DTD 或实体声明；未保存文件。")
        root = ET.fromstring(text)
    except (UnicodeDecodeError, ET.ParseError):
        raise ExportError("接口未返回完整 UTF-8 SOAP XML，请检查服务地址和规则部署；未保存文件。") from None
    if root.tag != "{" + SOAP_NS + "}Envelope":
        raise ExportError("接口未返回 SOAP 1.1 Envelope，请检查 WebService 地址；未保存文件。")
    bodies = root.findall("{" + SOAP_NS + "}Body")
    if len(bodies) != 1 or len(bodies[0]) != 1:
        raise ExportError("SOAP Body 结构无效；未保存文件。")
    operation = bodies[0][0]
    if operation.tag == "{" + SOAP_NS + "}Fault":
        raise ExportError("WebService 返回 SOAP Fault，请检查接口配置、权限和服务端日志；未保存文件。")
    if (operation.tag != "{" + SERVICE_NS + "}runRuleResponse" or len(operation) != 1
            or operation[0].tag not in {"return", "{" + SERVICE_NS + "}return"} or len(operation[0])):
        raise ExportError("SOAP 响应缺少唯一的 runRuleResponse/return 字符串；未保存文件。")
    value = operation[0].text or ""
    if not value.strip():
        raise ExportError("WebService 返回空结果，请更新部署兼容 WebService 的导出规则；未保存文件。")
    if value.strip() == "Error:sysid or syspwd error!":
        raise ExportError("WebService 系统接口账号或密码不正确；未保存文件。")
    if not value.lstrip().startswith("<"):
        if "没有权限运行此规则" in value:
            raise ExportError("WebService 执行用户没有导出规则的运行权限；未保存文件。")
        raise ExportError("WebService 规则执行失败，结果不是 XML，请检查参数、规则部署和服务端日志；未保存文件。")
    # SOAP parsing decodes its string layer once. Preserve the inner XML verbatim; never html.unescape it.
    return value.encode("utf-8")


def build_headers(config, cookie_file=None, config_path=None):
    headers = {"Accept": "application/xml", "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
    for option, default, header in (
        ("cookie_env", "BPM_EXPORT_COOKIE", "Cookie"),
        ("authorization_env", "BPM_EXPORT_AUTHORIZATION", "Authorization"),
    ):
        value = os.environ.get(config.get(option, default), "").strip()
        if value:
            headers[header] = value
    source = cookie_file or config.get("cookie_file")
    if source:
        path = Path(source).expanduser()
        if not cookie_file and not path.is_absolute() and config_path:
            path = config_path.parent / path
        try:
            headers["Cookie"] = path.read_text(encoding="utf-8-sig").strip()
        except OSError:
            raise ExportError("无法读取 Cookie 文件。") from None
        if not headers["Cookie"]:
            raise ExportError("Cookie 文件为空。")
    extra = os.environ.get(config.get("headers_env", "BPM_EXPORT_HEADERS"), "")
    if extra:
        try:
            extra = json.loads(extra)
        except ValueError:
            raise ExportError("自定义请求头环境变量必须为 JSON 对象。") from None
        if not isinstance(extra, dict):
            raise ExportError("自定义请求头环境变量必须为 JSON 对象。")
        reserved = {"host", "content-type", "content-length", "accept", "accept-encoding", "connection"}
        for name, value in extra.items():
            if not isinstance(name, str) or name.lower() in reserved:
                raise ExportError("自定义请求头包含保留字段。")
            if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
                raise ExportError("自定义请求头名称无效。")
            # Replace case-insensitively to avoid duplicate authentication headers.
            headers = {key: val for key, val in headers.items() if key.lower() != name.lower()}
            headers[name] = value
    for value in headers.values():
        if not isinstance(value, str) or "\r" in value or "\n" in value:
            raise ExportError("请求头必须为不含换行的字符串。")
        try:
            value.encode("latin-1")
        except UnicodeEncodeError:
            raise ExportError("请求头含未编码的非 Latin-1 字符。") from None
    return headers


def build_tls_context(ca_file=None, config=None, config_path=None, insecure=False, verify_tls=False):
    configured_ca = (config or {}).get("ca_file")
    if insecure and (ca_file or configured_ca):
        raise ExportError("--insecure 不能与 --ca-file 或配置的 ca_file 同时使用，请选择一种证书处理方式。")
    verify = verify_tls or ca_file or configured_ca or (config or {}).get("verify_ssl", False)
    if insecure or not verify:
        # This context is limited to this invocation; never change Python's global TLS settings.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context
    context = ssl.create_default_context()
    source = ca_file or configured_ca
    if source:
        path = Path(source).expanduser()
        if not ca_file and not path.is_absolute() and config_path:
            path = config_path.parent / path
        try:
            context.load_verify_locations(cafile=str(path))
        except (OSError, ssl.SSLError):
            raise ExportError("无法加载 CA 证书文件，请检查 ca_file 路径及 PEM 格式；未发送请求。") from None
    return context


def fetch_xml(url, selection, headers, timeout, max_bytes, tls_context=None, soap_payload=None):
    # URL wf_num dispatches the exporter; POST target_num identifies the object to export.
    body = soap_payload if soap_payload is not None else urlencode(selection).encode("utf-8")
    request = Request(url, data=body, headers=headers, method="POST")
    try:
        with build_opener(NoRedirect(), HTTPSHandler(context=tls_context)).open(request, timeout=timeout) as response:
            if response.status != 200:
                raise ExportError("接口未返回 HTTP 200；未保存文件。")
            content_type = response.headers.get_content_type()
            if content_type not in {"application/xml", "text/xml"}:
                raise ExportError("接口未返回 XML，可能登录已失效、规则未注册或访问被拒绝。")
            declared = response.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise ExportError("响应超过大小限制，未保存文件；可调整 --max-mb。")
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ExportError("响应超过大小限制，未保存文件；可调整 --max-mb。")
            if declared and declared.isdigit() and len(data) != int(declared):
                raise ExportError("响应长度不完整，未保存文件。")
            return data, response.headers.get("X-BPM-Record-Count")
    except HTTPError as error:
        status = error.code
        if soap_payload is not None and status == 500:
            try:
                fault_data = error.read(max_bytes + 1)
            finally:
                error.close()
            if len(fault_data) > max_bytes:
                raise ExportError("SOAP 错误响应超过大小限制；未保存文件。") from None
            soap_result(fault_data)
            raise ExportError("WebService 返回 HTTP 500；未保存文件。") from None
        error.close()
        if 300 <= status < 400:
            if soap_payload is not None:
                raise ExportError("WebService 返回 HTTP " + str(status)
                                  + " 重定向，请检查服务地址及网关访问配置；未跟随跳转或转发接口凭据，未保存文件。") from None
            auth_hint = ("请检查登录会话是否有效及应用地址是否正确。" if any(
                name.lower() in {"cookie", "authorization"} for name in headers)
                else "当前未携带 Cookie 或 Authorization，请配置有效 BPM 登录会话或检查应用地址。")
            raise ExportError("接口返回 HTTP " + str(status) + " 重定向；" + auth_hint
                              + "未跟随重定向或转发凭据，未保存文件。") from None
        if status in {401, 403}:
            if soap_payload is not None:
                raise ExportError("WebService 返回 HTTP " + str(status)
                                  + "，请检查服务地址和网关访问权限；未保存文件。") from None
            raise ExportError("接口返回 HTTP " + str(status)
                              + "，请检查 BPM 登录会话及导出规则的访问权限；未保存文件。") from None
        raise ExportError("接口返回 HTTP " + str(status) + "，请检查认证、参数和规则部署；未保存文件。") from None
    except (URLError, OSError, ValueError, HTTPException) as error:
        # Do not echo response bodies, URLs with credentials, or header values.
        reason = error.reason if isinstance(error, URLError) else error
        if isinstance(reason, ssl.SSLCertVerificationError):
            raise ExportError("HTTPS 服务器证书校验失败。请通过 --ca-file 或配置 ca_file 加载受信任的 CA 证书；"
                              "若需恢复默认跳过校验，可移除 CA 文件配置并使用 --insecure。尚未收到 HTTP 响应，未保存文件。") from None
        if isinstance(reason, ssl.SSLError):
            raise ExportError("HTTPS/TLS 握手失败，请检查服务器 TLS 配置和连接环境；未保存文件。") from None
        if isinstance(reason, TimeoutError):
            raise ExportError("连接或读取响应超时，请检查网络或调整 --timeout；未保存文件。") from None
        raise ExportError("请求失败，请检查网络、证书、接口地址和超时设置。") from None


def fetch_http_export(url, selection, headers, timeout, max_bytes, tls_context, warnings):
    parts = urlsplit(url)
    urls = [url]
    if parts.scheme in {"http", "https"}:
        # Only switch the scheme on this same endpoint; never follow a server-supplied redirect.
        alternate = "http" if parts.scheme == "https" else "https"
        urls.append(urlunsplit((alternate, parts.netloc, parts.path, parts.query, parts.fragment)))
    failures = []
    for candidate in urls:
        scheme = urlsplit(candidate).scheme
        if scheme == "https" and tls_context is not None and tls_context.verify_mode == ssl.CERT_NONE:
            warnings.append("本次已跳过 HTTPS 证书和域名校验。")
        try:
            data, count = fetch_xml(candidate, selection, headers, timeout, max_bytes, tls_context)
            records = validate_xml(data, selection, count)
        except ExportError as error:
            if len(urls) == 1:
                raise
            failures.append(scheme.upper() + "：" + str(error))
        else:
            if failures:
                warnings.append(parts.scheme.upper() + " 请求失败，已回退到同一地址的 "
                                + scheme.upper() + " 请求并通过 XML 校验。")
            return data, records
    raise ExportError("HTTPS 和 HTTP 请求均失败；" + "；".join(failures)) from None


def validate_xml(data, selection, expected_count=None, require_count_header=True):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ExportError("响应不是 UTF-8 XML，未保存文件。") from None
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
        raise ExportError("导出 XML 不应包含 DTD 或实体声明，未保存文件。")
    declaration = re.match(r"\s*<\?xml\b[^?]*\?>", text)
    if declaration:
        encoding = re.search(r"\bencoding\s*=\s*['\"]([^'\"]+)['\"]", declaration.group(), re.IGNORECASE)
        if encoding and encoding.group(1).lower().replace("-", "") != "utf8":
            raise ExportError("XML 声明的编码不是 UTF-8，未保存文件。")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ExportError("响应不是完整有效的 XML，未保存文件。") from None
    if root.tag == "error":
        messages = {"LOGIN_REQUIRED": "导出规则缺少有效执行用户。", "POST_REQUIRED": "导出规则拒绝当前调用方式。",
                    "MISSING_PARAMETERS": "导出规则未收到完整目标参数。", "INVALID_NUMBER": "导出规则拒绝目标编号。",
                    "INVALID_TYPE": "导出规则拒绝目标类型。", "INVALID_ID": "导出规则拒绝记录 ID。",
                    "INVALID_PARAMETERS": "导出规则拒绝参数格式。", "RECORD_NOT_FOUND": "未找到指定目标对象。",
                    "INVALID_RECORD": "导出对象记录不完整。", "EXPORT_FAILED": "服务端导出失败，请检查服务端日志。"}
        raise ExportError(messages.get(root.get("code"), "导出规则返回错误。") + "未保存文件。")
    if root.tag != "documents":
        raise ExportError("响应不是 BPM documents XML，可能返回了登录页面或错误信息。")
    records = list(root)
    if len(records) != 1 or records[0].tag != "Items":
        raise ExportError("接口应返回一条目标对象记录，未保存文件。")
    if require_count_header and expected_count != "1":
        raise ExportError("记录数响应头缺失或不是 1，请检查服务端导出规则；未保存文件。")
    table, number_field, prefix = TARGETS[target_kind(selection)]
    parsed_records = []
    for record in records:
        fields = {}
        for item in record:
            name = (item.get("name") or "").lower()
            if item.tag != "WFItem" or not name or name in fields or len(item):
                raise ExportError("XML 字段结构不符或字段重复，未保存文件。")
            fields[name] = item.text or ""
        if not fields.get("wf_orunid") or not fields.get("wf_ortablename"):
            raise ExportError("XML 缺少记录 ID 或来源表名，未保存文件。")
        if fields["wf_ortablename"].rsplit(".", 1)[-1].upper() != table:
            raise ExportError("导出记录来源表与目标类型不符，未保存文件。")
        number = fields.get(number_field, "")
        if not number.startswith(prefix) or len(number) <= 2:
            raise ExportError("XML 缺少对应类型的有效对象编号，未保存文件。")
        if "target_num" in selection and number != selection["target_num"]:
            raise ExportError("导出对象编号与请求不符，未保存文件。")
        if "WF_OrUnid" in selection and fields["wf_orunid"] != selection["WF_OrUnid"]:
            raise ExportError("导出记录 ID 与请求不符，未保存文件。")
        parsed_records.append((record, fields))
    return parsed_records


def safe_component(value, label):
    if (not value or value in {".", ".."} or len(value) > 240
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value) or value != value.strip()
            or value.endswith(".")
            or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", value, re.IGNORECASE)):
        raise ExportError(label + " 缺失或不是合法目录名，未保存文件。")
    return value


def check_target(result, suffix=".xml"):
    name = result.name
    if (result.suffix.lower() != suffix or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name.endswith((".", " ")) or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.IGNORECASE)):
        raise ExportError("目标必须是合法的 " + suffix + " 文件名。")
    if result.is_symlink() or (result.exists() and not result.is_file()):
        raise ExportError("目标必须是普通文件，不能是目录或符号链接。")
    return result


def backup_target(target):
    if not target.exists():
        return None
    directory = target.parent / BACKUP_DIR_NAME
    if (directory.is_symlink() or (directory.exists() and not directory.is_dir())
            or directory.resolve() != target.parent.resolve() / BACKUP_DIR_NAME):
        raise ExportError(f"备份路径 {BACKUP_DIR_NAME} 必须是目标文件同级的普通目录。")
    backup = directory / target.name
    if backup.is_symlink() or (backup.exists() and not backup.is_file()):
        raise ExportError("同名备份必须是普通文件，不能是目录或符号链接。")
    return backup


def explicit_target(args):
    supplied = Path(args.output).expanduser()
    return check_target(supplied.parent.resolve() / supplied.name)


def output_root(args, config, config_path):
    configured = args.output_dir or config.get("output_base_dir")
    if configured:
        root = Path(configured).expanduser()
        if not args.output_dir and not root.is_absolute():
            root = config_path.parent / root
        return root.resolve()
    project = args.project_root or config.get("project_root")
    if project:
        project = Path(project).expanduser()
        if not args.project_root and not project.is_absolute():
            project = config_path.parent / project
        project = project.resolve()
        if not project.is_dir():
            raise ExportError("配置的项目根目录不存在。")
    else:
        project = find_project_root()
    return project / "aicoding"


def development_html(fields, kind):
    body_field = BODY_FIELDS[kind]
    for name in (body_field, "jsheader"):
        if name not in fields:
            raise ExportError("XML 缺少 " + name.upper() + " 字段，无法生成开发 HTML；未保存文件。")
    # Keep field text intact. The markers separate editable content from the HTML wrapper.
    body_name = body_field.upper()
    return ("<!DOCTYPE html>\n<html>\n<head>\n<meta charset=\"UTF-8\">\n</head>\n<body>\n"
            + "<!-- BPM-EXPORT:" + body_name + ":BEGIN -->\n" + fields[body_field]
            + "\n<!-- BPM-EXPORT:" + body_name + ":END -->\n"
            + "<!-- BPM-EXPORT:JSHEADER:BEGIN -->\n<script type=\"text/javascript\">\n"
            + fields["jsheader"] + "\n</script>\n<!-- BPM-EXPORT:JSHEADER:END -->\n"
            + "</body>\n</html>\n").encode("utf-8")


def build_output_plan(data, records, args, config, config_path):
    _, fields = records[0]
    table = fields["wf_ortablename"].rsplit(".", 1)[-1].upper()
    kind, number_field = next((kind, field) for kind, (name, field, _) in TARGETS.items() if name == table)
    metadata = {"records": 1}
    if args.output:
        target = explicit_target(args)
    else:
        root = output_root(args, config, config_path)
        app = safe_component(fields.get("wf_appid", ""), "WF_APPID")
        number = safe_component(fields.get(number_field, ""), number_field.upper())
        target = root / app / kind / number / (number + ".xml")
        try:
            target.resolve().relative_to(root)
        except ValueError:
            raise ExportError("XML 生成的路径越出了输出根目录，未保存文件。") from None
        check_target(target)
        metadata.update({"appid": app, "number": number, "id": fields["wf_orunid"]})
    # Preserve the complete original response, including formatting and field contents.
    plan = [(target, data, metadata)]
    if kind in BODY_FIELDS:
        html_target = check_target(target.with_suffix(".html"), suffix=".html")
        plan.append((html_target, development_html(fields, kind), metadata.copy()))
    return plan


def save_file(data, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # Stage the complete replacement before moving the current file.
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".bpm-export-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        check_target(target, suffix=target.suffix.lower())
        backup = backup_target(target)
        if backup is not None:
            backup.parent.mkdir(exist_ok=True)
            os.replace(target, backup)
        # Fail if a concurrent writer has already created a new target.
        if os.name == "nt":
            temporary.rename(target)
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def parser():
    result = argparse.ArgumentParser(description="按对象编号或记录 ID + 类型导出一条表单、页面或规则 XML。")
    result.add_argument("--config", help="JSON 配置；默认依次查找本机共享配置、项目配置、Skill 内置配置")
    result.add_argument("--base-url", help="BPM 应用根地址，例如 https://bpm.example.com/bpm")
    result.add_argument("--rule", help="执行导出的规则编号，默认 R_S001_BExportXml；与目标对象编号不同")
    result.add_argument("--transport", choices=["webservice", "http"], help="调用方式，默认 webservice；http 使用 Cookie 接口，失败后切换 HTTP/HTTPS 再试一次")
    result.add_argument("--webservice-url", help="SOAP 服务地址，默认 <base_url>/WF_RunRulePort，不含 ?wsdl")
    result.add_argument("--credentials-file", help="独立 WebService 凭据 JSON，包含 sysid、syspwd、userid")
    result.add_argument("--target-num", help="目标编号：F_ 表单、P_ 页面、R_ 规则；有值时忽略 --id 和 --target-type")
    result.add_argument("--id", help="单个 WF_OrUnid，未指定 --target-num 时必填")
    result.add_argument("--target-type", help="form、page 或 rule，未指定 --target-num 时必填")
    targets = result.add_mutually_exclusive_group()
    targets.add_argument("--output", help="指定 XML 文件路径；表单、页面同时生成同目录同名 .html")
    targets.add_argument("--output-dir", help="输出根目录，自动追加 WF_APPID/对象类型(form、page、rule)/对象编号/编号.xml")
    result.add_argument("--project-root", help="项目根目录；未配置 output_base_dir 时使用此目录下的 aicoding")
    result.add_argument("--cookie-file", help="UTF-8 Cookie 请求头值文件，不在日志中显示")
    tls = result.add_mutually_exclusive_group()
    tls.add_argument("--ca-file", help="受信任 CA 证书的 PEM 文件；优先于配置 ca_file")
    tls.add_argument("--insecure", action="store_true", help="本次跳过 HTTPS 证书和域名校验（默认行为），可覆盖 verify_ssl=true")
    tls.add_argument("--verify-tls", action="store_true", help="本次开启 HTTPS 证书和域名校验；也可配置 verify_ssl=true")
    result.add_argument("--timeout", type=float, help="请求超时秒数，默认 60")
    result.add_argument("--max-mb", type=float, help="响应上限 MiB，默认 64")
    # Keep existing invocations valid. All exports now back up existing files.
    result.add_argument("--overwrite", action="store_true", help=argparse.SUPPRESS)
    return result


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    written = []
    warnings = []
    try:
        config, config_path = load_config(args.config or default_config(args.project_root), explicit=bool(args.config))
        selection = select_target(args.target_num, args.id, args.target_type)
        rule = args.rule or config.get("rule", DEFAULT_RULE)
        transport = args.transport or config.get("transport", "webservice")
        if transport not in {"webservice", "http"}:
            raise ExportError("transport 只支持 webservice 或 http。")
        base_url = args.base_url or config.get("base_url")
        url = (webservice_url(base_url, args.webservice_url or config.get("webservice_url"))
               if transport == "webservice" else build_url(base_url, rule))
        if args.output:
            target = explicit_target(args)
            if target_kind(selection) in BODY_FIELDS:
                check_target(target.with_suffix(".html"), suffix=".html")
        payload = None
        if transport == "webservice":
            credentials = load_credentials(args.credentials_file, config, config_path, args.project_root)
            payload = soap_request(rule, selection, credentials)
            headers = {"Accept": "text/xml", "Content-Type": "text/xml; charset=UTF-8", "SOAPAction": '""'}
        else:
            headers = build_headers(config, args.cookie_file, config_path)
        tls_context = build_tls_context(args.ca_file, config, config_path, args.insecure, args.verify_tls)
        if transport == "webservice" and urlsplit(url).scheme == "https" and tls_context.verify_mode == ssl.CERT_NONE:
            warnings.append("本次已跳过 HTTPS 证书和域名校验。")
        timeout = positive_number(args.timeout if args.timeout is not None else config.get("timeout", 60), "timeout")
        max_mb = positive_number(args.max_mb if args.max_mb is not None else config.get("max_mb", 64), "max_mb")
        if max_mb > 1024:
            raise ExportError("单次响应上限最多为 1024 MiB。")
        max_bytes = int(max_mb * 1024 * 1024)
        if max_bytes < 1:
            raise ExportError("响应大小上限不能小于 1 字节。")
        if transport == "webservice":
            data, expected_count = fetch_xml(url, selection, headers, timeout, max_bytes, tls_context, payload)
            data = soap_result(data)
            if len(data) > max_bytes:
                raise ExportError("导出 XML 超过大小限制；未保存文件。")
            records = validate_xml(data, selection, expected_count, require_count_header=False)
        else:
            data, records = fetch_http_export(url, selection, headers, timeout, max_bytes, tls_context, warnings)
        plan = build_output_plan(data, records, args, config, config_path)
        for target, _, _ in plan:
            backup_target(target)
        for target, content, metadata in plan:
            save_file(content, target)
            written.append({"path": str(target), "bytes": len(content),
                            "sha256": hashlib.sha256(content).hexdigest(), **metadata})
        summary = {"status": "ok", "records": len(records), "files": written,
                   "bytes": sum(item["bytes"] for item in written), "selection": selection, "rule": rule,
                   "transport": transport}
        summary.update({key: written[0][key] for key in ("path", "sha256")})
        if warnings:
            summary["warnings"] = warnings
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except ExportError as error:
        print(json.dumps({"status": "error", "message": str(error), "saved_files": written,
                          **({"warnings": warnings} if warnings else {})}, ensure_ascii=False), file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print(json.dumps({"status": "error", "message": "读取或保存失败，请检查文件权限、目标是否存在以及配置值。",
                          "saved_files": written, **({"warnings": warnings} if warnings else {})}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
