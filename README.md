# AIBOX Python runtime

AIBOX 按需下载的 Python 插件源码、制包与发布仓库。与 Flutter 主应用分别维护；**修改 Python 代码并推送 `main`，GitHub Actions 自动测试、构建七个插件包，全部成功后发布新版本。**

主应用根据系统与进程架构下载插件，核对大小和 SHA-256，安装到私有目录并在本机运行。Android 无需安装第二个 App，Windows 和 Linux 无需系统 Python。iOS 下载纯 Python 资源，解释器与原生扩展由主应用签名提供。

## 修改 Python 实现

常规改动集中在 [python/worker.py](python/worker.py)：Spider 基类、依赖自检、首页/分类/搜索/详情/播放分发和常驻工作进程协议。该文件随每个平台 ZIP 发布，兼容的 AIBOX 主应用使用下载包中的代码。

```powershell
python -m unittest discover -s tests -v
git add python tests
git commit -m "fix: improve Python spider compatibility"
git push origin main
```

推送后查看仓库的 **Actions → Build and release Python plugins**。每次主分支工作流使用 `1.0.<run number>`，如 `v1.0.1`；版本、资产和清单均记录确切源码提交。无需手动打 tag。手动执行 `workflow_dispatch` 也会生成新版本，重新运行同一次 workflow 沿用原版本。

客户端重新开启 Python 时检查最新兼容版本；断网或最新清单不可用时继续使用本机已安装版本。后台搜索和源目录刷新不会下载插件。

## 发布内容

| 目标 | 文件 | CPython | 检查 |
| --- | --- | --- | --- |
| Android ARM64 | `aibox-python-android-arm64-v8a.zip` | 3.10.15 | ELF 架构、字节码和固定输入摘要 |
| Android ARMv7 | `aibox-python-android-armeabi-v7a.zip` | 3.10.15 | ELF 架构、字节码和固定输入摘要 |
| Android x86_64 | `aibox-python-android-x86_64.zip` | 3.10.15 | ELF 架构、字节码和固定输入摘要 |
| Windows x64 | `aibox-python-windows-x64.zip` | 3.10.11 | 包内解释器执行自检与 Spider |
| Linux x64 | `aibox-python-linux-x64.zip` | 3.10.22 | x64 Linux 实际执行 |
| Linux ARM64 | `aibox-python-linux-arm64.zip` | 3.10.22 | ARM64 Linux 实际执行 |
| iOS 通用资源 | `aibox-python-ios-universal.zip` | 宿主 3.10.20 | 纯资源、证书、依赖和源协议 |

Release 同时提供四个平台清单、`python-plugin-manifest.json` 与 `SHA256SUMS.txt`。固定入口为：

```text
https://github.com/yunwuee/AIBOX-python-runtime/releases/latest/download/python-plugin-manifest.json
```

清单内的各包 URL 都指向具体不可变的 `v1.0.N` Release，不使用会漂移的包地址。安装兼容性由 `runtimeApi: 1`、解释器版本及 ABI 决定。iOS 的完整 App 链接、签名和真机验收由主应用工程完成，本仓库不会发布 IPA。

## 本机制包

开发工具使用 Python 3.10 或更新版本；不会依赖当前目录之外的 AIBOX 工程。使用当前 checkout 的 Git SHA，指定本地插件版本：

```powershell
python scripts/build.py --target windows-x64 --version 1.0.0
python scripts/smoke.py --target windows-x64 --input dist/windows-x64
```

可选目标为上表七项的 `android-arm64-v8a`、`android-armeabi-v7a`、`android-x86_64`、`windows-x64`、`linux-x64`、`linux-arm64`、`ios-universal`。`--cache` 默认为 `.cache`，缓存读取也核对大小与摘要。`--offline` 要求所有固定输入已缓存。桌面冒烟检查必须在匹配的操作系统和架构执行。

## 固定原生输入

[locks/base-runtimes.json](locks/base-runtimes.json) 记录已验证的基础运行库 ZIP，它们存放在本仓库 `runtime-inputs-v1` 预发布版本，不访问 Flutter 私有仓库。基础输入继承 CPython、Chaquopy、python-build-standalone、requests、PyCryptodome、lxml 等上游许可证；原始依赖和下载摘要位于 `locks/upstream-*.json`。

每次构建先验证固定基础 ZIP，再加入当前 checkout 的 worker、API 和提交信息，并重新生成可安装插件。常规 Python 修复不重复编译解释器。需要更换解释器或原生依赖时，先重新验证各目标基础包，更新输入锁，再推送构建。构建脚本拒绝路径越界、链接、重复文件、错误架构、混入二进制的 iOS 资源及不完整发布。

不在本仓库放入个人影视/小说/漫画源。Release ZIP 中的 `worker.py` 是公共运行适配层，用户导入的 `.py` 文件由主应用另行管理。

## 许可证

本仓库原创代码使用 [MIT](LICENSE)。Release 中第三方组件采用各自许可证，随包保留，不因本仓库许可证而变更。
