# Windows 接入说明

Windows 源目标位置为 `src/stream_filter/platforms/windows/audio.py`，尚未实现。当前迁移只统一公共合同和平台分派，不复制旧分支服务路由。

`AudioSource` 定义在 `platforms/base.py`，公共错误为 `CaptureError` 与 `CaptureInterrupted`。公共调用通过 `platforms/factory.py`；Mac 代码已经迁到 `platforms/macos/`。

后续 Windows 交付需明确设备枚举、默认/指定输出、构造参数、开始确认、转换为 16kHz 单声道 PCM16、停止排空和设备释放。WASAPI 输出设备混音与 Mac 指定应用捕获的能力分别展示。

服务字段和权限以正式 API 为准；Windows 设备选择接入、依赖平台条件及配置差异需要单列。手机页面是跨平台客户端，后续复用现有配对、全文和历史 API。
