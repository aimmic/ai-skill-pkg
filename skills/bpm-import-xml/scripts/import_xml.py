#!/usr/bin/env python3
"""Sync exported BPM page/form content with exact identity and optimistic locking."""

import argparse
import base64
from datetime import datetime, timezone
import difflib
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import re
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, Request, build_opener
import uuid
import xml.etree.ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape

import bpm_transport as protocol


class SyncError(Exception):
    pass


class RuleError(SyncError):
    MESSAGES = {
        'VERSION_CONFLICT': '服务器内容已变化，停止同步；请比较新版本。',
        'FORBIDDEN': '执行用户没有设计同步权限，请配置规则 Roles。',
        'POST_REQUIRED': '导入规则要求使用 POST。',
        'RECORD_NOT_FOUND': '服务器上不存在对应记录。',
        'IDENTITY_MISMATCH': '目标记录的编号、类型或应用不匹配。',
        'INVALID_PARAMETERS': '服务端拒绝同步参数。',
        'SAVE_FAILED': '服务端保存失败，请先只读核对服务器状态。',
        'POST_COMMIT_FAILED': '数据库事务已提交，但后续处理失败，请先回读核对。',
    }
    REJECTED = {'VERSION_CONFLICT', 'FORBIDDEN', 'POST_REQUIRED', 'RECORD_NOT_FOUND',
                'IDENTITY_MISMATCH', 'INVALID_PARAMETERS'}

    def __init__(self, code):
        self.code = code if code in self.MESSAGES else 'RULE_ERROR'
        super().__init__(self.MESSAGES.get(self.code, '服务端拒绝请求，请检查规则部署和服务端日志。'))


def digest(value):
    return hashlib.sha256(value.encode('utf-8') if isinstance(value, str) else value).hexdigest()


def parse_xml(data):
    try:
        text = data.decode('utf-8-sig')
        if re.search(r'<!\s*(DOCTYPE|ENTITY)\b', text, re.I):
            raise SyncError('XML 不允许 DTD 或实体声明。')
        declaration = re.match(r'\s*<\?xml\b[^?]*\?>', text)
        if declaration:
            encoding = re.search(r'encoding\s*=\s*[\'"]([^\'"]+)', declaration.group(), re.I)
            if encoding and encoding.group(1).lower().replace('-', '') != 'utf8':
                raise SyncError('XML 声明必须使用 UTF-8。')
        return ET.fromstring(text)
    except (UnicodeError, ET.ParseError):
        raise SyncError('文件或响应不是完整 UTF-8 BPM XML。') from None


def record_from_root(root):
    if root.tag != 'documents' or len(root) != 1 or root[0].tag != 'Items':
        raise SyncError('XML 必须恰好包含一条 documents/Items 记录。')
    fields = {}
    for item in root[0]:
        name = item.get('name', '').lower()
        if item.tag != 'WFItem' or not name or name in fields or len(item):
            raise SyncError('XML 字段重复或结构无效。')
        fields[name] = item.text or ''
    table = fields.get('wf_ortablename', '').upper()
    kind = {'BPM_PAGELIST': 'page', 'BPM_FORMLIST': 'form'}.get(table)
    if not kind:
        raise SyncError('第一版仅同步页面和表单内容，不导入规则、新对象或整条对象配置。')
    number_field = protocol.TARGETS[kind][1]
    number = fields.get(number_field, '')
    for key, value in [('WF_ORUNID', fields.get('wf_orunid', '')),
                       ('WF_APPID', fields.get('wf_appid', '')), (number_field, number)]:
        if not value or len(value) > 200 or re.search(r"[^A-Za-z0-9_.-]", value):
            raise SyncError('对象身份字段 ' + key + ' 缺失或非法。')
    if not number.startswith(protocol.TARGETS[kind][2]):
        raise SyncError('编号与对象类型不匹配。')
    names = (protocol.BODY_FIELDS[kind], 'jsheader')
    if any(name not in fields for name in names):
        raise SyncError('XML 缺少正文或 JSHEADER 字段。')
    return fields, kind, number, names


def parse_record(data):
    return record_from_root(parse_xml(data))


def valid_text(value):
    if any((ord(c) < 32 and c not in '\t\n\r') or 0xD800 <= ord(c) <= 0xDFFF
           or ord(c) in (0xFFFE, 0xFFFF) for c in value):
        raise SyncError('内容含 XML 1.0 不支持的字符。')
    return value


