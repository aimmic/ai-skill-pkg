"""Regressions for the shared BPM transport and standalone Skill packages."""

from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import xml.etree.ElementTree as ET


BPM = Path(__file__).resolve().parents[1] / "skills" / "bpm"
sys.path.insert(0, str(BPM / "bpm-export-xml" / "scripts"))
import export_xml
sys.path.insert(0, str(BPM / "bpm-import-xml" / "scripts"))
import import_xml


class TransportTests(unittest.TestCase):
    def test_entrypoints_share_transport_and_keep_separate_auth_defaults(self):
        protocol = import_xml.protocol
        self.assertEqual(Path(protocol.__file__).resolve(), BPM / "shared" / "bpm_transport.py")
        self.assertIs(export_xml.read_xml_response, protocol.read_xml_response)
        self.assertIs(export_xml.soap_request, protocol.soap_request)
        with patch.dict(os.environ, {"BPM_EXPORT_COOKIE": "export-session",
                                    "BPM_IMPORT_COOKIE": "import-session"}, clear=True):
            export_headers = export_xml.build_headers({}, env_prefix="BPM_EXPORT")
            import_headers = protocol.build_headers({}, env_prefix="BPM_IMPORT")
        self.assertEqual((export_headers["Cookie"], import_headers["Cookie"]),
                         ("export-session", "import-session"))

    def test_read_xml_response_checks_type_and_both_size_bounds(self):
        protocol = import_xml.protocol
        for kind, declared, body, error in (
                ("text/xml", "4", b"<a/>", None),
                ("text/html", "4", b"<a/>", "未返回 XML"),
                ("text/xml", "5", b"<a/>", "超过大小限制"),
                ("text/xml", None, b"<ab/>", "超过大小限制"),
                ("text/xml", "4", b"<a>", "长度不完整")):
            with self.subTest(kind=kind, declared=declared, body=body):
                response = BytesIO(body)
                response.headers = Message()
                response.headers["Content-Type"] = kind
                if declared is not None:
                    response.headers["Content-Length"] = declared
                if error:
                    with self.assertRaisesRegex(protocol.TransportError, error):
                        protocol.read_xml_response(response, 4)
                else:
                    self.assertEqual(protocol.read_xml_response(response, 4), body)

    def test_soap_export_saves_xml_html_and_previous_version(self):
        protocol = import_xml.protocol
        number = "P_Demo_Page"
        fields = {"WF_OrUnid": "page-id", "WF_OrTableName": "BPM_PAGELIST", "pagenum": number,
                  "pagebody": "<p>A & B</p>", "jsheader": ""}
        documents = ET.Element("documents")
        item = ET.SubElement(documents, "Items")
        for name, value in fields.items():
            ET.SubElement(item, "WFItem", name=name).text = value
        xml_data = ET.tostring(documents, encoding="utf-8")
        envelope = ET.Element(f"{{{protocol.SOAP_NS}}}Envelope")
        body = ET.SubElement(envelope, f"{{{protocol.SOAP_NS}}}Body")
        operation = ET.SubElement(body, f"{{{protocol.SERVICE_NS}}}runRuleResponse")
        ET.SubElement(operation, "return").text = xml_data.decode("utf-8")
        data = ET.tostring(envelope, encoding="utf-8")
        response = BytesIO(data)
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "text/xml"
        response.headers["Content-Length"] = str(len(data))

        with tempfile.TemporaryDirectory(prefix="bpm-export-") as tmp:
            root = Path(tmp)
            config = root / "config.json"
            config.write_text('{}', encoding="utf-8")
            credentials = root / "credentials.json"
            credentials.write_text(json.dumps(dict(sysid="demo", syspwd="test", userid="tester")),
                                   encoding="utf-8")
            target = root / "page.xml"
            target.write_bytes(b"previous export")
            stdout, stderr = StringIO(), StringIO()
            with patch.object(export_xml, "make_opener") as make_opener, redirect_stdout(stdout), redirect_stderr(stderr):
                opener = make_opener.return_value
                opener.open.return_value = response
                code = export_xml.main(["--config", str(config), "--credentials-file", str(credentials),
                                        "--base-url", "https://bpm.example/workflow", "--target-num", number,
                                        "--output", str(target)])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout.getvalue())["status"], "ok")
            events = [json.loads(line) for line in stderr.getvalue().splitlines()]
            self.assertIn(("response_read", "end"), [(e["phase"], e["status"]) for e in events])
            request = opener.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://bpm.example/workflow/WF_RunRulePort")
            params = ET.fromstring(request.data).find(".//params")
            self.assertEqual(json.loads(params.text), {"target_num": number})
            self.assertEqual(target.read_bytes(), xml_data)
            self.assertIn(fields["pagebody"], target.with_suffix(".html").read_text(encoding="utf-8"))
            self.assertEqual((root / ".bpm-export" / target.name).read_bytes(), b"previous export")

    def test_export_deadline_reports_blocked_phase_and_keeps_existing_file(self):
        release = Event()
        with tempfile.TemporaryDirectory(prefix="bpm-export-") as tmp:
            root = Path(tmp)
            config = root / "config.json"
            config.write_text("{}", encoding="utf-8")
            target = root / "page.xml"
            target.write_bytes(b"previous export")
            stdout, stderr = StringIO(), StringIO()

            def blocked_request(*args, **kwargs):
                release.wait(5)
                raise TimeoutError

            try:
                with patch.object(export_xml, "make_opener") as make_opener, redirect_stdout(stdout), redirect_stderr(stderr):
                    make_opener.return_value.open.side_effect = blocked_request
                    code = export_xml.main(["--config", str(config), "--transport", "http",
                                            "--base-url", "http://bpm.example", "--target-num", "P_Demo_Page",
                                            "--timeout", "0.25", "--output", str(target)])
                make_opener.return_value.open.assert_called_once()
            finally:
                release.set()

            self.assertEqual(code, 1)
            self.assertEqual(stdout.getvalue(), "")
            entries = [json.loads(line) for line in stderr.getvalue().splitlines()]
            error = next(entry for entry in entries if entry.get("status") == "error")
            self.assertIn("0.25 秒总时限", error["message"])
            self.assertIn("response_headers", error["message"])
            self.assertEqual(error["saved_files"], [])
            self.assertEqual(target.read_bytes(), b"previous export")
            self.assertFalse((root / ".bpm-export").exists())

    def test_import_write_does_not_retry_a_redirect(self):
        args = Namespace(
            transport="http", rule=None, base_url="https://bpm.example", timeout=None,
            max_mb=None, ca_file=None, insecure=False, verify_tls=False, cookie_file=None,
        )
        with patch.dict(os.environ, {}, clear=True), patch('sys.stdin') as stdin, patch('sys.stdout') as stdout, redirect_stderr(StringIO()), patch.object(import_xml.protocol, "make_opener") as make_opener:
            client = import_xml.Client(args, {}, None)
            error = HTTPError(client.url, 302, "Found", Message(), BytesIO())
            error.headers["Location"] = "https://other.example"
            opener = make_opener.return_value
            opener.open.side_effect = error
            spec = dict(action="apply", timeout=1, limit=1000, url=client.url,
                        tls=client.tls_options, headers=client.headers)
            stdin.buffer = BytesIO(json.dumps(spec).encode("utf-8") + b"\naction=apply")
            stdout.buffer = BytesIO()
            import_xml.request_worker()
            self.assertIn("HTTP 302", json.loads(stdout.buffer.getvalue())["error"])
            opener.open.assert_called_once()
            request = opener.open.call_args.args[0]
            self.assertEqual((request.full_url, request.method), (client.url, "POST"))

    def test_import_hard_deadline_ends_network_worker_and_resets_for_next_object(self):
        args = Namespace(
            transport="http", rule=None, base_url="https://bpm.example", timeout=0.25,
            max_mb=None, ca_file=None, insecure=False, verify_tls=False, cookie_file=None,
        )
        with tempfile.TemporaryDirectory(prefix="bpm-import-worker-") as tmp:
            worker = Path(tmp) / "worker.py"
            worker.write_text("import time\ntime.sleep(20)\n", encoding="utf-8")
            with patch.object(import_xml, "__file__", str(worker)), redirect_stderr(StringIO()):
                client = import_xml.Client(args, {}, None)
                with self.assertRaisesRegex(import_xml.SyncError, "0.25 秒网络总时限"):
                    client.request({"action": "apply"})
                with self.assertRaises(import_xml.RequestNotSent):
                    client.request({"action": "read"})
                client.start_object()
                self.assertEqual(client.remaining, 0.25)


