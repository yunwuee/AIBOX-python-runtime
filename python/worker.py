"""TVBox Spider bridge shared by the embedded interpreters and desktop worker."""

import base64
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import inspect
import json
import os
import re
import sys
import threading
import types
from collections import OrderedDict
from pathlib import Path


class Spider:
    """Common base.spider helpers. Each loaded source owns its own instance."""

    def init(self, extend=""):
        self.extend = extend

    @staticmethod
    def _request(method, url, encoding=None, **kwargs):
        import requests

        kwargs.setdefault("timeout", 10)
        response = requests.request(method, url, **kwargs)
        if encoding:
            response.encoding = encoding
        return response

    def fetch(self, url, params=None, **kwargs):
        return self._request("GET", url, params=params, **kwargs)

    def post(self, url, data=None, **kwargs):
        return self._request("POST", url, data=data, **kwargs)

    @staticmethod
    def html(text):
        from lxml import etree

        return etree.HTML(text)

    @staticmethod
    def json2str(value):
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def str2json(text):
        return json.loads(text)

    @staticmethod
    def base64Encode(text):
        return base64.b64encode(text.encode("utf-8")).decode("ascii")

    @staticmethod
    def base64Decode(text):
        return base64.b64decode(text).decode("utf-8")

    @staticmethod
    def cleanText(text):
        return re.sub(r"[\n\t\r\u3000]", "", text).strip()

    @staticmethod
    def log(message):
        print(message, file=sys.stderr)

    def getCache(self, key):
        return self.__dict__.get("_spider_cache", {}).get(key)

    def setCache(self, key, value):
        self.__dict__.setdefault("_spider_cache", {})[key] = value

    def delCache(self, key):
        self.__dict__.get("_spider_cache", {}).pop(key, None)


def _install_base():
    # Mobile hosts receive this single file as source text, including base.spider.
    base = sys.modules.get("base")
    if base is None:
        base = types.ModuleType("base")
        base.__path__ = []
        sys.modules["base"] = base
    if getattr(sys.modules.get("base.spider"), "Spider", None) is not Spider:
        module = types.ModuleType("base.spider")
        module.Spider = Spider
        base.spider = sys.modules["base.spider"] = module


def self_check() -> str:
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 10):
        raise RuntimeError("需要 CPython 3.10，当前为 " + sys.version.split()[0])
    import ssl
    import zlib
    import requests
    import Crypto
    from Crypto.Cipher import AES

    _install_base()
    from base.spider import Spider as BaseSpider

    class CheckSpider(BaseSpider):
        def homeContent(self, filters):
            return self.json2str({"list": [self.extend] if filters else []})

    probe = CheckSpider()
    probe.init("ok")
    aes = AES.new(bytes(16), AES.MODE_ECB).encrypt(bytes(16)).hex()
    if (aes != "66e94bd4ef8a2c3b884cfa59ca342b2e"
            or not ssl.OPENSSL_VERSION or not zlib.ZLIB_VERSION
            or _call(probe, "home", {}) != {"list": ["ok"]}):
        raise RuntimeError("Python 兼容包自检失败")
    return "CPython %s · requests %s · pycryptodome %s" % (
        sys.version.split()[0], requests.__version__, Crypto.__version__)


_lock = threading.RLock()
_instances = OrderedDict()
_actions = {"home", "category", "search", "detail", "play", "action"}


def _forget_module(name):
    for key in tuple(sys.modules):
        if key == name or key.startswith(name + "."):
            sys.modules.pop(key, None)


