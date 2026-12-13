# Android 预览客户端

安装与操作见[部署指南](../docs/部署.md)和[实扫说明](../pi/使用说明.md)。客户端只改变画面显示，点云密度、配色和隐藏顶部都不会修改扫描 ZIP。

## 构建与测试

在仓库根目录运行以下命令。构建脚本需要 JDK、Android SDK、`ANDROID_HOME` 和 `JAVA_HOME`，默认使用平台 36.1 与构建工具 36.1.0。另一个签名密钥构建的 APK 无法覆盖已安装的版本。

```sh
bash android/build.sh
# 产物位于 android/build/T100-Scan.apk

src=android/app/src/main/java/dev/t100/scan
mkdir -p android/build/tests
javac -d android/build/tests "$src/TravelHeading.java" "$src/GridFrontiers.java" \
  "$src/PreviewVoxels.java" android/test/PreviewTest.java
java -ea -cp android/build/tests dev.t100.scan.PreviewTest

# 预览服务的协议测试仅依赖 Python 和 NumPy
PYTHONPATH=pi python3 -m unittest test_preview test_saved_view
```

## 0.25 预览协议

- 实时连接 `31881/TCP` 时，新客户端立即发送 `T1I1`。服务端等待 350 毫秒，未收到协商信号时继续使用旧版 XYZ 流。各消息头为小端 `<4sII`，含标识 `T1M1`、消息类型和数量。
- 旧消息 1 至 4 分别为重置、XYZ 点集、位姿和心跳。数量为零的 XYZ 消息标志初始快照结束。新增消息 5 传输 XYZI 点集，每点四个小端 float32，强度缺失时记为 NaN。新增消息 6 无正文，数量字段表示实时预览的体素边长，单位为厘米。
- 新版预览桥从 5 cm 开始，超过 120 万点时增大体素并重发快照。旧协议独立保留 10 cm、30 万点的初始设置。手机端切换到 10 cm 仅显示各体素的首个点，切回 5 cm 无需重新传输。地图本身已有的细节上限取决于数据源。
- 读取成图时，客户端向 `GET /view/<扫描编号>` 发送请求头 `X-T100-Preview: xyzi`。支持该协议的服务返回 `T1S2` 与 XYZI。旧版仍用 `T1S1` 与 XYZ。两种响应都对点和轨迹的字节串校验 SHA-256。手机未收到有效强度时会禁用该着色选项。