def uniform_newline(value):
    lf_count = value.count('\n')
    cr_count = value.count('\r')
    if lf_count and not cr_count:
        return '\n'
    if lf_count and lf_count == cr_count == value.count('\r\n'):
        return '\r\n'
    return None


def match_server_newlines(value, server_newline):
    newline = uniform_newline(value)
    if newline and server_newline and newline != server_newline:
        return value.replace(newline, server_newline)
    return value


def check_field_sizes(fields):
    if any(len(value.encode('utf-8')) > 16 * 1024 * 1024 for value in fields.values()):
        raise SyncError('每个正文或脚本字段不得超过 16 MiB。')


def extract_html(data, body_name):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeError:
        raise SyncError('HTML 必须为 UTF-8。') from None
    blocks = {}
    positions = []
    for field in (body_name, 'jsheader'):
        prefix = '<!-- BPM-EXPORT:' + field.upper() + ':'
        begin, end = prefix + 'BEGIN -->', prefix + 'END -->'
        if text.count(begin) != 1 or text.count(end) != 1:
            raise SyncError(field.upper() + ' 边界标记缺失或重复。')
        start, stop = text.index(begin) + len(begin), text.index(end)
        if stop < start:
            raise SyncError('HTML 区块标记顺序错误。')
        positions.append((start - len(begin), stop + len(end)))
        chunk = text[start:stop]
        # Remove exactly the exporter-added line boundary, never strip source whitespace.
        value = unwrap_lines(chunk)
        if field == 'jsheader':
            wrapper = re.fullmatch(r'<script\s+type=[\'"]text/javascript[\'"]>([\s\S]*)</script>', value)
            if not wrapper or re.search(r'</script\s*>', wrapper.group(1), re.I):
                raise SyncError('JSHEADER 必须保留唯一的导出 script 外壳；字段中不允许额外的 script 结束标签。')
            value = unwrap_lines(wrapper.group(1))
        blocks[field] = valid_text(value)
    if not (positions[0][1] <= positions[1][0] or positions[1][1] <= positions[0][0]):
        raise SyncError('HTML 区块不能重叠。')
    return blocks


def unwrap_lines(chunk):
    start = 2 if chunk.startswith('\r\n') else 1 if chunk.startswith('\n') else 0
    end = 2 if chunk.endswith('\r\n') else 1 if chunk.endswith('\n') else 0
    if not start or not end or len(chunk) < start + end:
        raise SyncError('标记与内容之间必须保留导出文件中的换行。')
    return chunk[start:-end]


def patch_record(data, changes, *, validated=False):
    if not validated:
        parse_record(data)
    parser = expat.ParserCreate('UTF-8')
    spans, active, depth = [], [], [0]
    def start_element(tag, attrs):
        depth[0] += 1
        if depth[0] != 3 or tag != 'WFItem':
            return
        start = parser.CurrentByteIndex
        offset, quote = start, None
        while offset < len(data):
            char = data[offset]
            if quote is not None:
                if char == quote:
                    quote = None
            elif char in (34, 39):
                quote = char
            elif char == 62:
                break
            offset += 1
        active.append((attrs['name'], start, offset + 1,
                       data[start:offset].rstrip().endswith(b'/')))
    def end_element(tag):
        if depth[0] == 3 and tag == 'WFItem':
            name, start, opening_end, empty = active.pop()
            end = opening_end if empty else data.index(b'>', parser.CurrentByteIndex) + 1
            if name.lower() in changes:
                spans.append((start, end, name))
        depth[0] -= 1
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.Parse(data, True)
    if {name.lower() for _, _, name in spans} != set(changes):
        raise SyncError('无法定位 XML 内容字段。')
    result = data
    for start, end, name in reversed(spans):
        # Escaping CR explicitly avoids XML newline normalization on readback.
        content = escape(valid_text(changes[name.lower()])).replace('\r', '&#13;')
        item = ('<WFItem name="' + name + '">' + content + '</WFItem>').encode('utf-8')
        result = result[:start] + item + result[end:]
    parse_record(result)
    return result


def identity(fields, kind, number):
    return {'target_type': kind, 'target_num': number, 'record_id': fields['wf_orunid'],
            'appid': fields['wf_appid']}


