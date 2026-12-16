#!/usr/bin/env python3
"""Sync exported BPM page, form, or Java rule content with exact identity and optimistic locking."""

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import difflib
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import queue
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
import uuid
import xml.etree.ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape

SKILL_DIR = Path(__file__).resolve().parents[1]
# Source checkouts use the canonical module. Installations bundle it next to this script.
if not (SKILL_DIR / "scripts" / "bpm_transport.py").is_file():
    sys.path.insert(0, str(SKILL_DIR.parent / "shared"))

import bpm_transport as protocol


PLAN_VERSION = 1
REQUEST_WORKER = '--internal-request-worker'


class SyncError(Exception):
    pass


class RequestNotSent(SyncError):
    pass


class RuleError(SyncError):
    MESSAGES = {
        'VERSION_CONFLICT': '服务器内容已变化，停止同步；请比较新版本。',
        'FORBIDDEN': '导入规则拒绝请求，请检查执行身份及平台权限配置。',
        'POST_REQUIRED': '导入规则要求使用 POST。',
        'RECORD_NOT_FOUND': '服务器上不存在对应记录。',
        'AMBIGUOUS_TARGET': '服务器上有多个同编号对象，请用 --appid 指定应用。',
        'IDENTITY_MISMATCH': '目标记录的编号、类型或应用不匹配。',
        'INVALID_PARAMETERS': '服务端拒绝同步参数。',
        'RULE_UNSUPPORTED': '目标规则缺少有效的类路径，请在 BPM 设计器中检查 ClassPath。',
        'RULE_COMPILE_FAILED': '规则源码编译失败或未声明与目标匹配的 Java 类，请检查编译错误。',
        'COMPILER_UNAVAILABLE': '服务器缺少 Java 编译器，请使用配备 JDK 的 BPM 环境。',
        'SAVE_FAILED': '服务端保存失败，请先只读核对服务器状态。',
        'POST_COMMIT_FAILED': '数据库事务已提交，但后续处理失败，请先回读核对。',
    }
    REJECTED = {'VERSION_CONFLICT', 'FORBIDDEN', 'POST_REQUIRED', 'RECORD_NOT_FOUND',
                'IDENTITY_MISMATCH', 'INVALID_PARAMETERS', 'RULE_UNSUPPORTED',
                'RULE_COMPILE_FAILED', 'COMPILER_UNAVAILABLE'}

    def __init__(self, code):
        self.code = code if code in self.MESSAGES else 'RULE_ERROR'
        super().__init__(self.MESSAGES.get(self.code, '服务端拒绝请求，请检查规则部署和服务端日志。'))


def failure_report(error, client=None, saved=(), remote_status='not_attempted', request_id=None):
    message = '本地文件读取或保存失败。' if isinstance(error, OSError) else str(error)
    failure = {'status': 'error', 'message': message, 'remote_status': remote_status,
               'saved_files': list(saved), 'warnings': client.warnings if client else []}
    if isinstance(error, RuleError):
        failure['error_code'] = error.code
    if request_id:
        failure['request_id'] = request_id
    return failure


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
    table = fields.get('wf_ortablename', '').rsplit('.', 1)[-1].upper()
    kind = next((key for key, (name, _, _) in protocol.TARGETS.items() if name == table), None)
    if not kind:
        raise SyncError('仅同步已有页面、表单或规则的内容字段。')
    number_field = protocol.TARGETS[kind][1]
    number = fields.get(number_field, '')
    for key, value in [('WF_ORUNID', fields.get('wf_orunid', '')),
                       ('WF_APPID', fields.get('wf_appid', '')), (number_field, number)]:
        if not value or len(value) > 200 or re.search(r"[^A-Za-z0-9_.-]", value):
            raise SyncError('对象身份字段 ' + key + ' 缺失或非法。')
    if not number.startswith(protocol.TARGETS[kind][2]):
        raise SyncError('编号与对象类型不匹配。')
    names = ('rulecode',) if kind == 'rule' else (protocol.BODY_FIELDS[kind], 'jsheader')
    if any(name not in fields for name in names):
        raise SyncError('XML 缺少内容字段：' + '、'.join(name.upper() for name in names if name not in fields))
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


