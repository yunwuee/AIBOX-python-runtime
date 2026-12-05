# Python 插件仓库

本目录是独立的 `yunwuee/AIBOX-python-runtime` Git 仓库，与 Flutter 主应用分别提交和发布。

- Python 兼容和 Spider 调用实现位于 `python/worker.py`。不得放入用户源、凭据、抓取结果或私有主应用源码。
- 改代码先运行 `python -m unittest discover -s tests -v`。制包入口为 `scripts/build.py`，发布完整性检查为 `scripts/release.py assemble`。
- 推送 `main` 自动构建七个插件；版本为 `runtime.json` 的版本线加 Actions run number。不要手动修改同名已发布资产。
- 基础二进制和依赖由 `locks/base-runtimes.json` 固定 URL、大小和 SHA-256。更改基础输入前，在对应架构验证原生兼容；依赖许可证必须保留。
- iOS 包只含 Python 文本、证书与许可。解释器、动态库和原生扩展必须继续由主应用签名，禁止把可下载 Mach-O 放入资源包。
- 只有七端制包与平台检查全部成功，才公开 Release。失败时保留草稿，不能把缺包的版本当成完成。
- 主应用构建、App 版本号与本仓库插件版本独立，不运行 Flutter 主应用发版脚本。
