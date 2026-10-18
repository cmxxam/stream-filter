# Windows 开发入口

主开发目录为仓库根。Python 版本遵守 `pyproject.toml`。当前已完成平台源码归类；系统音频 WASAPI 接入、手机页面及真实质量验收按开发计划继续推进。

本机新版环境在 `env/windows-031/`，旧 `.venv` 不覆盖。安装项目声明的依赖后，在仓库根执行：

```powershell
& '.\env\windows-031\Scripts\python.exe' scripts/windows/serve.py
```

入口仅监听 `127.0.0.1:8301`，会议与录音写到本地 `.local/platforms/windows/data/`，不扫描或恢复原用户会议。它不改变 ASR 模型、性能参数或在线服务供应商。局域网与手机联调另按实际范围开启。

默认实时 Qwen3 权重缺失时不得擅自换模型。服务启动成功不能代替音频推理、准确率或延迟验收。

接入责任见 [Windows 接入说明](integration.md)，平台验证状态见 [验收摘要](verification.md)。