def extract_html(data, names):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeError:
        raise SyncError('HTML 必须为 UTF-8。') from None
    blocks = {}
    positions = []
    for field in names:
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
    if len(positions) == 2 and not (positions[0][1] <= positions[1][0] or positions[1][1] <= positions[0][0]):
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


def load_plan(path):
    with path.open('rb') as stream:
        data = stream.read(64 * 1024 + 1)
    if len(data) > 64 * 1024:
        raise SyncError('预览计划超出大小限制。')
    try:
        plan = json.loads(data.decode('utf-8'))
    except (UnicodeError, ValueError):
        raise SyncError('预览计划不是有效的 UTF-8 JSON。') from None
    if (not isinstance(plan, dict) or plan.get('version') != PLAN_VERSION
            or any(not isinstance(plan.get(key), str) or not Path(plan[key]).is_absolute()
                   for key in ('source', 'baseline'))):
        raise SyncError('预览计划格式或版本不受支持，请重新预览。')
    return plan


def plan_context(client):
    return {'transport': client.transport, 'endpoint': client.url, 'rule': client.rule}


@contextmanager
def timed(action, phase):
    started = time.perf_counter()

    def report(status, **details):
        event = dict(event='timing', action=action, phase=phase, status=status, **details)
        print(json.dumps(event, ensure_ascii=True), file=sys.stderr, flush=True)

    report('start')
    try:
        yield
    finally:
        report('end', seconds=round(time.perf_counter() - started, 3))


def fetch_response(opener, request, timeout, limit, action):
    with timed(action, 'response_headers'):
        try:
            response = opener.open(request, timeout=timeout)
        except HTTPError as error:
            if error.code not in (400, 401, 403, 404, 405, 409, 422, 500, 503):
                error.close()
                raise SyncError('接口返回 HTTP ' + str(error.code) + '；不跟随跳转。') from None
            response = error
    with response, timed(action, 'response_read'):
        return response.code, protocol.read_xml_response(response, limit)


def request_worker_once(spec, body):
    action = spec['action']
    try:
        tls_options = spec['tls']
        if tls_options['config_path']:
            tls_options['config_path'] = Path(tls_options['config_path'])
        with timed(action, 'prepare_connection'):
            try:
                tls = protocol.build_tls_context(**tls_options)
            except protocol.TransportError as error:
                raise RequestNotSent(str(error)) from None
            opener = protocol.make_opener(tls)
            request = protocol.post_request(spec['url'], body, spec['headers'])
        status, data = fetch_response(opener, request, spec['timeout'], spec['limit'], action)
        return {'http_status': status}, data
    except (SyncError, protocol.TransportError) as error:
        result = {'error': str(error)}
        if isinstance(error, RequestNotSent):
            result['not_sent'] = True
        return result, b''
    except (URLError, OSError, HTTPException) as error:
        reason = error.reason if isinstance(error, URLError) else error
        message = ('连接或读取响应超时。' if isinstance(reason, TimeoutError)
                   else '网络或 TLS 请求失败。')
        return {'error': message}, b''
    except Exception:
        return {'error': '导入网络请求处理失败。'}, b''


def read_exact(stream, size):
    chunks = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError
        chunks.append(chunk)
        remaining -= len(chunk)
    return b''.join(chunks)


def request_worker():
    # Request headers and payload travel through stdin, never through process arguments.
    input_stream = sys.stdin.buffer
    output_stream = sys.stdout.buffer
    while True:
        line = input_stream.readline()
        if not line:
            return
        try:
            spec = json.loads(line)
            if 'body_length' in spec:
                body = read_exact(input_stream, int(spec['body_length']))
            else:
                body = input_stream.read()
            result, data = request_worker_once(spec, body)
            result['data_length'] = len(data)
            output_stream.write(json.dumps(result, ensure_ascii=True).encode('ascii') + b'\n')
            output_stream.write(data)
            output_stream.flush()
        except (EOFError, ValueError, TypeError, KeyError):
            return


