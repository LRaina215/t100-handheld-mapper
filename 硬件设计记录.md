# T100 农机版雷达手持建图装置

[手持扫描与定位底图验收计划](手持扫描与定位底图验收计划.md)记录手机操作、Pi 开机自启动、算法和底图验收。

## 当前采用的 P11 雷达底座 · 2026 年 12 月 7 日

用户确认鳍槽四孔版 P11 可用。后续树莓派手持机头以本版为基准。雷达光窗朝外，底面坐在四个凸台上，偏置插口对准边缘开口。[安装面示意](./雷达鳍槽四孔复核/P11雷达安装面.png) · [SolidWorks 零件](./雷达鳍槽四孔复核/P11_Agras_Fin_Mount_Review.SLDPRT) · [孔位实物对照](./雷达鳍槽四孔复核/四孔复核.html) · [带孔轴的参考 STEP](./雷达鳍槽四孔复核/MID360_Agras_Axis_Overlay.step)

| 项目 | 当前 P11 的建模参数 |
| --- | --- |
| 雷达侧四孔 | 跨鳍 54.40 mm，沿鳍 57.00 mm（名义值）。两侧最外一道鳍槽各有两孔。 |
| 雷达侧长孔 | 每孔长 5.2 mm、宽 3.4 mm，长轴沿鳍槽，两端圆心相距 1.8 mm。 |
| 接口避让 | 实物凸台 26 × 10 mm，底面朝上、接口侧在上时，左距约 25、右距约 13、上距约 4 mm。P11 边缘开口宽 34 mm。 |
| P11 与 P04 | 四个外围圆孔中心距 88 × 36 mm，孔径 3.4 mm。板厚 4.5 mm，承托台高 6.0 mm，雷达底面距 P04 安装面 10.5 mm。 |

跨鳍孔距来自标准 MID-360 模型的槽中线。沿鳍的 57.00 mm 是采用的图纸数值，根据壳长约 65 mm、端边至孔内侧边实测 5.5 mm、孔口直径暂取 3.0 mm 推算。雷达本体的螺纹规格与有效旋入深度尚无实测记录。

## 当前树莓派 5 整机 · 2026 年 12 月 8 日

Windows 总装为 `E:\T100-Pi5-FinR1\T100_HandScanner_Pi5_FinR1.SLDASM`。整机装入已确认的 P11 原件。雷达壳体使用标准版的散热鳍和农机版偏置底插口参考几何，四根橙色参考轴与四个长孔对齐，已排除在物料清单外。光窗、护架及底插凸高为参考外形。预览中选择「雷达固定」可单独隐藏底座或雷达检查孔位。[整机三维预览](./T100-手持建图装置.html) · [SolidWorks 总装与零件](./T100-Pi5-四孔加强版-SolidWorks.zip)

树莓派 5 4 GB 安装在 92 × 62 × 31.5 mm 带风扇铝盒内。P02 托架内尺寸 93.2 × 63.2 mm，挡边厚 4.8 mm，P03 的四个压脚各宽 19 mm，左右两侧有加强筋。USB-C 朝右，USB-A 和网口朝手机，microSD 朝电池。[金属盒托架预览](./Pi5金属盒与托架.webp) · [标准五金清单](./Pi5金属盒版-A1打印/标准螺钉采购与安装.md)

SolidWorks 2024 已重新打开整机，29 个组件实例全部解析，25 种零件，实体干涉为 0。按装配坐标检查了四根雷达安装孔轴、四个承托面及底部接口开口。四段线束的八个端点均通过模型贴合检查。实机紧固深度、线缆弯曲余量与带载状态仍以装配为准。

拓竹 A1 三盘工程的第 1 盘已换成鳍槽定位版。第 2、3 盘沿用原有 G-code，已有可用 P11 时可直接从第 2 盘开始。[PLA Basic 三盘工程](./Pi5金属盒版-A1打印/T100-Pi5原机四孔-A1-PLA-Basic.3mf) · [PETG 三盘工程](./Pi5金属盒版-A1打印/T100-Pi5原机四孔-A1-PETG.3mf) · [P11 单盘](./雷达鳍槽四孔复核/P11-鳍槽四孔-A1-PLA-Basic.3mf) · [切片说明](./Pi5金属盒版-A1打印/切片说明.md)

