"""Exercise the import CLI with an in-memory BPM endpoint."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/bpm/bpm-import-xml/scripts'))
import import_xml as cli


def snapshot(kind, number, values):
    table, number_field, _ = cli.protocol.TARGETS[kind]
    root = ET.Element('documents')
    item = ET.SubElement(root, 'Items')
    fields = dict(values, wf_ortablename=table, wf_orunid='ID1', wf_appid='Demo')
    fields[number_field] = number
    for name, value in fields.items():
        ET.SubElement(item, 'WFItem', name=name).text = value
    return ET.tostring(root, encoding='utf-8').replace(b'\r', b'&#13;')


class FakeClient:
    transport = 'webservice'
    url = 'https://bpm.example/WF_RunRulePort'
    rule = 'R_S001_BImportXml'
    limit = 64 * 1024 * 1024
    warnings = []

    def __init__(self, kind, number, values):
        self.kind = kind
        self.number = number
        self.values = values.copy()
        self.requests = []

    def request(self, params):
        self.requests.append(params.copy())
        action = params['action']
        status = action
        if action == 'apply':
            names = tuple(self.values.keys() & {'formbody', 'pagebody', 'jsheader', 'rulecode'})
            if params.get('only') == 'body':
                names = (cli.protocol.BODY_FIELDS[self.kind],)
            elif params.get('only') == 'jsheader':
                names = ('jsheader',)
            desired = {name: base64.b64decode(params[name + '_b64']).decode('utf-8') for name in names}
            if all(self.values[name] == desired[name] for name in names):
                status = 'unchanged'
            else:
                for name in names:
                    if params['expected_' + name + '_sha256'] != cli.digest(self.values[name]):
                        raise cli.RuleError('VERSION_CONFLICT')
                status = 'applied'
                self.values.update(desired)
        data = snapshot(self.kind, self.number, self.values)
        return data, cli.parse_record(data), status


class FakeBatchClient(FakeClient):
    def __init__(self, *targets):
        self.targets = {target.number: target for target in targets}
        self.requests = []

    def start_object(self):
        pass

    def request(self, params):
        self.requests.append(params.copy())
        return self.targets[params['target_num']].request(params)


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.config = self.project / 'config.json'
        self.config.write_text('{}', encoding='utf-8')
        self.use_target('page', 'P_Demo_Page', {'pagebody': 'old\r\nbody', 'jsheader': 'old script'})

    def use_target(self, kind, number, values):
        self.backend = FakeClient(kind, number, values)
        self.number, self.kind = number, kind
        self.base = self.project / 'aicoding' / 'Demo' / kind / number / (number + '.xml')

    def call_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, 'Client', return_value=self.backend) as client, redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['--config', str(self.config), '--project-root', str(self.project), *args])
        self.clients_created = client.call_count
        return code, json.loads(out.getvalue() or err.getvalue())

    def init(self):
        code, result = self.call_cli('--target-num', self.number, '--init')
        self.assertEqual((code, result['status']), (0, 'initialized'))
        return result

    def write_html(self, **changes):
        values = dict(self.backend.values, **changes)
        self.base.with_suffix('.html').write_bytes(cli.development_html(values, cli.protocol.BODY_FIELDS[self.kind]))

    def preview(self, *options):
        code, result = self.call_cli('--target-num', self.number, '--dry-run', *options)
        self.assertEqual(code, 0, result)
        return Path(result['plan'])

    def test_apply_timeout_preserves_backup_and_reports_unknown(self):
        self.init()
        self.write_html(pagebody='new body')
        original = self.base.read_bytes()
        request = self.backend.request

        def timeout_after_read(params):
            if params['action'] == 'apply':
                raise cli.SyncError('本对象达到网络总时限。')
            return request(params)

        with patch.object(self.backend, 'request', side_effect=timeout_after_read) as send:
            code, report = self.call_cli('--target-num', self.number, '--apply')
        self.assertEqual(code, 1)
        self.assertEqual(report['remote_status'], 'unknown')
        self.assertEqual([call.args[0]['action'] for call in send.call_args_list], ['read', 'apply'])
        self.assertEqual(report['request_id'], send.call_args.args[0]['request_id'])
        self.assertTrue(report['saved_files'])
        self.assertEqual(self.base.read_bytes(), original)

    def write_targets(self, *items):
        path = self.project / 'targets.json'
        path.write_text(json.dumps(items), encoding='utf-8')
        return str(path)

    def test_batch_uses_one_client_and_continues_after_conflict(self):
        self.init()
        self.write_html(pagebody='new page')
        page, page_baseline = self.backend, self.base

        self.use_target('form', 'F_Demo_Form', {'formbody': 'old form', 'jsheader': ''})
        self.init()
        self.write_html(formbody='new form')
        form = self.backend
        form.values['formbody'] = 'concurrent form edit'

        self.use_target('rule', 'R_Demo_Rule', {'rulecode': 'class Old {}', 'classpath': 'demo.Rule', 'compileflag': '1'})
        self.init()
        rule, rule_baseline = self.backend, self.base
        java = self.project / 'src/twbpm/src/demo' / (rule.number + '.java')
        java.parent.mkdir(parents=True)
        java.write_bytes(b'package demo; class Rule {}')

        self.backend = FakeBatchClient(page, form, rule)
        targets = self.write_targets({'type': 'page', 'target_num': page.number},
                                     {'type': 'form', 'target_num': form.number},
                                     {'target_num': rule.number})
        code, result = self.call_cli('--targets-file', targets)
        self.assertEqual((code, result['status'], result['mode'], self.clients_created), (1, 'partial', 'preview', 1))
        self.assertEqual([item['status'] for item in result['results']], ['preview', 'conflict', 'preview'])
        self.assertTrue(Path(result['results'][0]['plan']).is_file())
        self.assertEqual([r['action'] for r in self.backend.requests], ['read', 'read', 'read'])

        self.backend.requests.clear()
        code, result = self.call_cli('--targets-file', targets, '--apply')
        self.assertEqual((code, result['status'], result['succeeded'], result['failed']), (1, 'partial', 2, 1))
        self.assertEqual(self.clients_created, 1)
        self.assertEqual([(r['target_num'], r['action']) for r in self.backend.requests],
                         [(page.number, 'read'), (page.number, 'apply'), (form.number, 'read'),
                          (rule.number, 'read'), (rule.number, 'apply')])
        self.assertEqual(result['results'][1]['remote_status'], 'not_attempted')
        self.assertEqual(form.values['formbody'], 'concurrent form edit')
        self.assertTrue(result['results'][2]['publish_required'])
        self.assertEqual(cli.parse_record(page_baseline.read_bytes())[0]['pagebody'], 'new page')
        self.assertEqual(cli.parse_record(rule_baseline.read_bytes())[0]['rulecode'], java.read_text(encoding='utf-8'))

    def test_batch_rejects_invalid_manifest_before_any_request(self):
        for invalid in ({'target_num': self.number}, {'target_num': 'F_Demo_Form', 'type': 'rule'}):
            with self.subTest(invalid=invalid):
                targets = self.write_targets({'target_num': self.number}, invalid)
                code, result = self.call_cli('--targets-file', targets, '--apply')
                self.assertEqual((code, result['remote_status'], self.clients_created), (1, 'not_attempted', 0))
                self.assertIn('第 2 项', result['message'])
                self.assertEqual(self.backend.requests, [])

    def test_preview_replay_sends_apply_without_another_read(self):
        self.init()
        self.write_html(pagebody='new\nbody')
        plan = self.preview()
        code, result = self.call_cli('--plan', str(plan), '--apply')
        self.assertEqual((code, result['verification_source']), (0, 'apply_response'))
        self.assertEqual([r['action'] for r in self.backend.requests], ['init', 'read', 'apply'])
        self.assertEqual(cli.parse_record(self.base.read_bytes())[0]['pagebody'], 'new\r\nbody')
        self.assertTrue(result['baseline_updated'])

    def test_plan_rejects_source_edit_snapshot_edit_and_environment_change(self):
        self.init()
        self.write_html(pagebody='reviewed')
        plan = self.preview()
        others = plan.with_name('server-before.xml')
        before = others.read_bytes()
        others.write_bytes(before + b' ')
        self.assertEqual(self.call_cli('--plan', str(plan), '--apply')[0], 1)
        others.write_bytes(before)
        with patch.object(self.backend, 'url', 'https://other.example/WF_RunRulePort'):
            self.assertEqual(self.call_cli('--plan', str(plan), '--apply')[0], 1)
        self.write_html(pagebody='edited after review')
        self.assertEqual(self.call_cli('--plan', str(plan), '--apply')[0], 1)
        self.assertEqual([r['action'] for r in self.backend.requests], ['init', 'read'])

    def test_plan_preserves_remote_change_and_returns_version_conflict(self):
        self.init()
        self.write_html(pagebody='reviewed')
        plan = self.preview()
        self.backend.values['pagebody'] = 'remote edit'
        code, result = self.call_cli('--plan', str(plan), '--apply')
        self.assertEqual((code, result['remote_status'], result['error_code']), (1, 'rejected', 'VERSION_CONFLICT'))
        self.assertEqual(self.backend.values['pagebody'], 'remote edit')
        self.assertEqual(cli.parse_record(self.base.read_bytes())[0]['pagebody'], 'old\r\nbody')

    def test_init_roundtrips_form_and_protects_existing_html(self):
        self.use_target('form', 'F_Demo_Form', {'formbody': '<div>表单</div>', 'jsheader': ''})
        result = self.init()
        self.assertEqual(len(result['files']), 2)
        html = self.base.with_suffix('.html')
        self.assertEqual(cli.extract_html(html.read_bytes(), ('formbody', 'jsheader')), self.backend.values)
        html.write_bytes(b'local work')
        code, result = self.call_cli('--target-num', self.number, '--appid', 'Demo', '--init')
        self.assertEqual((code, self.backend.requests[-1]['appid'], html.read_bytes()), (1, 'Demo', b'local work'))

    def test_rule_init_produces_only_xml_without_searching_for_java(self):
        self.use_target('rule', 'R_Demo_Rule', {'rulecode': 'class Rule {}', 'classpath': 'demo.Rule'})
        result = self.init()
        self.assertEqual([Path(f['path']) for f in result['files']], [self.base])

    def test_rule_plan_reuses_xml_baseline_and_existing_java_source(self):
        self.use_target('rule', 'R_Demo_Rule', {'rulecode': 'class Old {}', 'classpath': 'demo.Rule', 'compileflag': '1'})
        self.init()
        java = self.project / 'src/twbpm/src/demo' / (self.number + '.java')
        java.parent.mkdir(parents=True)
        java.write_bytes(b'package demo; class Rule {}')
        plan = self.preview()
        code, result = self.call_cli('--plan', str(plan), '--apply')
        self.assertEqual((code, result['selected_fields'], result['publish_required']), (0, ['RULECODE'], True))
        self.assertEqual([r['action'] for r in self.backend.requests], ['init', 'read', 'apply'])
        self.assertEqual(self.backend.values['rulecode'], java.read_text(encoding='utf-8'))

    def test_explicit_java_path_skips_search_when_filenames_repeat(self):
        self.use_target('rule', 'R_Demo_Rule', {'rulecode': 'class Old {}', 'classpath': 'demo.Rule'})
        self.init()
        root = self.project / 'src/twbpm/src'
        chosen = root / 'demo' / (self.number + '.java')
        duplicate = root / 'other' / chosen.name
        for path, content in ((chosen, b'package demo; class Rule {}'), (duplicate, b'class Other {}')):
            path.parent.mkdir(parents=True)
            path.write_bytes(content)

        code, result = self.call_cli('--target-num', self.number, '--apply')
        self.assertEqual((code, result['remote_status']), (1, 'not_attempted'))
        self.assertIn('找到多个', result['message'])
        self.assertEqual([r['action'] for r in self.backend.requests], ['init'])

        with patch.object(Path, 'rglob', side_effect=AssertionError('explicit path must skip source search')):
            code, result = self.call_cli(str(chosen), '--apply')
        self.assertEqual((code, result['status']), (0, 'ok'))
        self.assertEqual([r['action'] for r in self.backend.requests], ['init', 'read', 'apply'])
        self.assertEqual(self.backend.values['rulecode'], chosen.read_text(encoding='utf-8'))

    def test_explicit_java_with_different_filename_uses_baseline_rule_and_replays_plan(self):
        self.use_target('rule', 'R_Demo_Rule', {'rulecode': 'class Old {}', 'classpath': 'demo.Rule'})
        self.init()
        java = self.project / 'src/twbpm/src/demo/Rule.java'
        java.parent.mkdir(parents=True)
        java.write_bytes(b'package demo; class Rule {}')

        with patch.object(Path, 'rglob', side_effect=AssertionError('explicit path must skip source search')):
            code, result = self.call_cli(str(java), '--baseline', str(self.base), '--dry-run')
            self.assertEqual((code, result['status']), (0, 'preview'))
            code, result = self.call_cli('--plan', result['plan'], '--apply')
        self.assertEqual((code, result['status']), (0, 'ok'))
        self.assertEqual([r['action'] for r in self.backend.requests], ['init', 'read', 'apply'])
        self.assertEqual(self.backend.requests[-1]['target_num'], self.number)
        self.assertEqual(self.backend.values['rulecode'], java.read_text(encoding='utf-8'))

    def test_explicit_java_outside_source_root_fails_before_request(self):
        self.use_target('rule', 'R_Demo_Rule', {'rulecode': 'class Old {}', 'classpath': 'demo.Rule'})
        self.init()
        (self.project / 'src/twbpm/src').mkdir(parents=True)
        java = self.project / (self.number + '.java')
        java.write_bytes(b'package demo; class Rule {}')

        code, result = self.call_cli(str(java), '--apply')
        self.assertEqual((code, result['remote_status'], self.clients_created), (1, 'not_attempted', 0))
        self.assertIn('java_source_root 之外', result['message'])
        self.assertEqual([r['action'] for r in self.backend.requests], ['init'])

    def test_init_write_failure_leaves_no_partial_object(self):
        save_file = cli.protocol.save_file

        def fail_on_html(data, filename):
            if filename.suffix == '.html':
                raise OSError('mock disk error')
            save_file(data, filename)

        with patch.object(cli.protocol, 'save_file', side_effect=fail_on_html):
            code, result = self.call_cli('--target-num', self.number, '--init')
        self.assertEqual((code, result['remote_status']), (1, 'not_attempted'))
        self.assertFalse(self.base.parent.exists())
        self.init()

    def test_partial_plan_keeps_unselected_remote_change_and_old_baseline(self):
        self.init()
        self.write_html(pagebody='new body')
        plan = self.preview('--only', 'body')
        self.backend.values['jsheader'] = 'concurrent remote script change'
        code, result = self.call_cli('--plan', str(plan), '--apply')
        self.assertEqual((code, result['selected_fields']), (0, ['PAGEBODY']))
        request = self.backend.requests[-1]
        self.assertEqual(request['only'], 'body')
        self.assertNotIn('jsheader_b64', request)
        self.assertNotIn('expected_jsheader_sha256', request)
        self.assertEqual(self.backend.values['jsheader'], 'concurrent remote script change')
        server_after = next(Path(f['path']) for f in result['files'] if 'server-after.xml' in f['roles'])
        self.assertEqual(cli.parse_record(server_after.read_bytes())[0]['jsheader'], self.backend.values['jsheader'])
        self.assertEqual(cli.parse_record(self.base.read_bytes())[0]['jsheader'], 'old script')
        code, result = self.call_cli('--target-num', self.number, '--dry-run')
        self.assertEqual((code, result['conflicts']), (1, ['JSHEADER']))
        self.assertNotIn('plan', result)

    def test_script_only_allows_empty_value_and_ignores_local_body_edits(self):
        self.init()
        self.write_html(pagebody='local body not selected', jsheader='')
        code, result = self.call_cli('--target-num', self.number, '--only', 'jsheader', '--apply')
        self.assertEqual((code, result['changed_fields']), (0, ['JSHEADER']))
        request = self.backend.requests[-1]
        self.assertNotIn('pagebody_b64', request)
        self.assertEqual(request['jsheader_b64'], '')
        self.assertEqual(self.backend.values['pagebody'], 'old\r\nbody')


if __name__ == '__main__':
    unittest.main()