class Client:
    def __init__(self, args, config, config_path):
        self.transport = args.transport or config.get('transport', 'webservice')
        if self.transport not in ('webservice', 'http'):
            raise SyncError('transport 仅支持 webservice 或 http。')
        self.rule = args.rule or config.get('rule', 'R_S001_BImportXml')
        base = args.base_url or config.get('base_url')
        self.url = (protocol.webservice_url(base, args.webservice_url or config.get('webservice_url'))
                    if self.transport == 'webservice' else protocol.build_url(base, self.rule))
        self.timeout = protocol.positive_number(args.timeout if args.timeout is not None else config.get('timeout', 60), 'timeout')
        limit = protocol.positive_number(args.max_mb if args.max_mb is not None else config.get('max_mb', 64), 'max_mb')
        if limit > 1024:
            raise SyncError('max_mb 不能超过 1024。')
        self.limit = int(limit * 1024 * 1024)
        self.tls = protocol.build_tls_context(args.ca_file, config, config_path, args.insecure, args.verify_tls)
        self.credentials = None
        if self.transport == 'webservice':
            self.credentials = protocol.load_credentials(args.credentials_file, config, config_path, args.project_root)
            self.headers = {'Content-Type': 'text/xml; charset=utf-8', 'Accept': 'text/xml', 'SOAPAction': '""'}
        else:
            self.headers = protocol.build_headers(config, args.cookie_file, config_path)
        self.warnings = []

    def request(self, params):
        if urlsplit(self.url).scheme == 'https' and self.tls.verify_mode == ssl.CERT_NONE:
            warning = '本次已跳过 HTTPS 证书和域名校验。'
            if warning not in self.warnings:
                self.warnings.append(warning)
        body = (protocol.soap_request(self.rule, params, self.credentials) if self.credentials is not None
                else urlencode(params).encode('utf-8'))
        if len(body) > self.limit:
            raise SyncError('请求超过 max_mb 大小限制。')
        request = Request(self.url, data=body, headers=self.headers, method='POST')
        try:
            try:
                response = build_opener(protocol.NoRedirect(), HTTPSHandler(context=self.tls)).open(request, timeout=self.timeout)
            except HTTPError as error:
                if error.code not in (400, 401, 403, 404, 405, 409, 500):
                    error.close()
                    raise SyncError('接口返回 HTTP ' + str(error.code) + '；不跟随跳转。') from None
                response = error
            with response:
                status = response.code
                if response.headers.get_content_type() not in ('text/xml', 'application/xml'):
                    raise SyncError('接口未返回 XML，请检查登录状态、地址和规则部署。')
                data = response.read(self.limit + 1)
                declared = response.headers.get('Content-Length')
                if len(data) > self.limit or (declared and declared.isdigit() and len(data) != int(declared)):
                    raise SyncError('响应超限或长度不完整。')
            if self.credentials is not None:
                data = protocol.soap_result(data)
            if len(data) > self.limit:
                raise SyncError('响应超限。')
            root = parse_xml(data)
            if root.tag == 'error':
                raise RuleError(root.get('code'))
            if status != 200:
                raise SyncError('接口返回 HTTP ' + str(status) + '。')
            record = record_from_root(root)
            response_status = root.get('status')
            if params['action'] == 'apply' and (
                    response_status not in ('applied', 'unchanged') or
                    root.get('request_id') != params['request_id']):
                raise SyncError('无法确认提交响应的状态或请求 ID，请先预览核对。')
            return data, record, response_status
        except (URLError, OSError, HTTPException):
            raise SyncError('网络或 TLS 请求失败；写入请求不会自动重试。') from None


