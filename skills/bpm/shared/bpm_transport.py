"""Shared transport and file helpers for the BPM XML skills (Python 3.9+)."""


from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import ssl
import tempfile
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
import xml.etree.ElementTree as ET

SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"

SERVICE_NS = "http://server.ws.linkey.cn/"

TARGETS = {
    "form": ("BPM_FORMLIST", "formnumber", "F_"),
    "page": ("BPM_PAGELIST", "pagenum", "P_"),
    "rule": ("BPM_RULELIST", "rulenum", "R_"),
}

BODY_FIELDS = {"form": "formbody", "page": "pagebody"}


class TransportError(Exception):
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


def default_config(skill_dir, project_root=None):
    project = Path(project_root).expanduser().resolve() if project_root else find_project_root()
    name = skill_dir.name
    user_config = Path.home() / ".config" / name / "config.json"
    for candidate in (user_config, project / "skills" / name / "config" / "config.json",
                      skill_dir / "config" / "config.json"):
        if candidate.is_file():
            return candidate
    return user_config


def load_config(path, explicit=False, *, extra_fields=()):
    path = Path(path).expanduser().resolve()
    if not path.exists() and not explicit:
        return {}, path
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise TransportError("无法读取配置文件，需使用 UTF-8 JSON：" + str(path)) from None
    if not isinstance(result, dict):
        raise TransportError("配置文件的根节点必须是 JSON 对象。")
    allowed = {"base_url", "rule", "output_base_dir", "project_root", "cookie_file", "cookie_env",
               "authorization_env", "headers_env", "timeout", "max_mb", "ca_file", "verify_ssl",
               "transport", "webservice_url", "credentials_file"}
    if set(result) - allowed - set(extra_fields):
        raise TransportError("配置包含不支持的字段；请参照 config/config.example.json，不要将凭据直接写入配置。")
    for key, value in result.items():
        if key == "verify_ssl":
            if not isinstance(value, bool):
                raise TransportError("配置字段 verify_ssl 必须是布尔值 true 或 false。")
        elif key not in {"timeout", "max_mb"} and not isinstance(value, str):
            raise TransportError("配置字段 " + key + " 必须是字符串。")
    return result, path


def base_url_parts(base_url):
    if not base_url or not isinstance(base_url, str):
        raise TransportError("请设置 base_url 或 --base-url（BPM 应用根地址）。")
    parts = urlsplit(base_url.strip())
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.query
            or parts.fragment or parts.username is not None or parts.password is not None):
        raise TransportError("BPM 地址需为 HTTP(S) 应用根地址，不含账号、查询参数或片段。")
    return parts


def build_url(base_url, rule):
    parts = base_url_parts(base_url)
    validate_rule(rule)
    path = parts.path.rstrip("/") + "/rule"
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode({"wf_num": rule}), ""))


def positive_number(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise TransportError(name + " 必须为正数。") from None
    if not math.isfinite(number) or number <= 0:
        raise TransportError(name + " 必须为正数。")
    return number


def webservice_url(base_url, endpoint=None):
    # Reuse the same URL restrictions as the HTTP endpoint, including no embedded credentials.
    if not endpoint:
        parts = base_url_parts(base_url)
        path = parts.path.rstrip("/") + "/WF_RunRulePort"
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    parts = urlsplit(endpoint.strip())
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.query or parts.fragment
            or parts.username is not None or parts.password is not None):
        raise TransportError("webservice_url 需为不含账号、查询参数或片段的 HTTP(S) 服务地址，不使用 ?wsdl 地址。")
    return urlunsplit(parts)


def load_credentials(supplied=None, config=None, config_path=None, project_root=None, *, skill_dir):
    configured = (config or {}).get("credentials_file")
    if supplied or configured:
        path = Path(supplied or configured).expanduser()
        if not supplied and not path.is_absolute() and config_path:
            path = config_path.parent / path
    else:
        project = Path(project_root).expanduser().resolve() if project_root else find_project_root()
        path = project / "skills" / skill_dir.name / "config" / "credentials.json"
        if not path.is_file():
            path = skill_dir / "config" / "credentials.json"
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise TransportError(f"无法读取 WebService 凭据文件 {path.absolute()}。请填写 UTF-8 JSON 文件，"
                          "或通过 --credentials-file 指定路径。未发送请求。") from None
    keys = {"sysid", "syspwd", "userid"}
    if (not isinstance(result, dict) or set(result) != keys
            or any(not isinstance(value, str) or not value.strip() or len(value) > 4096
                   or any(ord(char) < 32 for char in value) for value in result.values())):
        raise TransportError("WebService 凭据文件必须包含非空字符串 sysid、syspwd、userid，且不含其它字段或控制字符；未发送请求。")
    return result


def validate_rule(rule):
    if not re.fullmatch(r"R_[A-Za-z0-9_]+", rule):
        raise TransportError("规则编号格式无效。")


