T100 地图工作台 1.0.1    Windows x64 便携版

完整解压 ZIP，双击 Start.cmd，在浏览器中打开树莓派导出的扫描 ZIP。程序在本机运行，内置 Python 和离线建图所需的库，无需安装 ROS。

保留含录包的原始 ZIP，才能重新选择重建算法。编辑完成后点击「导出地图」，保存浏览器下载的结果，再关闭标签页和启动窗口。

依赖与许可

  Python 3.12.10                         runtime\LICENSE.txt
  OctoMap、dynamicEDT3D 和 MSVC 运行库   runtime\licenses\
  Lucide 图标                            desktop\web\LUCIDE-LICENSE.txt

其他依赖在 runtime\Lib\site-packages\ 下。各包的许可随对应的 .dist-info 目录保留，其中包括

  NumPy 1.26.4       numpy-1.26.4.dist-info\LICENSE.txt
  SciPy 1.15.3       scipy-1.15.3.dist-info\LICENSE.txt
  PyYAML 6.0.4       pyyaml-6.0.4.dist-info\licenses\LICENSE
  PyOctoMap 2.0.0    pyoctomap-2.0.0.dist-info\licenses\LICENSE
  rosbags 0.11.11    rosbags-0.11.11.dist-info\licenses\LICENSE.txt
  KISS-ICP 1.3.0     kiss_icp-1.3.0.dist-info\licenses\LICENSE

runtime\windows-x64.lock 列出构建所用的下载地址和 SHA-256。基于 Python 官方 Windows 嵌入式发行包，调整 python312._pth 以载入本地依赖和工作台源码，并在程序目录放置配套的 Visual C++ 运行库。