def resolve_input(args, config, config_path):
    supplied = args.input or args.source
    if supplied:
        source = Path(supplied).expanduser().resolve()
        baseline = Path(args.baseline).expanduser().resolve() if args.baseline else source.with_suffix('.xml')
    else:
        if not args.target_num or not args.target_num.startswith(('P_', 'F_')):
            raise SyncError('提供 HTML/XML 路径或 --target-num P_ / F_ 对象编号。')
        protocol.safe_component(args.target_num, 'target_num')
        project = Path(args.project_root or config.get('project_root') or protocol.find_project_root()).expanduser()
        if not args.project_root and not project.is_absolute():
            project = config_path.parent / project
        root = Path(config.get('input_base_dir') or config.get('output_base_dir') or str(project / 'aicoding')).expanduser()
        if not root.is_absolute():
            root = config_path.parent / root
        kind = 'page' if args.target_num.startswith('P_') else 'form'
        matches = list(root.glob('*/' + kind + '/' + args.target_num + '/' + args.target_num + '.xml'))
        if len(matches) != 1:
            raise SyncError('按编号未找到唯一的本地 XML；请明确提供文件路径。')
        baseline = matches[0].resolve()
        source = baseline.with_suffix('.html')
        if not source.is_file():
            source = baseline
    if source.suffix.lower() not in ('.html', '.xml'):
        raise SyncError('输入仅支持 .html 或 .xml。')
    if baseline.suffix.lower() != '.xml':
        raise SyncError('基线文件必须为 XML。')
    if source.suffix.lower() == '.xml' and (not args.baseline or baseline == source):
        raise SyncError('XML 输入必须通过 --baseline 指定独立的原始导出 XML。')
    return source, baseline


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='将 HTML 标记区块或 XML 内容字段同步到已有 BPM 页面/表单。默认只预览。')
    parser.add_argument('source', nargs='?', help='HTML 开发文件或修改后的 XML')
    for name in ('input', 'baseline', 'target-num', 'config', 'project-root', 'base-url', 'rule',
                 'webservice-url', 'credentials-file', 'cookie-file', 'backup-dir'):
        parser.add_argument('--' + name)
    parser.add_argument('--transport', choices=('webservice', 'http'))
    parser.add_argument('--timeout', type=float)
    parser.add_argument('--max-mb', type=float)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--readback', action='store_true', help='有写入时提交后再独立读取核对，需配合 --apply')
    parser.add_argument('--candidate', action='store_true', help='预览时额外保存完整候选 XML')
    tls = parser.add_mutually_exclusive_group()
    tls.add_argument('--ca-file')
    tls.add_argument('--insecure', action='store_true')
    tls.add_argument('--verify-tls', action='store_true')
    args = parser.parse_args(argv)
    if args.readback and not args.apply:
        parser.error('--readback 需要配合 --apply。')
    if args.candidate and args.apply:
        parser.error('--candidate 仅用于预览。')
    saved = []
    remote_status = 'not_attempted'
    request_id = None
    client = None
    try:
        if args.input and args.source:
            raise SyncError('文件路径只能提供一次。')
        config, config_path = protocol.load_config(args.config or protocol.default_config(args.project_root), bool(args.config))
        source, baseline = resolve_input(args, config, config_path)
        original = baseline.read_bytes()
        fields, kind, number, names = parse_record(original)
        if args.target_num and args.target_num != number:
            raise SyncError('指定编号与本地 XML 不一致。')
        source_bytes = source.read_bytes()
        if source.suffix.lower() == '.html':
            desired = extract_html(source_bytes, names[0])
        else:
            proposed, proposed_kind, proposed_number, _ = parse_record(source_bytes)
            if identity(proposed, proposed_kind, proposed_number) != identity(fields, kind, number):
                raise SyncError('输入 XML 与基线身份不一致。')
            desired = {name: valid_text(proposed[name]) for name in names}
        check_field_sizes(desired)
        target = identity(fields, kind, number)
        client = Client(args, config, config_path)
        current_data, current_record, _ = client.request(dict(target, action='read'))
        current, current_kind, current_number, _ = current_record
        if identity(current, current_kind, current_number) != target:
            raise SyncError('服务器返回的对象身份与本地基线不一致。')
        # Older exports may have normalized CRLF to LF when serializing XML.
        # Reconcile uniform line endings for comparison and keep the server's line ending style on writes.
        server_newlines = {name: uniform_newline(current[name]) for name in names}
        desired = {name: match_server_newlines(desired[name], server_newlines[name]) for name in names}
        check_field_sizes(desired)
        changes = [name for name in names if current[name] != desired[name]]
        conflicts = [name for name in changes
                     if match_server_newlines(fields[name], server_newlines[name]) != current[name]]
        save_backups = bool(changes) or current != fields
        report_dir = None
        saved_xml = {}
        def write(name, data):
            nonlocal report_dir
            is_xml = name.endswith('.xml')
            if is_xml and data in saved_xml:
                saved_xml[data]['roles'].append(name)
                return
            if report_dir is None:
                stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:10]
                root = Path(args.backup_dir).expanduser().resolve() if args.backup_dir else baseline.parent / '.bpm-import'
                report_dir = root / stamp
            destination = report_dir / name
            protocol.save_file(data, destination)
            entry = {'path': str(destination), 'bytes': len(data), 'sha256': digest(data), 'roles': [name]}
            saved.append(entry)
            if is_xml:
                saved_xml[data] = entry
        if save_backups:
            write('server-before.xml', current_data)
            write('baseline-before.xml', original)
        if args.candidate:
            candidate = current_data
            if changes:
                candidate_fields = {name: desired[name] for name in changes}
                candidate = patch_record(current_data, candidate_fields, validated=True)
            write('candidate.xml', candidate)
        if changes and (not args.apply or conflicts):
            diff = ''.join(''.join(difflib.unified_diff(current[name].splitlines(keepends=True),
                        desired[name].splitlines(keepends=True), fromfile='server/' + name.upper(),
                        tofile='local/' + name.upper())) for name in changes)
            write('changes.diff', diff.encode('utf-8'))
        report = {'status': 'conflict' if conflicts else 'preview', 'transport': client.transport,
                  'endpoint': client.url, 'target': target, 'source': str(source), 'baseline': str(baseline),
                  'changed_fields': [n.upper() for n in changes], 'conflicts': [n.upper() for n in conflicts],
                  'records': 1, 'files': saved, 'remote_status': remote_status, 'warnings': client.warnings}
        if args.apply and conflicts:
            raise SyncError('服务器内容与原始基线有冲突，详见 server-before.xml 与 changes.diff；未写入。')
        if args.apply:
            if source.read_bytes() != source_bytes or baseline.read_bytes() != original:
                raise SyncError('本地文件在预览期间发生变化，停止同步。')
            if changes:
                request_id = uuid.uuid4().hex
                payload = dict(target, action='apply', request_id=request_id)
                for name in names:
                    payload[name + '_b64'] = base64.b64encode(desired[name].encode('utf-8')).decode('ascii')
                    payload['expected_' + name + '_sha256'] = digest(current[name])
                remote_status = 'unknown'
                try:
                    verified_data, verified_record, apply_status = client.request(payload)
                except RuleError as error:
                    if error.code in RuleError.REJECTED:
                        remote_status = 'rejected'
                    elif error.code == 'POST_COMMIT_FAILED':
                        remote_status = 'committed'
                    raise
                remote_status = 'committed' if apply_status == 'applied' else 'unchanged'
                verification_source = 'apply_response'
                if args.readback:
                    verified_data, verified_record, _ = client.request(dict(target, action='read'))
                    verification_source = 'post_commit_read'
            else:
                remote_status = 'unchanged'
                verified_data = current_data
                verified_record = current_record
                verification_source = 'preflight_read'
            verified, verified_kind, verified_number, _ = verified_record
            if (identity(verified, verified_kind, verified_number) != target or
                    any(verified[name] != desired[name] for name in names)):
                raise SyncError('服务器快照与目标对象或提交内容不一致，请先核对备份和服务器。')
            if save_backups:
                write('server-after.xml', verified_data)
            if baseline.read_bytes() != original or source.read_bytes() != source_bytes:
                raise SyncError('本地文件在核验期间又有修改，请重新核对稿件和基线。')
            # Compare all record fields, ignoring response-only XML attributes such as status and request_id.
            baseline_updated = verified != fields
            if baseline_updated:
                protocol.save_file(verified_data, baseline, overwrite=True)
            report.update(status='ok', verified=True, verification_source=verification_source,
                          remote_status=remote_status, baseline_updated=baseline_updated)
            if request_id:
                report['request_id'] = request_id
        print(json.dumps(report, ensure_ascii=False))
        return 1 if conflicts else 0
    except (SyncError, protocol.ExportError, OSError, ValueError) as error:
        message = ('本地文件读取或保存失败。' if isinstance(error, OSError) else str(error))
        failure = {'status': 'error', 'message': message, 'remote_status': remote_status,
                   'saved_files': saved, 'warnings': client.warnings if client else []}
        if isinstance(error, RuleError):
            failure['error_code'] = error.code
        if request_id:
            failure['request_id'] = request_id
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