def _instance(path, extend):
    # Hash the bytes being compiled. An in-place update can have the same size
    # and mtime and Python's timestamp-based .pyc cache would miss it.
    raw = path.read_bytes()
    revision = hashlib.sha256(raw).digest()
    key = (str(path), extend)
    cached = _instances.get(key)
    if cached and cached[0] == revision:
        _instances.move_to_end(key)
        return cached[2]
    identity = hashlib.sha256(os.fsencode(path) + b"\0" + extend.encode("utf-8") + revision)
    name = "_aibox_spider_" + identity.hexdigest()
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(
        name, path, loader=loader, submodule_search_locations=[str(path.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        # compile(bytes, ...) honors the original PEP 263 declaration and BOM.
        # Preserve __file__ for scripts which check their own file contents.
        exec(compile(raw, str(path), "exec", dont_inherit=True), module.__dict__)
        factory = getattr(module, "Spider", None)
        if not callable(factory):
            raise AttributeError("源文件未导出 Spider")
        spider = factory()
        init = getattr(spider, "init", None)
        if callable(init):
            init(extend)
    except BaseException:
        _forget_module(name)
        raise
    if cached:
        _forget_module(cached[1])
    _instances[key] = revision, name, spider
    _instances.move_to_end(key)
    if len(_instances) > 12:
        _, (_, evicted, _) = _instances.popitem(last=False)
        _forget_module(evicted)
    return spider


def _object(value):
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise TypeError("Spider 接口应返回 JSON 对象")
    return value


def _call(spider, action, params):
    if action == "home":
        home = _object(spider.homeContent(True))
        recommend = getattr(spider, "homeVideoContent", None)
        if not home.get("list") and callable(recommend):
            extra = recommend()
            if extra is not None and extra != "":
                extra = _object(extra)
                if "list" in extra:
                    home = dict(home, list=extra["list"])
        return home
    if action == "category":
        filters = params.get("filters", {})
        if not isinstance(filters, dict):
            raise TypeError("分类 filters 应为对象")
        return spider.categoryContent(params["t"], params.get("pg", 1), True, filters)
    if action == "search":
        method = spider.searchContent
        args = (params["wd"], False, params.get("pg", 1))
        # Older Spiders omit pg. Select the signature before the single call.
        try:
            inspect.signature(method).bind(*args)
        except TypeError:
            args = args[:2]
        return method(*args)
    if action == "detail":
        ids = params["ids"]
        if isinstance(ids, str):
            ids = ids.split(",")
        if not isinstance(ids, list):
            raise TypeError("详情 ids 应为字符串或数组")
        return spider.detailContent(ids)
    if action == "play":
        return spider.playerContent(params.get("flag", ""), params["play"], [])
    return spider.action(params["action"], params.get("value", ""))


def dispatch(request: dict) -> dict:
    """Invoke an original source file and return its JSON object directly."""
    action = request["action"]
    if action not in _actions:
        raise ValueError("未知的 Spider 操作: " + str(action))
    path = Path(request["path"]).absolute()
    extend = request.get("extend", "")
    with _lock, contextlib.redirect_stdout(sys.stderr):
        _install_base()
        original_path = sys.path[:]
        sys.path.insert(0, str(path.parent))
        try:
            spider = _instance(path, extend)
            return _object(_call(spider, action, request.get("params", {})))
        except (SystemExit, KeyboardInterrupt) as exc:
            raise RuntimeError("Spider 中止了本次调用") from exc
        finally:
            sys.path[:] = original_path


def _watch_parent():
    # stdin EOF is sufficient when idle. This also reaps a worker stuck inside
    # source code or a native network call when the Flutter process exits.
    parent = os.getppid()
    if os.name == "nt":
        import _winapi

        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, parent)
        except PermissionError:
            return
        except ProcessLookupError:
            os._exit(0)
        try:
            _winapi.WaitForSingleObject(handle, _winapi.INFINITE)
        finally:
            _winapi.CloseHandle(handle)
    else:
        import time

        while os.getppid() == parent:
            time.sleep(1)
    os._exit(0)


def _serve():
    threading.Thread(target=_watch_parent, daemon=True).start()
    # Preserve a private reply pipe and redirect fd 1 itself. This also isolates
    # os.write, native extensions and prints from threads spawned by a source.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0) as replies:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        for line in sys.stdin.buffer:
            request_id = None
            try:
                envelope = json.loads(line)
                request_id = envelope["id"]
                if envelope["op"] == "prepare":
                    result = self_check()
                elif envelope["op"] == "invoke":
                    result = dispatch(envelope["request"])
                else:
                    raise ValueError("未知的 Python worker 操作")
                reply = json.dumps({"id": request_id, "result": result}, allow_nan=False)
            except Exception as exc:
                reply = json.dumps({"id": request_id, "error": "%s: %s" % (type(exc).__name__, str(exc)[:1500])})
            replies.write(reply.encode("ascii") + b"\n")


if __name__ == "__main__" and getattr(sys, "argv", [])[1:] == ["--stdio"]:
    _serve()
    os._exit(0)
