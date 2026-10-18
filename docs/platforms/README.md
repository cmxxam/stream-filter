# 平台实现与公共边界

业务链路、会议存储、API、CPU/ONNX 识别和普通网页由各平台共用。原生调用通过 `src/stream_filter/platforms/` 隔离。

| 内容 | 公共入口 | macOS | Windows |
|---|---|---|---|
| 系统声音 | `platforms/base.py`、`factory.py` | `platforms/macos/audio.py`，应用或麦克风 | `platforms/windows/audio.py`，默认或指定 WASAPI 输出混音 |
| Apple 识别 | 公共 ASR 按选定后端调用 | `platforms/macos/whisper.py`、`qwen3.py` | 不加载原生 MLX |
| 网页原生消息 | `server/static/platforms/bridge.js` | `macos/bridge.js`，保持现有消息名与负载 | 普通浏览器回退，原生壳待开发 |
| 原生桌面与构建 | 公共 `scripts/desktop_runtime.py` | `desktop/macos/`、`scripts/macos/` | 原生壳/打包待开发 |

系统音频统一输出 16kHz 单声道 PCM16 little-endian。源遵守 `start()`、异步迭代 `chunks()`、`request_stop()`、异步 `close()`；停止期间的排空和错误继续由实际实现及公共录音链路负责。

平台差异配置按需放 `config/platform/<平台>.yaml`，没有差异不复制默认配置。依赖由同一 `pyproject.toml` 按平台条件声明。手机资源在 `server/static/mobile/`，不归为某个电脑平台私有。

Windows 开发模型目录、fake-IP 代理兼容及写入预检查由 `platforms/windows/models.py` 实现，并由 `scripts/windows/serve.py` 显式注入公共服务。公共下载器默认保持原有严格地址校验，不执行新增写入预检查。Mac 默认 `/api/data-roots.models` 保持原用户模型容器目录；新增 `/api/models.download_directory` 单独展示实际下载位置。公共文件改动需说明两端影响，不以“未修改 Mac 私有文件”代替兼容验证。

Mac 使用与构建见 [macOS 桌面说明](macos/desktop-app.md)，Windows 见 [Windows 入口](windows/README.md)。接口仍以 [API](../api.md) 为准，任务状态仍以 [开发计划](../development-plan.md) 为准。

迁移相关检查：`python -m pytest tests/platforms tests/test_response_policy.py -q`；网页桥协议使用 Node 内置测试：`node tests/platforms/test_native_bridge.mjs`。替身测试只核对消息及分派合同，Mac 真实采集、窗口交互和构建仍需在 Mac 验证。