class PackageTests(unittest.TestCase):
    def run_command(self, command, cwd, *, code=0):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result.stdout

    def check_installations(self, installer):
        shared = (BPM / "shared" / "bpm_transport.py").read_bytes()
        for selection in ("export", "import", "all"):
            with self.subTest(selection=selection), tempfile.TemporaryDirectory(prefix="bpm-package-") as tmp:
                root = Path(tmp)
                command, update, dry_run = installer(root, selection)
                summary = json.loads(self.run_command(command + [dry_run], root))
                expected = {"import", "export"} if selection == "all" else {selection}
                self.assertEqual(summary["status"], "planned")
                self.assertEqual(len(summary["installations"]), len(expected))
                skills_dir = root / ".agents" / "skills"
                self.assertFalse(skills_dir.exists())
                self.run_command(command, root)
                self.assertEqual({p.name for p in skills_dir.iterdir()}, {f"bpm-{kind}-xml" for kind in expected})
                for kind in expected:
                    scripts = skills_dir / f"bpm-{kind}-xml" / "scripts"
                    self.assertEqual((scripts / "bpm_transport.py").read_bytes(), shared)
                    # Isolate imports from PYTHONPATH and launch outside the repo.
                    self.run_command([sys.executable, "-B", "-E", str(scripts / f"{kind}_xml.py"), "--help"], root)
                if selection == "import":
                    # Older installations already have a private copy of the module.
                    bundled = skills_dir / "bpm-import-xml" / "scripts" / "bpm_transport.py"
                    bundled.write_bytes(b"# old private module")
                    self.run_command(command, root, code=1)
                    self.assertEqual(bundled.read_bytes(), b"# old private module")
                    summary = json.loads(self.run_command(command + [update], root))
                    self.assertEqual(summary["installations"][0]["changes"],
                                     [{"path": "scripts/bpm_transport.py", "action": "update"}])
                    self.assertEqual(bundled.read_bytes(), shared)
                summary = json.loads(self.run_command(command, root))
                self.assertTrue(all(not item["changes"] for item in summary["installations"]))

    def test_python_installer_bundles_shared_module(self):
        def command(root, selection):
            return ([sys.executable, "-B", str(BPM / "install_bpm_skills.py"), "--scope", "user",
                     "--user-home", str(root), "--tool", "codex", "--skill", selection], "--update", "--dry-run")
        self.check_installations(command)

    @unittest.skipUnless(shutil.which("powershell") or shutil.which("pwsh"), "PowerShell is unavailable")
    def test_powershell_installer_bundles_shared_module(self):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        policy = ["-ExecutionPolicy", "Bypass"] if os.name == "nt" else []

        def command(root, selection):
            return ([shell, "-NoProfile", "-NonInteractive", *policy,
                     "-File", str(BPM / "install_bpm_skills.ps1"), "-Scope", "user", "-UserHome", str(root),
                     "-Tool", "codex", "-Skill", selection], "-Update", "-DryRun")
        self.check_installations(command)


if __name__ == "__main__":
    unittest.main()
