# 头控鼠标
Windows 桌面应用。利用普通摄像头采集面部动作，使用 MediaPipe Face Landmarker 估计头姿与表情。

这是汪汪队的 Python 课程设计。基于实验报告采用的本地版本 `3c6bab1`，补充了 Windows 中文路径兼容处理和离线实验复现脚本。

## 启动
用 Git 克隆本仓库，或通过 **Code → Download ZIP** 下载并完整解压到可写目录。在包含本文件的目录中打开 PowerShell，使用 Windows 和 Python 3.13。首次安装依赖需要联网。模型已随包提供。
~~~powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools\smoke_test.py
.\.venv\Scripts\pythonw.exe tools\desktop_main.pyw
~~~
如需实际控制鼠标，请允许桌面应用访问摄像头。只运行离线实验时无需打开摄像头。

## 试用
从“使用教学”进入“头部移动”，再练习“速度切换”和“单击与双击”。日常操作中，张嘴时观察光标旁的提示，按需要在一圈、两圈或三圈后松嘴。微笑可切换移动速度，收圆双唇可触发右键。关闭摄像头预览即可停止控制。
操作细节见[使用说明](docs/USER_GUIDE.md)。

## 目录与验证
- app/vision、app/control、app/ui 分别处理视觉输入、鼠标控制和界面。
- tools/desktop_main.pyw 为主界面入口，tools/head_demo.py 为头控主流程。
- tests 下有 8 个测试文件，使用以下命令依次运行。
~~~powershell
Get-ChildItem tests\test_*.py | ForEach-Object {
    & .\.venv\Scripts\python.exe -B $_.FullName
    if ($LASTEXITCODE -ne 0) { throw $_.Name }
}
~~~
- 运行下列命令复现实验报告中三档水平位移、拖拽事件回放、张嘴时长和缺帧实验。输出在 experiments/labdata.json 中。时间边界实验按整数毫秒对照预期事件，独立于上面的 157 项测试。
~~~powershell
.\.venv\Scripts\python.exe -B experiments\reproduce.py
~~~

## 模型与实验数据

`models/` 下的三个预训练模型来自 Google MediaPipe，下载地址见 [download_models.py](tools/download_models.py)。头控功能只使用人脸模型，模型检查脚本还会检查手部和姿态模型。

离线实验使用模拟输入，不需要摄像头或真人测试记录。实机记录不随仓库发布。
