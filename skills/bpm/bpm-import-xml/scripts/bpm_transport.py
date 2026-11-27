"""Standalone BPM transport and XML helpers; Python 3.9+, standard library only."""


import json
import math
import os
from pathlib import Path
import re
import ssl
import tempfile
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler
import xml.etree.ElementTree as ET


DEFAULT_RULE = "R_S001_BImportXml"


DEFAULT_CONFIG = Path.home() / ".config" / "bpm-import-xml" / "config.json"


PACKAGED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "config.json"


SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"


SERVICE_NS = "http://server.ws.linkey.cn/"


TARGETS = {
    "form": ("BPM_FORMLIST", "formnumber", "F_"),
    "page": ("BPM_PAGELIST", "pagenum", "P_"),
    "rule": ("BPM_RULELIST", "rulenum", "R_"),
}


BODY_FIELDS = {"form": "formbody", "page": "pagebody"}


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
    for candidate in (DEFAULT_CONFIG, project / "skills" / "bpm-import-xml" / "config" / "config.json", PACKAGED_CONFIG):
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
               "transport", "webservice_url", "credentials_file", "input_base_dir"}
    if set(result) - allowed:
        raise ExportError("配置包含不支持的字段；请参照 config/config.example.json，不要将凭据直接写入配置。")
    for key, value in result.items():
        if key == "verify_ssl":
            if not isinstance(value, bool):
                raise ExportError("配置字段 verify_ssl 必须是布尔值 true 或 false。")
        elif key not in {"timeout", "max_mb"} and not isinstance(value, str):
            raise ExportError("配置字段 " + key + " 必须是字符串。")
    return result, path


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
        path = project / "skills/bpm-import-xml/config/credentials.json"
        if not path.is_file():
            path = PACKAGED_CONFIG.parent / "credentials.json"
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ExportError(f"无法读取 WebService 凭据文件 {path.absolute()}。请填写 UTF-8 JSON 文件，"
                          "或通过 --credentials-file 指定路径。未发送请求。") from None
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
        ("cookie_env", "BPM_IMPORT_COOKIE", "Cookie"),
        ("authorization_env", "BPM_IMPORT_AUTHORIZATION", "Authorization"),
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
            raise ExportError(f"无法读取 Cookie 文件 {path.absolute()}。请填写文件或通过 --cookie-file 指定路径。") from None
        if not headers["Cookie"]:
            raise ExportError("Cookie 文件为空。")
    extra = os.environ.get(config.get("headers_env", "BPM_IMPORT_HEADERS"), "")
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


def safe_component(value, label):
    if (not value or value in {".", ".."} or len(value) > 240
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value) or value != value.strip()
            or value.endswith(".")
            or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", value, re.IGNORECASE)):
        raise ExportError(label + " 缺失或不是合法目录名，未保存文件。")
    return value


def save_file(data, target, overwrite=False):
    target.parent.mkdir(parents=True, exist_ok=True)
    if overwrite:
        # Only replace the old file after the full new response is validated and written.
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".bpm-export-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
    else:
        # Exclusive creation also protects against a file appearing during the request.
        with target.open("xb") as stream:
            try:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                target.unlink()
                raise
