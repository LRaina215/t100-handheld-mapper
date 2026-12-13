T100 地图工作台  /  Windows x64 便携版

将 ZIP 全部解压到本机，双击 Start.cmd。在工作台打开后，选择树莓派导出的扫描 ZIP，无需预先解压扫描数据。程序只使用本机浏览器和本地服务，不需要安装 Python 或 ROS。

编辑后点击「导出地图」，浏览器将下载结果。请保留原扫描包，以便重新建图。退出前先保存编辑结果，再关闭工作台标签页和启动窗口。

运行时随附的许可文件
  Python 3.14.11            runtime\LICENSE.txt
  NumPy 2.5.5 及其依赖      runtime\Lib\site-packages\numpy-2.5.5.dist-info\licenses\
  PyYAML 6.0.4             runtime\Lib\site-packages\pyyaml-6.0.4.dist-info\licenses\LICENSE
  Lucide 图标              desktop\web\LUCIDE-LICENSE.txt

运行时使用 Python 官方 Windows embeddable package，调整了 python314._pth 以载入本地依赖和工作台源码。NumPy 和 PyYAML 来自 PyPI 的 Windows x64 二进制发行包。
