"""核心离线测试。任何测试模块导入 app 之前，先把数据目录换成临时文件夹。"""
from testkit import sandbox

_TMP = sandbox()