首次按实测修改底部接口时留下的对照图和工程保存在历史目录。[历史底部接口版本](./Pi5雷达底座-凸台实测版/实测版整机预览.html)

## Jetson 备用版与 T100 四角安装座 · 2026 年 12 月 6 日

首选主机已确认为树莓派 5 4 GB（带金属外壳），备用主机为 NVIDIA 原厂 Jetson Orin Nano Super 8 GB 开发套件（裸板）。两个版本共用一块亚博六芯电池、20° 前倾的 T100 和横置 OPPO Reno Ace。下方 12 月 2 日的树莓派设计记录保留了当时的板型假设，Pi 5 外壳仍需试装。Jetson 的分支供电和安装座见下文。[Jetson 版离线三维预览](T100-Jetson手持建图装置.html)

Windows 总装为 `E:\T100-HandScanner-JetsonSuper8\T100_HandScanner_Jetson_Super8.SLDASM`。同目录的 `T100_FourBolt_Sensor_Mount.SLDASM` 可单独检查雷达安装。J11 底座沿用原机头框架的 88 × 36 mm 接口，便于树莓派版复用。旧树莓派总装保留为原版本。

照片和实物确认雷达近侧与远侧共有四颗对称螺钉。本版在每颗螺钉下方设置支承台、横向长孔和底侧浮动螺母位，雷达底面插头可从中央开口引线。雷达四孔中心距 **58.8 × 57.4 mm** 和 **M3 × 25** 五金均为试配值。先用 A1 打印 `A1-Trial-STL/J11_T100_Direct_Mount_Saddle.stl`，将雷达自然平放比对四孔，检查原螺钉能否穿出、有效啮合以及工具、插头的空间，再确定五金和正式件。原机护笼按照片估形，护笼自身遮挡尚未做光束追迹。