class RequestWorker:
    """Keep one isolated network worker for all requests in one import command."""

    def __init__(self):
        try:
            self.process = subprocess.Popen(
                [sys.executable, '-B', str(Path(__file__).resolve()), REQUEST_WORKER],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError:
            raise SyncError('导入网络请求进程无法运行。') from None

    def close(self):
        process = getattr(self, 'process', None)
        if process is None:
            return
        self.process = None
        for stream in (process.stdin, process.stdout):
            if stream:
                stream.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def __del__(self):
        self.close()

    def request(self, spec, body):
        process = self.process
        if process is None or process.poll() is not None:
            raise SyncError('导入网络请求进程异常结束。')
        payload = json.dumps({**spec, 'body_length': len(body)}, ensure_ascii=True).encode('ascii') + b'\n'
        try:
            process.stdin.write(payload + body)
            process.stdin.flush()
        except OSError:
            self.close()
            raise SyncError('导入网络请求进程异常结束。') from None

        result_queue = queue.Queue(maxsize=1)

        def read_result():
            try:
                metadata = process.stdout.readline()
                if not metadata:
                    raise EOFError
                result = json.loads(metadata)
                data = read_exact(process.stdout, int(result.pop('data_length', 0)))
                result_queue.put((result, data))
            except (EOFError, OSError, ValueError, TypeError, KeyError) as error:
                result_queue.put(error)

        reader = threading.Thread(target=read_result, name='bpm-import-worker-reader', daemon=True)
        reader.start()
        try:
            result = result_queue.get(timeout=spec['timeout'])
        except queue.Empty:
            self.close()
            raise SyncError('本对象达到 ' + str(spec.get('timeout_limit', spec['timeout']))
                            + ' 秒网络总时限（' + spec['action'] + '）。'
                            '请查看最后一条子进程阶段日志。') from None
        if isinstance(result, BaseException):
            self.close()
            raise SyncError('导入网络请求进程未返回有效结果。') from None
        return result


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
        tls_config = {key: config[key] for key in ('ca_file', 'verify_ssl') if key in config}
        self.tls_options = dict(ca_file=args.ca_file, config=tls_config,
                                config_path=str(config_path) if config_path else None,
                                insecure=args.insecure, verify_tls=args.verify_tls)
        self.credentials = None
        if self.transport == 'webservice':
            self.credentials = protocol.load_credentials(args.credentials_file, config, config_path,
                                                         args.project_root, skill_dir=SKILL_DIR)
            self.headers = {'Content-Type': 'text/xml; charset=utf-8', 'Accept': 'text/xml', 'SOAPAction': '""'}
        else:
            self.headers = protocol.build_headers(config, args.cookie_file, config_path, env_prefix='BPM_IMPORT')
        self.warnings = []
        self.worker = None
        self.start_object()

    def start_object(self):
        self.remaining = self.timeout

    def close(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def request(self, params):
        action = params['action']
        if self.remaining <= 0:
            raise RequestNotSent(f'本对象已用完 {self.timeout:g} 秒网络总时限，尚未发出本次请求。')
        tls_options = self.tls_options
        tls_config = tls_options['config']
        verify = (tls_options['verify_tls'] or tls_options['ca_file'] or tls_config.get('ca_file')
                  or tls_config.get('verify_ssl'))
        if urlsplit(self.url).scheme == 'https' and (tls_options['insecure'] or not verify):
            warning = '本次已跳过 HTTPS 证书和域名校验。'
            if warning not in self.warnings:
                self.warnings.append(warning)
        body = (protocol.soap_request(self.rule, params, self.credentials) if self.credentials is not None
                else urlencode(params).encode('utf-8'))
        if len(body) > self.limit:
            raise RequestNotSent('请求超过 max_mb 大小限制。')
        spec = dict(action=action, url=self.url, headers=self.headers,
                    timeout=self.remaining, timeout_limit=self.timeout, limit=self.limit, tls=tls_options)
        with timed(action, 'network_request'):
            started = time.perf_counter()
            try:
                if self.worker is None:
                    self.worker = RequestWorker()
                result, data = self.worker.request(spec, body)
            finally:
                self.remaining -= time.perf_counter() - started
        if 'error' in result:
            if result.get('not_sent'):
                raise RequestNotSent(result['error'])
            raise SyncError(result['error'])
        status = result['http_status']
        with timed(action, 'validate_response'):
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
            if action == 'init' and response_status != 'init':
                raise SyncError('服务端未返回初始化快照，请检查导入规则版本。')
            if action == 'apply' and (
                    response_status not in ('applied', 'unchanged') or
                    root.get('request_id') != params['request_id']):
                raise SyncError('无法确认提交响应的状态或请求 ID，请先预览核对。')
            return data, record, response_status


def resolve_project(args, config, config_path):
    project = Path(args.project_root or config.get('project_root') or protocol.find_project_root()).expanduser()
    if not args.project_root and not project.is_absolute():
        project = config_path.parent / project
    return project.resolve()


def input_root(config, config_path, project):
    root = Path(config.get('input_base_dir') or config.get('output_base_dir') or project / 'aicoding').expanduser()
    return (config_path.parent / root).resolve()


def target_kind(number):
    if not re.fullmatch(r'[PFR]_[A-Za-z0-9_.-]{1,198}', number):
        raise SyncError('提供 HTML、Java、XML 路径或 P_、F_、R_ 开头的对象编号。')
    protocol.safe_component(number, 'target_num')
    return next(key for key, (_, _, prefix) in protocol.TARGETS.items() if number.startswith(prefix))


def load_targets(path):
    try:
        items = json.loads(path.read_text(encoding='utf-8-sig'))
    except OSError:
        raise SyncError('无法读取目标清单：' + str(path)) from None
    except (UnicodeError, ValueError, RecursionError):
        raise SyncError('目标清单必须是有效的 UTF-8 JSON。') from None
    if not isinstance(items, list) or not items:
        raise SyncError('目标清单必须是非空 JSON 数组。')

    targets = []
    seen = set()
    for index, item in enumerate(items, 1):
        location = f'目标清单第 {index} 项'
        if (not isinstance(item, dict) or set(item) - {'type', 'target_num'}
                or not isinstance(item.get('target_num'), str)):
            raise SyncError(location + '须包含 target_num，可以另附 type。')
        number = item['target_num']
        try:
            kind = target_kind(number)
        except (SyncError, protocol.TransportError) as error:
            raise SyncError(location + '的对象编号无效：' + str(error)) from None
        if 'type' in item and item['type'] != kind:
            raise SyncError(location + '的 type 与对象编号前缀不一致。')
        if number in seen:
            raise SyncError(location + '包含重复对象编号：' + number)
        seen.add(number)
        targets.append({'target_type': kind, 'target_num': number})
    return targets


def development_html(fields, body_name):
    marker = body_name.upper()
    return ('<!DOCTYPE html>\n<html>\n<head>\n<meta charset="UTF-8">\n</head>\n<body>\n'
            + '<!-- BPM-EXPORT:' + marker + ':BEGIN -->\n' + fields[body_name]
            + '\n<!-- BPM-EXPORT:' + marker + ':END -->\n'
            + '<!-- BPM-EXPORT:JSHEADER:BEGIN -->\n<script type="text/javascript">\n'
            + fields['jsheader'] + '\n</script>\n<!-- BPM-EXPORT:JSHEADER:END -->\n'
            + '</body>\n</html>\n').encode('utf-8')


def initialize(args, config, config_path, project, client):
    number = args.target_num
    kind = target_kind(number)
    params = {'action': 'init', 'target_type': kind, 'target_num': number}
    if args.appid is not None:
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,200}', args.appid):
            raise SyncError('--appid 必须为有效的 BPM 应用 ID。')
        params['appid'] = args.appid
    data, record, _ = client.request(params)
    fields, actual_kind, actual_number, names = record
    target = identity(fields, actual_kind, actual_number)
    if actual_kind != kind or actual_number != number or (args.appid and args.appid != target['appid']):
        raise SyncError('服务器返回的对象与初始化请求不一致。')
    root = input_root(config, config_path, project)
    app = protocol.safe_component(target['appid'], 'WF_APPID')
    directory = root / app / kind / number
    if directory.resolve() != directory:
        raise SyncError('初始化目录不能通过链接定位：' + str(directory))
    if directory.exists():
        raise SyncError('初始化目录已存在，请继续使用现有文件：' + str(directory))
    files = [(number + '.xml', data)]
    if kind != 'rule':
        html = development_html(fields, names[0])
        extract_html(html, names)
        files.append((number + '.html', html))
    directory.parent.mkdir(parents=True, exist_ok=True)
    # Stage the whole object so a failed write leaves no half-initialized object.
    with tempfile.TemporaryDirectory(prefix='.bpm-init-', dir=directory.parent) as staging:
        staged = Path(staging) / number
        for filename, content in files:
            protocol.save_file(content, staged / filename)
        if directory.exists() or directory.is_symlink():
            raise SyncError('初始化目录已存在，请继续使用现有文件：' + str(directory))
        staged.rename(directory)
    return {'status': 'initialized', 'target': target, 'baseline': str(directory / (number + '.xml')),
            'transport': client.transport, 'endpoint': client.url, 'records': 1,
            'files': [{'path': str(directory / filename), 'bytes': len(content), 'sha256': digest(content)}
                      for filename, content in files], 'remote_status': 'not_attempted', 'warnings': client.warnings}


def resolve_input(args, config, config_path, project):
    supplied = args.input or args.source
    source = Path(supplied).expanduser().resolve() if supplied else None
    suffix = source.suffix.lower() if source else None
    if source and suffix not in ('.html', '.java', '.xml'):
        raise SyncError('输入仅支持 .html、.java 或 .xml。')
    number = args.target_num or (source.stem if suffix == '.java' else '')
    if args.baseline:
        baseline = Path(args.baseline).expanduser().resolve()
    elif suffix in ('.html', '.xml'):
        baseline = source if suffix == '.xml' else source.with_suffix('.xml')
    else:
        kind = target_kind(number)
        root = input_root(config, config_path, project)
        matches = list(root.glob('*/' + kind + '/' + number + '/' + number + '.xml'))
        if len(matches) != 1:
            raise SyncError('按编号未找到唯一的本地 XML，请通过 --baseline 指定原始导出 XML。')
        baseline = matches[0].resolve()
    if baseline.suffix.lower() != '.xml':
        raise SyncError('基线文件必须为 XML。')
    return source, baseline


def locate_java_source(project, config, number, supplied=None):
    root = (project / Path(config.get('java_source_root') or 'src/twbpm/src').expanduser()).resolve()
    if not root.is_dir():
        raise SyncError('java_source_root 配置的源码根目录不存在：' + str(root))
    if supplied is not None:
        source = supplied.resolve()
    else:
        filename = number + '.java'
        matches = sorted(path for path in root.rglob(filename) if path.name == filename and path.is_file())
        if not matches:
            raise SyncError('在源码根目录中找不到 ' + filename + '：' + str(root))
        if len(matches) > 1:
            raise SyncError('在源码根目录中找到多个 ' + filename + '：' + '、'.join(map(str, matches)))
        source = matches[0].resolve()
    if not source.is_relative_to(root):
        raise SyncError('Java 源码解析后的路径位于 java_source_root 之外。')
    if not source.is_file():
        raise SyncError('Java 源码文件不存在：' + str(source))
    return source


def sync_batch(args, config, config_path, project):
    targets = load_targets(Path(args.targets_file).expanduser().resolve())
    client = Client(args, config, config_path)
    results = []
    for target in targets:
        client.start_object()
        item_args = argparse.Namespace(**dict(vars(args), target_num=target['target_num']))
        report = sync_one(item_args, config, config_path, project, client=client)
        results.append(dict(target, **report))
    succeeded = sum(report['status'] in ('ok', 'preview') for report in results)
    failed = len(results) - succeeded
    status = 'ok'
    if failed:
        status = 'partial' if succeeded else 'error'
    return {'status': status, 'mode': 'apply' if args.apply else 'preview',
            'transport': client.transport, 'endpoint': client.url, 'total': len(results),
            'succeeded': succeeded, 'failed': failed, 'results': results, 'warnings': client.warnings}


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='将 HTML、Java 或 XML 中的内容同步到已有 BPM 页面、表单或规则。默认只预览。')
    parser.add_argument('source', nargs='?', help='HTML、项目中的 Java 源码、修改后的表单/页面 XML 或原始规则 XML')
    for name in ('input', 'baseline', 'target-num', 'config', 'project-root', 'base-url', 'rule',
                 'webservice-url', 'credentials-file', 'cookie-file', 'backup-dir'):
        parser.add_argument('--' + name)
    parser.add_argument('--transport', choices=('webservice', 'http'))
    parser.add_argument('--timeout', type=float, help='每个对象的网络总时限（秒），默认 60')
    parser.add_argument('--max-mb', type=float)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--init', action='store_true', help='按对象编号从 BPM 初始化 XML 基线和开发文件')
    parser.add_argument('--appid', help='初始化时按应用限定目标，用于消除同编号歧义')
    parser.add_argument('--only', choices=('body', 'jsheader'), help='只同步表单或页面的正文或 JSHEADER')
    parser.add_argument('--readback', action='store_true', help='有写入时提交后再独立读取核对，需配合 --apply')
    parser.add_argument('--candidate', action='store_true', help='预览时额外保存完整候选 XML')
    parser.add_argument('--plan', help='使用预览生成的 plan.json 直接提交，需配合 --apply')
    parser.add_argument('--targets-file', help='按 UTF-8 JSON 清单顺序批量预览或导入对象')
    tls = parser.add_mutually_exclusive_group()
    tls.add_argument('--ca-file')
    tls.add_argument('--insecure', action='store_true')
    tls.add_argument('--verify-tls', action='store_true')
    args = parser.parse_args(argv)
    if args.readback and not args.apply:
        parser.error('--readback 需要配合 --apply。')
    if args.candidate and (args.apply or args.init):
        parser.error('--candidate 仅用于预览。')
    if args.init and (not args.target_num or args.source or args.input or args.baseline or args.backup_dir or args.only):
        parser.error('--init 需要 --target-num，可选 --appid。')
    if args.appid is not None and not args.init:
        parser.error('--appid 仅用于 --init。')
    if args.plan and (not args.apply or args.source or args.input or args.baseline or args.target_num or args.only):
        parser.error('--plan 需配合 --apply，输入文件、基线、目标和字段由计划确定。')
    if args.targets_file is not None and (args.init or any(value is not None for value in (
            args.source, args.input, args.baseline, args.target_num, args.plan, args.only))):
        parser.error('--targets-file 是批量预览或导入入口，请在清单中指定对象。')
    try:
        if args.input and args.source:
            raise SyncError('文件路径只能提供一次。')
        config, config_path = protocol.load_config(
            args.config or protocol.default_config(SKILL_DIR, args.project_root), bool(args.config),
            extra_fields=('input_base_dir', 'java_source_root'))
        project = resolve_project(args, config, config_path)
        if args.targets_file is not None:
            report = sync_batch(args, config, config_path, project)
            print(json.dumps(report, ensure_ascii=False))
            return 1 if report['failed'] else 0
        report = sync_one(args, config, config_path, project)
    except (SyncError, protocol.TransportError, OSError, ValueError) as error:
        report = failure_report(error)

    print(json.dumps(report, ensure_ascii=False), file=sys.stderr if report['status'] == 'error' else sys.stdout)
    return 1 if report['status'] in ('error', 'conflict') else 0


