# Windows 接入说明

Windows 源位于 `src/stream_filter/platforms/windows/audio.py`，复用旧 Windows 分支的采集和转换逻辑，适配当前公共异步合同；不复制旧分支服务路由。

`AudioSource` 定义在 `platforms/base.py`，公共错误为 `CaptureError` 与 `CaptureInterrupted`。公共调用通过 `platforms/factory.py`；Mac 代码已经迁到 `platforms/macos/`。

支持只读设备枚举、默认/指定输出、开始确认、转换为 16kHz 单声道 PCM16、停止排空和设备释放。原生库延迟导入；PyAudioWPatch 与显式 soxr 依赖仅在 Windows 声明。PortAudio 初始化/释放以 Windows 私有锁串行保护，避免多个列表请求同时进入原生初始化。WASAPI 输出设备混音与 Mac 指定应用捕获的能力分别展示；不提供 Windows 单应用或原生麦克风采集。

API 使用 source=system 与独立 device_index 字段，见 [API](../../api.md)。省略索引在请求时解析默认设备；此次会话固定实际索引和设备名，设备失效报错，不静默改选。默认/指定请求、暂停续录和切换来源均由原公共录音链路处理。Mac 的应用 pid、麦克风以及原生实现保持原合同。

服务字段和权限以正式 API 为准；Windows 设备选择接入、依赖平台条件及配置差异需要单列。手机页面是跨平台客户端，后续复用现有配对、全文和历史 API。
