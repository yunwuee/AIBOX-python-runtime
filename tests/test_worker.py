import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


WORKER = Path(__file__).resolve().parents[1] / "python" / "worker.py"
spec = importlib.util.spec_from_file_location("aibox_worker_test", WORKER)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

SOURCE = '''# coding: gb18030
from base.spider import Spider as Base
from pathlib import Path
import hashlib, json
print("source log")
class Example(Base):
    def init(self, extend):
        self.extend = extend
        self.calls = 0
        return self
    def homeContent(self, use_filter):
        return json.dumps({"class": ["甲"], "filter": use_filter})
    def homeVideoContent(self):
        return {"list": [self.extend]}
    def categoryContent(self, tid, page, use_filter, filters):
        return {"args": [tid, page, use_filter, filters]}
    def searchContent(self, word, quick, page):
        return {"args": [word, quick, page]}
    def detailContent(self, ids):
        return {"ids": ids, "path": __file__, "digest": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    def playerContent(self, flag, episode, vip):
        return {"args": [flag, episode, vip], "lrc": "原样"}
    def action(self, key, value):
        self.calls += 1
        return {"args": [key, value], "extend": self.extend, "calls": self.calls}
globals()["Spi" + "der"] = Example
'''


class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "短剧 + 空格.py"
        self.path.write_bytes(SOURCE.replace("\n", "\r\n").encode("gb18030"))

    def request(self, action, params=None, extend="扩展+甲"):
        return {"path": str(self.path), "extend": extend, "action": action, "params": params or {}}

    def call(self, action, params=None, extend="扩展+甲"):
        with contextlib.redirect_stderr(io.StringIO()):
            return worker.dispatch(self.request(action, params, extend))

    def test_actions_original_bytes_filename_and_dynamic_export(self):
        original = self.path.read_bytes()
        self.assertEqual(self.call("home"), {"class": ["甲"], "filter": True, "list": ["扩展+甲"]})
        filters = {"地区": "中国+海外"}
        self.assertEqual(self.call("category", {"t": "/分类/%2B", "pg": "2", "filters": filters})["args"],
                         ["/分类/%2B", "2", True, filters])
        self.assertEqual(self.call("search", {"wd": "查 + 字", "pg": 2})["args"], ["查 + 字", False, 2])
        detail = self.call("detail", {"ids": "一,二"})
        self.assertEqual(detail, {"ids": ["一", "二"], "path": str(self.path), "digest": hashlib.sha256(original).hexdigest()})
        self.assertEqual(self.call("detail", {"ids": ["一,二"]})["ids"], ["一,二"])
        self.assertEqual(self.call("play", {"flag": "线路1", "play": "#id/%2B+"}),
                         {"args": ["线路1", "#id/%2B+", []], "lrc": "原样"})
        self.assertEqual(self.path.read_bytes(), original)

    def test_instances_and_source_revision(self):
        args = {"action": "选择", "value": "✓"}
        self.assertEqual(self.call("action", args), {"args": ["选择", "✓"], "extend": "扩展+甲", "calls": 1})
        self.assertEqual(self.call("action", args)["calls"], 2)
        self.assertEqual(self.call("action", args, extend="另一个配置")["calls"], 1)
        stat = self.path.stat()
        self.path.write_bytes(self.path.read_bytes().replace(b"self.calls = 0", b"self.calls = 7"))
        os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.call("action", args)["calls"], 8)

    def test_existing_home_list_and_two_argument_search(self):
        self.path.write_text('''class Spider:
    def homeContent(self, filters): return {"list": [1], "filters": {}}
    def homeVideoContent(self): raise AssertionError("home already has list")
    def searchContent(self, word, quick): return {"list": [word, quick]}
''', encoding="utf-8")
        self.assertEqual(self.call("home"), {"list": [1], "filters": {}})
        self.assertEqual(self.call("search", {"wd": "旧版", "pg": 3}), {"list": ["旧版", False]})

    def test_uppercase_suffix_and_empty_optional_recommendations(self):
        self.path = self.path.rename(self.path.with_suffix(".PY"))
        self.path.write_text('''class Spider:
    def homeContent(self, filters): return {"class": [1]}
    def homeVideoContent(self): pass
''', encoding="utf-8")
        self.assertEqual(self.call("home"), {"class": [1]})

    def test_source_method_error_is_not_retried(self):
        self.path.write_text('''class Spider:
    def searchContent(self, word, quick, pg=1):
        self.n = getattr(self, "n", 0) + 1
        raise TypeError("source error")
    def homeContent(self, filters): return {"list": [self.n]}
''', encoding="utf-8")
        with self.assertRaisesRegex(TypeError, "source error"):
            self.call("search", {"wd": "x"})
        self.assertEqual(self.call("home"), {"list": [1]})

    def test_stdio_log_isolation_and_recovery_after_source_error(self):
        self.path.write_text('''from base.spider import Spider as Base
import os
print("plain log")
os.write(1, b"native log\\xff\\n")
class Spider(Base):
    def homeContent(self, filters): return {"list": [self.extend]}
''', encoding="utf-8")
        envelopes = [{"id": i, "op": "invoke", "request": self.request(op)}
                     for i, op in enumerate(("search", "home"))]
        run = subprocess.run([sys.executable, "-B", "-u", str(WORKER), "--stdio"],
                             input="".join(json.dumps(item) + "\n" for item in envelopes).encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=True)
        error, success = map(json.loads, run.stdout.splitlines())
        self.assertEqual(error["id"], 0)
        self.assertIn("error", error)
        self.assertEqual(success, {"id": 1, "result": {"list": ["扩展+甲"]}})
        self.assertIn(b"plain log", run.stderr)
        self.assertIn(b"native log\xff", run.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows process handle lifecycle")
    def test_host_exit_reaps_worker_during_a_source_call(self):
        import _winapi

        ready = self.path.with_suffix(".running")
        self.path.write_text('''from pathlib import Path
import time
class Spider:
    def homeContent(self, filters):
        Path(__file__).with_suffix(".running").touch()
        time.sleep(30)
        return {}
''', encoding="utf-8")
        parent_code = '''import os, subprocess, sys
child = subprocess.Popen([sys.executable, "-B", "-u", sys.argv[1], "--stdio"],
                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
child.stdin.write(sys.argv[2].encode() + b"\\n")
child.stdin.flush()
print(child.pid, flush=True)
sys.stdin.readline()
os._exit(0)
'''
        message = json.dumps({"id": 1, "op": "invoke", "request": self.request("home")})
        with subprocess.Popen([sys.executable, "-B", "-c", parent_code, str(WORKER), message],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as parent:
            process_terminate = 0x0001
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE | process_terminate,
                                         False, int(parent.stdout.readline()))
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists())
                parent.stdin.write(b"exit\n")
                parent.stdin.flush()
                parent.wait(timeout=5)
                self.assertEqual(_winapi.WaitForSingleObject(handle, 5000), _winapi.WAIT_OBJECT_0)
            finally:
                parent.kill()
                if _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0:
                    _winapi.TerminateProcess(handle, 1)
                _winapi.CloseHandle(handle)


if __name__ == "__main__":
    unittest.main()