def sync_one(args, config, config_path, project, client=None):
    saved = []
    remote_status = 'not_attempted'
    request_id = None
    try:
        if args.init:
            client = Client(args, config, config_path)
            return initialize(args, config, config_path, project, client)
        plan_path = Path(args.plan).expanduser().resolve() if args.plan else None
        plan = load_plan(plan_path) if plan_path else None
        if plan is not None:
            args.source, args.baseline = plan['source'], plan['baseline']
            args.only = plan.get('only')
            if args.only not in (None, 'body', 'jsheader'):
                raise SyncError('预览计划的字段范围无效，请重新预览。')
        supplied, baseline = resolve_input(args, config, config_path, project)
        original = baseline.read_bytes()
        if plan is not None and (str(baseline) != plan['baseline'] or digest(original) != plan.get('baseline_sha256')):
            raise SyncError('本地 XML 基线已变更，请重新预览。')
        fields, kind, number, managed_names = parse_record(original)
        if args.only and kind == 'rule':
            raise SyncError('--only 仅用于表单或页面。')
        names = managed_names
        if args.only:
            names = (managed_names[0] if args.only == 'body' else 'jsheader',)
        if args.target_num and args.target_num != number:
            raise SyncError('指定编号与本地 XML 不一致。')
        if kind == 'rule':
            explicit_java = supplied if supplied != baseline else None
            if explicit_java is not None and explicit_java.suffix.lower() != '.java':
                raise SyncError('规则请提供原始 XML 或项目中的 Java 源码路径。')
            source = locate_java_source(project, config, number, explicit_java)
        else:
            source = supplied or baseline.with_suffix('.html')
            if source.suffix.lower() == '.xml' and (not args.baseline or source == baseline):
                raise SyncError('XML 输入必须通过 --baseline 指定独立的原始导出 XML。')
        source_bytes = source.read_bytes()
        if plan is not None and (str(source) != plan['source'] or digest(source_bytes) != plan.get('source_sha256')):
            raise SyncError('本地开发文件已变更，请重新预览。')
        suffix = source.suffix.lower()
        if suffix == '.html':
            desired = extract_html(source_bytes, names)
        elif suffix == '.java':
            if kind != 'rule':
                raise SyncError('Java 输入必须对应规则 XML 基线。')
            try:
                desired = {'rulecode': valid_text(source_bytes.decode('utf-8-sig'))}
            except UnicodeDecodeError:
                raise SyncError('Java 输入必须使用 UTF-8。') from None
        else:
            proposed, proposed_kind, proposed_number, _ = parse_record(source_bytes)
            if identity(proposed, proposed_kind, proposed_number) != identity(fields, kind, number):
                raise SyncError('输入 XML 与基线身份不一致。')
            desired = {name: valid_text(proposed[name]) for name in names}
        if kind == 'rule' and not desired['rulecode'].strip():
            raise SyncError('规则 Java 源码不能为空。')
        check_field_sizes(desired)
        target = identity(fields, kind, number)
        if client is None:
            client = Client(args, config, config_path)
        if plan is not None:
            if plan.get('target') != target or plan.get('connection') != plan_context(client):
                raise SyncError('生效的 BPM 环境、规则或对象与预览计划不一致，请重新预览。')
            with plan_path.with_name('server-before.xml').open('rb') as stream:
                current_data = stream.read(client.limit + 1)
            if len(current_data) > client.limit or digest(current_data) != plan.get('snapshot_sha256'):
                raise SyncError('预览的服务器快照已变更或超过大小限制，请重新预览。')
            current_record = parse_record(current_data)
        else:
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
        expected = {name: digest(current[name]) for name in names} if changes else {}
        planned_changes = {name: digest(desired[name]) for name in changes} if plan is not None else None
        if plan is not None and (conflicts or not changes or plan.get('expected') != expected
                                 or plan.get('changes') != planned_changes):
            raise SyncError('预览计划与当前文件不一致，请重新预览。')
        save_backups = bool(changes) or current != fields
        report_dir = None
        saved_xml = {}
        def write(name, data):
            nonlocal report_dir
            is_xml = name.endswith('.xml')
            if is_xml and data in saved_xml:
                saved_xml[data]['roles'].append(name)
                return saved_xml[data]['path']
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
            return entry['path']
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
                  'selected_fields': [n.upper() for n in names], 'changed_fields': [n.upper() for n in changes],
                  'conflicts': [n.upper() for n in conflicts],
                  'records': 1, 'files': saved, 'remote_status': remote_status, 'warnings': client.warnings}
        if kind == 'rule':
            report['compile_flag'] = current.get('compileflag', '')
            report['publish_required'] = report['compile_flag'] != '0'
        if not args.apply and changes and not conflicts:
            preview_plan = {'version': PLAN_VERSION, 'created_at': datetime.now(timezone.utc).isoformat(),
                            'connection': plan_context(client), 'target': target,
                            'source': str(source), 'baseline': str(baseline),
                            'source_sha256': digest(source_bytes), 'baseline_sha256': digest(original),
                            'snapshot_sha256': digest(current_data), 'only': args.only, 'expected': expected,
                            'changes': {name: digest(desired[name]) for name in changes}}
            report['plan'] = write('plan.json', json.dumps(preview_plan, ensure_ascii=False).encode('utf-8'))
        if args.apply and conflicts:
            raise SyncError('服务器内容与原始基线有冲突，详见 server-before.xml 与 changes.diff；未写入。')
        if args.apply:
            if source.read_bytes() != source_bytes or baseline.read_bytes() != original:
                raise SyncError('本地文件在预览期间发生变化，停止同步。')
            if changes:
                request_id = uuid.uuid4().hex
                payload = dict(target, action='apply', request_id=request_id)
                if args.only:
                    payload['only'] = args.only
                for name in names:
                    payload[name + '_b64'] = base64.b64encode(desired[name].encode('utf-8')).decode('ascii')
                    payload['expected_' + name + '_sha256'] = expected[name]
                remote_status = 'unknown'
                try:
                    verified_data, verified_record, apply_status = client.request(payload)
                except RequestNotSent:
                    remote_status = 'not_attempted'
                    raise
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
            # Keep unselected fields at the last shared version so a later full import still detects conflicts.
            untouched = {name: fields[name] for name in managed_names if name not in names
                         and verified[name] != fields[name]}
            next_fields = dict(verified, **untouched)
            baseline_updated = next_fields != fields
            if baseline_updated:
                next_baseline = patch_record(verified_data, untouched, validated=True) if untouched else verified_data
                protocol.save_file(next_baseline, baseline, overwrite=True)
            report.update(status='ok', verified=True, verification_source=verification_source,
                          remote_status=remote_status, baseline_updated=baseline_updated)
            if plan_path is not None:
                report['plan'] = str(plan_path)
            if kind == 'rule':
                report['compile_flag'] = verified.get('compileflag', '')
                report['publish_required'] = report['compile_flag'] != '0'
            if request_id:
                report['request_id'] = request_id
        return report
    except (SyncError, protocol.TransportError, OSError, ValueError) as error:
        return failure_report(error, client, saved, remote_status, request_id)


if __name__ == '__main__':
    if sys.argv[1:] == [REQUEST_WORKER]:
        sys.exit(request_worker())
    sys.exit(main())
