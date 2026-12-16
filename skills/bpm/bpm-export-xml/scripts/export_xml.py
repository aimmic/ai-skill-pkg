#!/usr/bin/env python3
"""Fetch standard BPM XML and save it locally; Python 3.9+, standard library only."""

import argparse
from contextlib import contextmanager
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import queue
import re
import ssl
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET


SKILL_DIR = Path(__file__).resolve().parents[1]
# Source checkouts use the canonical module. Installations bundle it next to this script.
if not (SKILL_DIR / "scripts" / "bpm_transport.py").is_file():
    sys.path.insert(0, str(SKILL_DIR.parent / "shared"))

from bpm_transport import (
    BODY_FIELDS, TARGETS, TransportError as ExportError, build_headers, build_tls_context,
    build_url, default_config, find_project_root, load_config, load_credentials, make_opener,
    positive_number, post_request, publish_new_file, read_xml_response, safe_component,
    soap_request, soap_result, staged_file, webservice_url,
)


DEFAULT_RULE = "R_S001_BExportXml"
BACKUP_DIR_NAME = ".bpm-export"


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


def log_timing(phase, status, elapsed=None):
    event = {"event": "timing", "phase": phase, "status": status}
    if elapsed is not None:
        event["seconds"] = round(elapsed, 3)
    print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)


@contextmanager
def timed(phase, report=log_timing):
    started = time.perf_counter()
    report(phase, "start")
    try:
        yield
    finally:
        report(phase, "end", time.perf_counter() - started)


def run_with_deadline(callback, timeout):
    events = queue.Queue()
    started = time.perf_counter()
    deadline = started + timeout
    phase = "network_request"

    def report(*event):
        events.put(("timing", event))

    def run():
        try:
            result = callback(report, deadline)
        except BaseException as error:
            events.put(("error", error))
        else:
            events.put(("result", result))

    # Only the main thread logs and saves files. The CLI can exit even if DNS is stuck.
    log_timing("network_request", "start")
    worker = threading.Thread(target=run, name="bpm-export-request", daemon=True)
    worker.start()
    status = "end"
    try:
        while True:
            remaining = deadline - time.perf_counter()
            try:
                if remaining <= 0:
                    raise queue.Empty
                kind, value = events.get(timeout=min(remaining, threading.TIMEOUT_MAX))
            except queue.Empty:
                if time.perf_counter() < deadline:
                    continue
                status = "timeout"
                raise ExportError(f"请求超过 {timeout:g} 秒总时限（阶段：{phase}）。未保存文件。") from None
            if kind == "result":
                return value
            if kind == "error":
                raise value
            phase = value[0]
            log_timing(*value)
    finally:
        log_timing("network_request", status, time.perf_counter() - started)


def fetch_xml(url, selection, headers, timeout, max_bytes, tls_context=None, soap_payload=None, *,
              report=log_timing):
    # URL wf_num dispatches the exporter; POST target_num identifies the object to export.
    body = soap_payload if soap_payload is not None else urlencode(selection).encode("utf-8")
    request = post_request(url, body, headers)
    try:
        with timed("response_headers", report):
            response = make_opener(tls_context).open(request, timeout=timeout)
        with response:
            if response.status != 200:
                raise ExportError("接口未返回 HTTP 200；未保存文件。")
            with timed("response_read", report):
                data = read_xml_response(response, max_bytes)
            return data, response.headers.get("X-BPM-Record-Count")
    except HTTPError as error:
        status = error.code
        if soap_payload is not None and status == 500:
            try:
                with timed("response_read", report):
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


def fetch_http_export(url, selection, headers, deadline, max_bytes, tls_context, warnings, report):
    parts = urlsplit(url)
    urls = [url]
    if parts.scheme in {"http", "https"}:
        # Only switch the scheme on this same endpoint; never follow a server-supplied redirect.
        alternate = "http" if parts.scheme == "https" else "https"
        urls.append(urlunsplit((alternate, parts.netloc, parts.path, parts.query, parts.fragment)))
    failures = []
    for candidate in urls:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            break
        scheme = urlsplit(candidate).scheme
        if scheme == "https" and tls_context is not None and tls_context.verify_mode == ssl.CERT_NONE:
            warnings.append("本次已跳过 HTTPS 证书和域名校验。")
        try:
            data, count = fetch_xml(candidate, selection, headers, remaining, max_bytes, tls_context,
                                    report=report)
            with timed("validate_response", report):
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
    with staged_file(data, target, prefix=".bpm-export-") as temporary:
        check_target(target, suffix=target.suffix.lower())
        backup = backup_target(target)
        if backup is not None:
            backup.parent.mkdir(exist_ok=True)
            os.replace(target, backup)
        publish_new_file(temporary, target)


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
    result.add_argument("--timeout", type=float, help="网络请求总时限（秒），默认 60；HTTP 协议切换共用时限")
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
    total_started = time.perf_counter()
    try:
        with timed("load_config"):
            config, config_path = load_config(
                args.config or default_config(SKILL_DIR, args.project_root), explicit=bool(args.config))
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
        with timed("prepare_request"):
            payload = None
            if transport == "webservice":
                credentials = load_credentials(
                    args.credentials_file, config, config_path, args.project_root, skill_dir=SKILL_DIR)
                payload = soap_request(rule, selection, credentials)
                headers = {"Accept": "text/xml", "Content-Type": "text/xml; charset=UTF-8", "SOAPAction": '""'}
            else:
                headers = build_headers(config, args.cookie_file, config_path, env_prefix="BPM_EXPORT")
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
            data, expected_count = run_with_deadline(
                lambda report, deadline: fetch_xml(url, selection, headers, timeout, max_bytes,
                                                   tls_context, payload, report=report),
                timeout,
            )
            with timed("validate_response"):
                data = soap_result(data)
                if len(data) > max_bytes:
                    raise ExportError("导出 XML 超过大小限制；未保存文件。")
                records = validate_xml(data, selection, expected_count, require_count_header=False)
        else:
            data, records = run_with_deadline(
                lambda report, deadline: fetch_http_export(
                    url, selection, headers, deadline, max_bytes, tls_context, warnings, report),
                timeout,
            )
        with timed("build_output_plan"):
            plan = build_output_plan(data, records, args, config, config_path)
        with timed("save_files"):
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
    finally:
        log_timing("total", "end", time.perf_counter() - total_started)


if __name__ == "__main__":
    sys.exit(main())
