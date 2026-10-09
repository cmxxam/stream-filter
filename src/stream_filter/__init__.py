import os

# 在任何推理模块导入前关闭遥测，避免本地处理期间创建外发线程。
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

__version__ = "0.2.0"