def soap_request(rule, selection, credentials):
    validate_rule(rule)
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
            raise TransportError("SOAP 响应包含不允许的 DTD 或实体声明；未保存文件。")
        root = ET.fromstring(text)
    except (UnicodeDecodeError, ET.ParseError):
        raise TransportError("接口未返回完整 UTF-8 SOAP XML，请检查服务地址和规则部署；未保存文件。") from None
    if root.tag != "{" + SOAP_NS + "}Envelope":
        raise TransportError("接口未返回 SOAP 1.1 Envelope，请检查 WebService 地址；未保存文件。")
    bodies = root.findall("{" + SOAP_NS + "}Body")
    if len(bodies) != 1 or len(bodies[0]) != 1:
        raise TransportError("SOAP Body 结构无效；未保存文件。")
    operation = bodies[0][0]
    if operation.tag == "{" + SOAP_NS + "}Fault":
        raise TransportError("WebService 返回 SOAP Fault，请检查接口配置、权限和服务端日志；未保存文件。")
    if (operation.tag != "{" + SERVICE_NS + "}runRuleResponse" or len(operation) != 1
            or operation[0].tag not in {"return", "{" + SERVICE_NS + "}return"} or len(operation[0])):
        raise TransportError("SOAP 响应缺少唯一的 runRuleResponse/return 字符串；未保存文件。")
    value = operation[0].text or ""
    if not value.strip():
        raise TransportError("WebService 返回空结果，请更新部署兼容 WebService 的目标规则；未保存文件。")
    if value.strip() == "Error:sysid or syspwd error!":
        raise TransportError("WebService 系统接口账号或密码不正确；未保存文件。")
    if not value.lstrip().startswith("<"):
        if "没有权限运行此规则" in value:
            raise TransportError("WebService 执行用户没有目标规则的运行权限；未保存文件。")
        raise TransportError("WebService 规则执行失败，结果不是 XML，请检查参数、规则部署和服务端日志；未保存文件。")
    # SOAP parsing decodes its string layer once. Preserve the inner XML verbatim; never html.unescape it.
    return value.encode("utf-8")


def build_headers(config, cookie_file=None, config_path=None, *, env_prefix):
    headers = {"Accept": "application/xml", "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}
    for option, default, header in (
        ("cookie_env", f"{env_prefix}_COOKIE", "Cookie"),
        ("authorization_env", f"{env_prefix}_AUTHORIZATION", "Authorization"),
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
            raise TransportError(f"无法读取 Cookie 文件 {path.absolute()}。请填写文件或通过 --cookie-file 指定路径。") from None
        if not headers["Cookie"]:
            raise TransportError("Cookie 文件为空。")
    extra = os.environ.get(config.get("headers_env", f"{env_prefix}_HEADERS"), "")
    if extra:
        try:
            extra = json.loads(extra)
        except ValueError:
            raise TransportError("自定义请求头环境变量必须为 JSON 对象。") from None
        if not isinstance(extra, dict):
            raise TransportError("自定义请求头环境变量必须为 JSON 对象。")
        reserved = {"host", "content-type", "content-length", "accept", "accept-encoding", "connection"}
        for name, value in extra.items():
            if not isinstance(name, str) or name.lower() in reserved:
                raise TransportError("自定义请求头包含保留字段。")
            if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
                raise TransportError("自定义请求头名称无效。")
            # Replace case-insensitively to avoid duplicate authentication headers.
            headers = {key: val for key, val in headers.items() if key.lower() != name.lower()}
            headers[name] = value
    for value in headers.values():
        if not isinstance(value, str) or "\r" in value or "\n" in value:
            raise TransportError("请求头必须为不含换行的字符串。")
        try:
            value.encode("latin-1")
        except UnicodeEncodeError:
            raise TransportError("请求头含未编码的非 Latin-1 字符。") from None
    return headers


def build_tls_context(ca_file=None, config=None, config_path=None, insecure=False, verify_tls=False):
    configured_ca = (config or {}).get("ca_file")
    if insecure and (ca_file or configured_ca):
        raise TransportError("--insecure 不能与 --ca-file 或配置的 ca_file 同时使用，请选择一种证书处理方式。")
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
            raise TransportError("无法加载 CA 证书文件，请检查 ca_file 路径及 PEM 格式；未发送请求。") from None
    return context


def safe_component(value, label):
    if (not value or value in {".", ".."} or len(value) > 240
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', value) or value != value.strip()
            or value.endswith(".")
            or re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", value, re.IGNORECASE)):
        raise TransportError(label + " 缺失或不是合法目录名，未保存文件。")
    return value


def make_opener(tls_context):
    return build_opener(NoRedirect(), HTTPSHandler(context=tls_context))


def post_request(url, body, headers):
    return Request(url, data=body, headers=headers, method="POST")


def read_xml_response(response, max_bytes):
    if response.headers.get_content_type() not in {"application/xml", "text/xml"}:
        raise TransportError("接口未返回 XML，请检查登录状态、地址和规则部署。")
    declared = response.headers.get("Content-Length")
    size = int(declared) if declared and declared.isdigit() else None
    if size is not None and size > max_bytes:
        raise TransportError("响应超过大小限制，可调整 --max-mb。")
    data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise TransportError("响应超过大小限制，可调整 --max-mb。")
    if size is not None and len(data) != size:
        raise TransportError("响应长度不完整。")
    return data


@contextmanager
def staged_file(data, target, *, prefix):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=prefix, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        yield temporary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def publish_new_file(temporary, target):
    # Fail if the destination appeared after staging.
    if os.name == "nt":
        temporary.rename(target)
    else:
        os.link(temporary, target)


def save_file(data, target, overwrite=False):
    if overwrite:
        with staged_file(data, target, prefix=".bpm-import-") as temporary:
            os.replace(temporary, target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation protects against a file appearing during the request.
        with target.open("xb") as stream:
            try:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                target.unlink()
                raise