Jetson 外形已经按 NVIDIA P3766 原厂 STEP（P3768-A04 载板和 P3767 模组）更新。预览里的「Jetson」按钮可以独立查看风扇叶轮、带风罩的散热器、两组双层 USB-A、DisplayPort、RJ45、USB-C、DC 圆口和原厂薄底板。机械规格图 4-2 给出的带底板整机尺寸为 **103 × 90.5 × 34.77 mm**，其中 PCB 为 100 × 79 mm。模型使用原厂几何，简化了微小贴片、标签和选配 SSD；HTML 按器件类别配色。原始 STEP 保存在 Windows 工程的 `Engineering/NVIDIA`。[NVIDIA 原厂 STEP 下载](https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_3d_step_model.zip/) · [NVIDIA 实物与接口图](https://docs.nvidia.com/jetson/orin-nano-devkit/user-guide/hardware_layout.html)

J02 托盘以四个支承台托住套件自带的薄底板，侧扣压住底板外缘，前后限位。此版本的安装假设是保留原厂薄底板。桥架进风开口已对准原厂风扇，侧面给接口和线束留空。电池支路分别进入 YB-MVP01（雷达供电）和 Jetson 圆口（5.5 × 2.5 mm）。Jetson 原厂载板输入范围为 9–20 V，电池标签标称 11.1 V、满电 12.6 V、截止 8.1 V。支路留有熔断保护位置；保护额定值、实际端电压和低压关机阈值需在带载测试后确认。[NVIDIA 载板参考设计](https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_carrier_board_reference_design_files_a04_20230320.zip/) · [NVIDIA 开发套件接口](https://docs.nvidia.com/jetson/orin-nano-devkit/user-guide/hardware_layout.html)

SolidWorks 已重新打开总装检查，32 个零件实例的实体干涉为 0，四条线束的八处建模端点间隙为 0 mm。电池本体在模型中的保守视场净距为 48.05 mm（按 −9° 下边界估算）。这些是数字样机检查；实物防脱、散热、线束弯折及手机显示性能仍待试验。

## 单电池版设计基线 · 2026 年 12 月 2 日

首版面向**室内机器人定位底图**。操作者单手持机，一次连续扫描一个场景。T100 农机版雷达（MID360-AGRAS）和内置 IMU 提供几何与运动数据。现场通过手机同步观察逐步拼接的三维环境、当前位置、朝向和轨迹。结束扫描后，手持机在现场直接导出 `map.pcd` 和同一坐标系下的 `trajectory.csv`，同时保留原始点云与 IMU 供检查。机身仅用雷达和内置 IMU 建图，采用手机显示。

| 分系统 | 已确定的要求与首轮实现路线 |
| --- | --- |
| 建图主机 | 优先用现有树莓派（具体板型、内存待确认），运行 ROS 2、SLAM、录包和图形会话。如果真机负载测试不达标，再替换为 Jetson Orin Nano 8GB。主机使用可拆托板。首轮软件验证基线为已适配 T100 的 FAST-LIO，Point-LIO 仅是讨论实时显示时的示例。 |
| 现场显示 | OPPO Reno Ace 横放在握把后上方，与机身连接同一 Wi-Fi 热点。通过 `ros2-web-desktop` 在浏览器里查看主机渲染的 SLAM 原生建图窗口。在工具的虚拟桌面内启动可视化，建图与录包在主机端持续运行，手机失联后应可重连并恢复观察。 |
| 雷达朝向与地图坐标 | T100 光学轴的打样角度取相对竖直向行进方向前倾 **20°**。开机静置，用 IMU 估计竖直方向，将同一调平变换用于手机显示、轨迹和现场导出的 PCD。前倾角和操作者起始握姿是两项独立因素。 |
| 机械与线束 | 按 T100 拆机版底面偏置插口建模。亚博六芯电池横置在握把上方、靠前居中，YB-MVP01 一块板同时为雷达和树莓派供电。四条线束都在机头连接，保留电池拆取、插头拔出、线束固定和散热空间。 |
| 设备分工 | Windows 上的 SolidWorks 工程保存原生装配和结构件，Mac 保存轻量离线 HTML 预览和项目文档。Dell 的 Ubuntu 可用于回放诊断。现有 FPGA 不参与首版建图。 |

以上为设计要求，软件集成、实物通电、整机试扫和打印试装有待完成。[T100 实测及坐标系说明](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver#已知差异和问题) · [ROS 2 远程图形桌面](https://github.com/lizuju/ros2-web-desktop)

20° 前倾用于兼顾前方地面、墙面和上方结构。标准 MID-360 的标称垂直视场为 −7° 至 +52°。机身握直时，按此视场计算，正前方垂直截面覆盖相对水平约 −27° 至 +32°。以光窗离地 1.2 m 为例，最低一束在前方约 2.36 m 处遇到水平地面。T100 社区样机报告的实测范围约 −9° 至 +53°，在相同几何条件下约为 2.16 m。这两项均为几何估算，手腕姿态和实际回波会影响现场覆盖。[Livox MID-360 官方规格](https://www.livoxtech.com/mid-360/specs) · [T100 样机实测](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver#已知差异和问题)

## 12 月 2 日版机头与手机的装拆

行进方向为 −Y，手机在操作者一侧（+Y）。Reno Ace 按裸机 **161 × 75.7 × 8.7 mm** 留位，屏幕平面相对水平面倾斜 **35°**。叉架两端分别以两颗 M3×25 螺栓和锁紧螺母连接机头与手机托，保持固定观看角度。两根背部支撑轨和角部挡唇固定手机，长边中段给侧键留空。取机时卸下右端锁片的两颗 M3×12 塑料成形螺钉，移开锁片，沿手机长边向右（+X）抽出。背部摄像头凸起、钢化膜和保护壳应结合实机复核，本版按裸机装配。

握把顶端以两颗 M4 螺钉固定。装配基准位于机身中线上（X=0、Y=0），可左右各移 5 mm，前后另有向行进方向移 11.5 mm 的安装位。亚博六芯包居中靠前、手机靠后。装上实际电池、主机和手机后再选握把位置。

机头前部的电池横托与 T06 承载台一体打印，底部两根纵筋把载荷传回握把。电池包外形参考 **65 × 55 × 37 mm**，在机身 X/Y/Z 三个方向分别占 65/37/55 mm，底部基准为 (0, −85, 118) mm。两个 8 mm 宽织带环分别在 X=−16、+16 mm 处穿过托板并包住电池。电池线从右侧（+X）引出。可拆 T 接头靠稳压板的半边放在 T07 侧托上，用一条 2.5 mm 宽的可拆扎带固定。朝机头前方（−Y）拔开电池侧半边、松开两条织带，即可向上取包。

## 拓竹 A1 自制结构件

项目自有拓竹 A1（标准机型），标称成型空间为 **256 × 256 × 256 mm**，原配喷嘴 0.4 mm。自制承力件、扣件和托架按 FDM 分件设计，避免为更换电池、主机或手机拆散整台设备。购入的传感器、电池、PCB、手机、五金和线束作为装配参考件。单个打印件的摆放方向及底板边距以 Bambu Studio 的 A1 配置复核。[拓竹 A1 产品规格](https://cdn1.bambulab.com/documentation/quick-start-a75adcb1d5d5e/Quick%20Start%20Guide%20for%20A1.pdf#page=22)

第一次可以先打印 T11 雷达托板和一个 T17 压片，核对 T100 的插口、壳体台阶和压片接触面。随后试配 T06 承载台、电池固定带和手机托，验证六芯包热缩膜余量、实际插拔空间、握把平衡和后摄凸起净空。其余结构按同一版装配清单配齐。使用织带固定电池，打印件清单仅包含机身结构件。

Windows 工程的 `A1-Print` 内有 11 种独立 STL、两份可编辑的 Bambu Studio 3MF、装配说明和切片验证记录。整机共 14 个打印件，其中 T17 雷达压片需要四只。使用 A1、0.4 mm 喷嘴、PETG、0.20 mm 层高切片后，两盘均未报切片警告。实物打印和试装尚未进行。

| 文件（位于 `A1-Print/3MF`） | 单盘零件 | 时间估算 | PETG |
| --- | --- | --- | --- |
| `A1_PETG_01.3mf` | T06 电池承载台、T25 手机托、T02 主机仓、T03 通风盖、T24 叉架、T26 端挡、T01 握把、T17 压片 ×2 | 12 小时 9 分 | 295.39 g |
| `A1_PETG_02.3mf` | T07 稳压板及主机承载架、T04 雷达斜架、T11 雷达托、T17 压片 ×2 | 4 小时 57 分 | 107.87 g |

全套预计 **17 小时 6 分、403.26 g PETG**。承载台 T06 的零件外廓约 99 × 166.8 × 23.5 mm，带电池接头托耳的 T07 外廓约 119 × 104 × 25 mm。试配某一零件时可直接打开独立 STL。

## 手持装置参考项目

| 项目 | 原型和公开资料 | 对本项目的用处 |
| --- | --- | --- |
| JLV-handhold | 标准 MID-360、Jetson Orin DK 和 RealSense D435i 的手持整机。作者公开双侧手柄、独立电池仓与算力仓的 STEP 总装。 | 适合以 Jetson 为机身核心的版本。可直接打开总装，按自有载板、散热器、电池和线缆出口调整安装件。[中文设计说明](https://github.com/GaohaoZhou-ops/JLV-handhold/blob/main/resources/ReadMe-CN.md) · [STEP 总装](https://github.com/GaohaoZhou-ops/JLV-handhold/blob/main/resources/model/0000-shouchijiance_asm.stp) |
| Elevator-LIO | 作者用 MID-360、内置 IMU、工业相机和 Jetson Orin Nano 手持采集，公开实物照片、ROS 2 Humble 算法和 20 段跨楼层实测数据，大多数序列只有点云和 IMU。 | 可在线束制作期间用 Dell 回放其中一段，提前熟悉数据与建图。原始数据为 ROS 1 bag，项目提供 rosbag2 转换脚本。[手持平台](https://github.com/xiaofan4122/Elevator-LIO#数据采集平台) · [数据与转换说明](https://github.com/xiaofan4122/Elevator-LIO/blob/main/DATASET.md) |
| MandEye | 标准 MID-360 与树莓派组成的手持扫描仪。公开 Onshape 源模型、3MF 装配件、物料清单、接线和装配视频。 | 适合参考手柄、电池和现场采集布局。配套 HDMapping 可在 Windows、Linux 和 macOS 离线处理其采集数据。[硬件与材料清单](https://github.com/JanuszBedkowski/mandeye_controller#3d-model) · [装配视频](https://www.youtube.com/watch?v=BXBbuSJMFEo) · [HDMapping](https://github.com/MapsHD/HDMapping) |
| livo-handheld | 标准 MID-360、树莓派 4 和相机。公开 STL、手机连接热点后控制录制的网页、ROS 2 录包工具和实采样例。 | 适合参考无屏操作，尤其是开始、结束录制和取回数据。现有驱动可以提供这类录包流程所需的点云与 IMU 话题。[采集端](https://github.com/RomanStadlhuber/livo-handheld) · [样例数据入口](https://github.com/RomanStadlhuber/livo-handheld/tree/main/mapping) |
| HDU-ASL 手持三维重建设备 | 标准 MID-360、Jetson Nano、工业相机和触摸屏，使用 FAST-LIVO2。公开 SolidWorks 装配与零件、STL，以及相机标定和接线文档。 | 适合以后增加彩色点云或机身显示屏时参考。[项目说明与 CAD](https://github.com/HDU-ASL/Handheld_3D_Reconstruction_Device) |

## 已确定的硬件方案

T100 通过专用引脚定义的 Type-C 形状接口接入百兆以太网和直流供电。选用 R10-6 双面全引脚 Type-C 公头转接板，计划只焊 A 面。数据线复用现有六类高柔工业网线，保留一端原装 RJ45 插头。组装软件和线束期间使用树莓派 4B 的机械与电气接口作参考，具体板型和内存仍待确认。若后续换成 Jetson Orin Nano 8GB，应按实际载板重新确定主机供电和托板。[原项目结构件](https://github.com/RomanStadlhuber/livo-handheld/tree/main/assets) · [树莓派供电说明](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#power-supply)

| 机头部件 | 设计值与来源 |
| --- | --- |
| 亚博六芯 3S2P 电池 | 单电池为雷达与主机共用。满电 12.6 V。布局参照 4400 mAh 样本，包体 **65 × 55 × 37 mm**，样本额定放电 8.8 A。电池标签容量、热缩外形和出线以实物核对。[厂家规格图](https://cdn.shopify.com/s/files/1/0066/9686/1780/files/Transbot_SE_Yahboom_24_2048x2048.jpg?v=1685619630) |
| 亚博 YB-MVP01-V1.0 | 一块板装在可拆 T07 托盘上，PCB 为 **85.1 × 56 × 1.6 mm**，含开关外形约 **85.1 × 61.45 × 18.1 mm**。黄色 VADJ 和红色 5V-OUT 分属两路独立降压输出，共用输入电池。厂家给出的单路最大负载为 5 A，三路同时工作时每路最大 4.5 A。[厂家机械图](https://img.alicdn.com/imgextra/i3/143813255/O1CN016iQZdu1ZuqKliOFVx_!!143813255.jpg) · [三路输出说明](https://cdn.shopify.com/s/files/1/0066/9686/1780/files/voltage_regulator_module_pc_3_2.jpg?v=1795420797) |

| 线束 | 安装路径 |
| --- | --- |
| T19 整机电源输入 | 亚博六芯电池从机头右侧经可拆插头接入 YB-MVP01 的直流输入。 |
| T20 雷达电源 | 黄色 VADJ 调为 11.0 V，经独立线束接 R10-6 的电源焊盘。 |
| T23 树莓派电源 | 红色固定 5 V 排针经短低阻电源线接树莓派 USB-C。板端模型预留 2×2 低背配对插头，两针并接 5 V，两针并接 GND；线材、接头及 USB-C 供电端按 Pi 4B 的 3 A 需求选配。带载时在树莓派端检查压降。 |
| T21 雷达以太网 | 树莓派 RJ45 经工业网线接 R10-6，网线和雷达电源在底插转接板处汇合。 |

按仓库协议图，RJ45 的 1、2、3、6 脚分别对应雷达母座 A10、A11、A2、A3，电源正极对应 A6/A7，负极对应 A1/A12。R10-6 的 VCC 焊盘留空，SGND、屏蔽层和外部授时线首版均留空。上电前用万用表核对触点、端子极性、线芯对应和有无短接。作者测得雷达在 11 V 时约耗 0.345 A（3.8 W），本机启动峰值电流和允许输入电压范围仍待测。[作者接线与供电实测](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/blob/HEAD/docs/protocol.zh-CN.md)

### 续航估算与带载验证

以满电的六芯 4400 mAh 参考包、室温、转换效率假设 85%–90% 为例，按约 10–12 W 的树莓派与雷达总输出负载，预计电池带载端保持在 11.0 V 以上约 **1.5–2.25 小时**。按 Pi 4B 的 3 A 供电预算加雷达、两路合计约 19 W 持续输出时，估算降为 **50–70 分钟**。区间取自同容量可比电芯在每芯约 0.5–1 A 时的放电曲线，电池老化和实际平均负载会改变结果。首轮现场扫描按约 90 分钟规划。[树莓派 4B 负载测试](https://www.raspberrypi.com/news/thermal-testing-raspberry-pi-4/) · [22F 电芯测试](https://lygte-info.dk/review/batteries2012/Samsung%20ICR18650-22F%202200mAh%20%28Green%29%20UK.html) · [22P 电芯测试](https://lygte-info.dk/review/batteries2012/Samsung%20ICR18650-22P%202200mAh%20%28Blue%29%20UK.html)

亚博板采用降压电路，雷达端维持 11.0 V 需要一定输入余量，实际稳压时间可能短于上述电池端估算。整机首次建图时，同时运行 SLAM、录包及手机远程显示，分时记录电池端带载电压和电流、雷达插头端电压、树莓派 USB-C 端电压及欠压标志。以首次失去稳压、丢包或主机欠压的实测情况确定本机的收图时间，预留保存 PCD 和正常关机的时间。[亚博板说明](https://www.yahboom.store/products/asrm) · [MP2491C 数据表](https://www.monolithicpower.com/en/documentview/productdocument/index/version/2/document_type/Datasheet/lang/en/sku/MP2491C/document_id/4656/)

雷达外壳和偏置插座按 T100 拆机模组照片重建，光学窗参照 T100 整机公开三维展示的轮廓。现版壳底约 67 × 69 mm。取壳底中心为原点、靠接口的一边为 +Y，插座中心估为 X +3、Y +23.5 mm，凸出壳底约 4.6 mm。建模用的估算坐标应在实物上复测，尤其是接口到相邻两边的距离、凸座高度和压片接触台阶高度。[T100 模组实拍](https://terra-xplore.com/products/lidar-module-overseas-t100-bc-ag-ss001166) · [第二组底面照片](https://aresacres.com/products/dji-agras-t100-oem-lidar-module-usa-version) · [T100 整机三维展示](https://shop.skyflow.ca/industries/agriculture/parts/agras-t100)

## 驱动与建图

手机经机身热点连接 `ros2-web-desktop` 的浏览器桌面，查看 SLAM 项目自己的显示配置。主机侧 ROS 2 录包保存雷达原始点云和 IMU，现场导出所需的已配准点云、里程计也须同步保留。完成扫描后关闭本次录包并在主机上生成 PCD 与轨迹。[显示工具原帖](https://bbs.robomaster.com/article/1884006?source=1) · [局域网访问说明](https://github.com/lizuju/ros2-web-desktop#直接局域网访问) · [导出脚本的输入与输出](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/blob/main/scripts/bag_to_pcd.py)

首版采用已审阅的社区驱动，直接解析雷达 UDP 数据，无需 Livox SDK2。按作者配置，雷达地址为 `192.168.1.10`，采集主机的雷达网口使用 `192.168.1.20/24`，点云和 IMU 分别发往主机 UDP 端口 `60001` 和 `60003`。ROS 2 节点通过 `/livox/lidar` 发布带逐点时间偏移的点云，通过 `/livox/imu` 发布惯性数据，另提供 `/livox/points` 供 RViz2 查看。点云与内置 IMU 共用雷达时钟，驱动用同一偏移将两者转换到主机时间，首版据此开展单雷达建图。仓库已提供 FAST-LIO 配置，其雷达与 IMU 外参仍需在本机验证。[驱动与 ROS 2 说明](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver)

AkiyamaYukina 的仓库是 T100 雷达驱动项目，附带 FAST-LIO 集成和手持测试记录。作者用手持行走采集的楼梯间数据调试过 FAST-LIO，并在 Jetson Orin Nano 实机上记录过约 10 Hz 点云、200 Hz IMU 和 9.3 Hz 里程计。仓库有无 RViz 的运行入口，也有从建图录包导出 `map.pcd` 和 `trajectory.csv` 的脚本。上述数字来自作者样机。[实测记录](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver#验证情况) · [地图与轨迹导出](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/blob/main/scripts/bag_to_pcd.py)

## 12 月 2 日旧版的建模与检查记录

当时的 Windows 单电池版工程位于 `E:\T100-HandScanner-SingleBattery`，也可以从“文档”中的 `T100-HandScanner-SingleBattery` 打开同一份文件。整机装配文件为 `T100_HandScanner_SingleBattery.SLDASM`，独立雷达模型为 `T100_LiDAR_PhotoReconstruction_SB.SLDASM`。旧版 HTML 随该 Windows 工程保留。

本版有 **23 个原生零件文件、2 个装配文件**。SolidWorks 重新打开整机后共解析出 27 个零件实例，实体干涉为 **0**。装上裸机手机时，整机外廓约为 **宽 169.3 × 前后 262.2 × 高 285.3 mm**。电池和握把都位于横向中线。电池前置增加了前后长度，实际手持平衡需在电池和手机就位后选定握把档位。

| 复核项目 | 单电池版结果 |
| --- | --- |
| 配电和导线 | 总装只有一块亚博六芯电池和一块 YB-MVP01。四条线束的八个端点在对应部件上均测得零间距。黄色可调排针上的两个针位、红色固定 5 V 排针上的四个针位均与模型插头对齐。 |
| 固定 5 V 线 | 亚博板到树莓派的线身中心线约 **79.5 mm**，与邻近主机仓支柱的几何净距至少 **2.25 mm**。电池输入线身中心线约 **223.8 mm**。这两个长度用于核对走线路径，实际下料另加端接和拆装余量。 |
| 换电与拆装 | 电池包中心为 (0, −85, 145.5) mm。断开并移开电池输入线、解开两根织带后，65 × 37 × 55 mm 的整个电池外包络可向上连续移出 **120 mm**，其余零件和线束均未侵入。该结果只涵盖包体，实物引线和热缩膜须试配。 |
| 前置电池与扫描视场 | 以重新打开的总装为依据，计入 20° 前倾，并将整个光窗包围盒作为可能的出光位置。按 T100 样机的 −9° 下边界计算，电池本体至少低于扫描边界 **26 mm**，最接近边界的电池织带仍有 **25 mm（9.8°）** 余量，前托与电池输入线也在视场以下。毫米值按扫描边界的法向距离计算。实物织带余尾、线束拱起和手部需在试装时检查。详见 Windows 的 `Engineering\QA\battery-visibility-qa.json`。[T100 样机实测](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver#已知差异和问题) |
| 雷达与手机 | 雷达前倾实测 **20.00°**，松开线束后的 R10-6 裸头可沿插口轴向退出约 **29.8 mm** 才接触支架。手机支架六个横向螺钉孔已复核对齐。拆右端锁片后，裸机可向右连续抽出 **180 mm**。屏幕仰角实测 **35.00°**。手机及支架距所参考 T100 样机扫描下边界的保守角度余量约 **33.7°**，手部遮挡须现场检查。 |

检查依据和数据保存在 Windows 工程的 `Engineering\QA`。

截至 2026 年 12 月 2 日，已购入雷达、审阅驱动并确定线束方案，转接板到货检查、焊接、上电和收包均待完成。下一步是核对转接板和网线导通关系，完成线束后限流上电，先保留雷达默认扫描配置，确认采集主机能持续收到点云和 IMU 两路数据。

基础通信通过后，再静置雷达观察平墙或天花板有无重影，并比较启用全周扫描前后的方位覆盖。仓库作者在少量样机上观察到开机默认约有 65° 方位缺口，运行时可恢复 360° 扫描，重启后需重新设置。作者还在其中一台设备上观察到重影。这些现象均待本机复核。完成单机检查后，用 FAST-LIO 验证手持行走时的轨迹和地图，并用另一次采集验证在所导出底图上的定位。[作者的实机观测](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver#已知差异和问题)
