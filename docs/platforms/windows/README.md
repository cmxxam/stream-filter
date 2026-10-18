# Windows 开发入口

主开发目录为仓库根。Python 版本遵守 `pyproject.toml`。当前已完成平台源码归类；系统音频 WASAPI 接入、手机页面及真实质量验收按开发计划继续推进。

本机新版环境在 `env/windows-031/`，旧 `.venv` 不覆盖。安装项目声明的依赖后，在仓库根执行：

```powershell
& '.\env\windows-031\Scripts\python.exe' scripts/windows/serve.py
```

入口仅监听 `127.0.0.1:8301`，会议与录音写到本地 `.local/platforms/windows/data/`，不扫描或恢复原用户会议。它不改变 ASR 模型、性能参数或在线服务供应商。局域网与手机联调另按实际范围开启。

默认实时 Qwen3 权重缺失时不得擅自换模型。服务启动成功不能代替音频推理、准确率或延迟验收。

Windows 开发入口默认把新模型下载到仓库的 `models/`，继续识别已有模型。
可在启动时指定其他目录（目录下直接使用 `asr/`、`fp16/` 等子目录）：

```powershell
& '.\env\windows-031\Scripts\python.exe' scripts/windows/serve.py --models-dir 'D:\StreamFilterModels'
```

也可以在 `config/platform/windows.yaml` 设置 `models_directory`；命令行参数优先。
网页模型管理显示实际下载位置，目前没有网页文件夹选择器。更换目录后需重启服务，已有权重不会自动搬移，仍会查找原用户模型目录和仓库模型。
Windows 入口显式注入下载策略，下载前会检查目录可写性，失败时显示具体目录；不会修改目录权限或自动改用其他位置。Mac 默认入口不启用本项预检查，保持原下载规则。

若使用 FlClash/mihomo 等代理的 fake-IP 模式，GitHub 可能解析到 `198.18.0.0/16`。
Windows 私有下载策略使内置固定 HTTPS 模型下载链接兼容该地址段，保留 HTTPS 证书校验；不放行其他私网地址，也不对用户输入的网址开放此例外。Mac 默认入口不启用该例外。不需要为下载修改系统代理设置。

CAM++ 是可选的句级说话人标注模型，用于给同一场会议中的声音分配说话人编号，不识别姓名、不替代语音转写。当前实现仅在服务启动时加载，因此首次下载后需要重启服务；短句和多人重叠发言的标注准确性仍需实测。

接入责任见 [Windows 接入说明](integration.md)，平台验证状态见 [验收摘要](verification.md)。
