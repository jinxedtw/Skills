# check 的部署实现

测试包只选 Debug，正式包只选 Release。两者共用服务器上同一套正式配置、签名配置和原包名。禁止为测试包修改 applicationId、添加包名后缀、切换测试配置或从本机复制配置和签名文件。构建前核对变体，交付前验证实际包名与服务器正式包名一致。若工程默认会切换配置或包名，停止并说明冲突。

## check 模拟器准备

本地运行 python3 scripts/registry.py check ExampleApp 读取目标和容器参数，替换为本次项目。验证连接后用 [preview.sh](scripts/preview.sh) 的 inspect 模式检查已有容器，按下文恢复或部署。设置核实过的 WEB_BIND、WEB_PORT、WEB_CONTAINER、ANDROID_CONTAINER 和 ADB_SERIAL，运行 bash preview.sh 验证本地就绪。正常流程用 check --isolated，只有用户明确要求可见标签页才加 --interactive 并按 check.md 操作。

新部署使用 [Android 16 默认配置](emulator.md)，原 Android 11 流程仅作旧环境恢复参考。

## 已核实的原脚本

旧版部署流程（仅作恢复参考）：

1. 缺少 Docker 时添加 Docker 官方 Ubuntu APT 源并安装 Docker。
2. 创建 `/home/ubuntu/apk`，运行 `scavin/ws-scrcpy`，挂载 `/apk`，发布网页 8000。
3. 安装 `linux-modules-extra-$(uname -r)`，加载 `binder_linux`。
4. 特权运行 `redroid/redroid:11.0.0-latest`，容器名 `redroid11`，挂载 root 家目录的 `data11` 到 `/data`，发布 5555。
5. 从 ws-scrcpy 内 adb 连接 Redroid，执行 `adb root` 后重连，输出公网 IP 的 8000 页面。

本技能用 [deploy-review.sh](scripts/deploy-review.sh) 复刻部署，不执行在线入口脚本。脚本适用于新部署或符合其严格预检参数的容器；旧容器端口映射不同或 Redroid 网卡异常时，按下文恢复流程处理，不为满足脚本预检删除重建容器。每次 check 都要验证并交付公网 URL；网页先落实认证或访问来源限制，再开放相应绑定。SSH 隧道只作排查用途，不替代公网交付。

## 拉取代码的时机

检查/恢复模拟器及输出公网地址时不拉代码。页面和设备验证通过后，先给出公网地址并询问正式包/测试包；用户确定需要打包或安装后，才在构建前拉取。未初始化项目仍遵循统一 init 前置规则。

构建前读取项目 AGENTS.md/说明，核对工作树、分支、上游和 origin，再执行 `git pull --ff-only`。保留线上配置及未跟踪文件；拉取受阻时停止构建，不 reset/clean/stash 或自动覆盖，已有公网预览仍可交付。记录实际提交号和拉取时间，按 [jobs.md](jobs.md) 核实本轮同一构建上游与本地均未变时复用，避免重复操作。

## 部署前检查及依赖

- 在实际 Ubuntu 服务器以 root 执行，读取项目记录的容器和端口等覆盖参数；不要把本地开发机当部署目标。
- 检查 `docker info`、`docker ps -a`、`ss -ltnp`、磁盘、架构和 binder。镜像架构不支持当前服务器时报告，不猜其它镜像替换。
- 已有容器优先检查实际镜像、端口和挂载后复用。旧脚本的 Redroid 数据通常是 `/path/to/existing-data`；复用时设置 `DATA_DIR` 为实际目录，不迁移/清空。已有公网 ADB 映射不能通过不重启方式修改，先准备具体限制规则或迁移方案并报告影响，不删除容器重建。
- Docker 缺失：本次 `check` 已授权安装所需环境，按 Docker 官方 Ubuntu 安装说明准备软件源，再安装 `docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin`。执行前核实实际发行版是否仍受软件源支持；不移除服务器已有容器运行时，不盲目替换系统包。下载官方安装说明/源定义必须核实，不能执行未知安装脚本。
- binder 缺失：先 `modprobe binder_linux devices=binder,hwbinder,vndbinder`。若当前内核对应的模块包存在且尚未安装，可安装匹配 `uname -r` 的 `linux-modules-extra`；无匹配包或需要切换内核/重启时报告阻碍，保留现场，不自动重启。
- 缺少 curl/iproute2/coreutils 等脚本所需工具时安装实际缺少的包，不整体升级服务器。

## 执行

将技能内脚本上传到服务器的私密临时目录，记录本轮文件校验和，阅读后执行。下例需替换确认的 SSH 目标；不包含登录凭据：

```bash
PUBLIC_HOST=192.0.2.1 bash /path/to/deploy-review.sh
```

可覆盖：`WEB_PORT`（8000）、`ADB_PORT`（5556）、`WEB_BIND`（127.0.0.1）、`WEB_CONTAINER`（ws-scrcpy）、`ANDROID_CONTAINER`（redroid16）、`REVIEW_NETWORK`（remote-review）、`APK_DIR`（/home/ubuntu/apk）、`DATA_DIR`（/var/lib/remote-server/redroid16）、`WEB_IMAGE`、`ANDROID_IMAGE`。

明确配置认证代理或允许来源限制后，才设置 `WEB_BIND=0.0.0.0 PUBLIC_ACCESS_CONFIGURED=yes`。此标志是执行者对已验证配置的声明，不会自动添加认证或配置防火墙。Docker 端口发布的限制应在实际生效的云安全组或 DOCKER-USER 等路径验证，不仅检查 UFW 文本规则。保留 SSH 通路，不清空现有规则。

如使用隧道，在访问端保持连接：

```bash
ssh -N -L 8000:127.0.0.1:8000 ubuntu@192.0.2.1
```

该隧道仅用于排查。每次 check 面向用户的交付地址必须是实际公网 URL（示例 `http://192.0.2.1:8000/`），端口来自实际映射，不照抄示例；不能只给回环地址。公网尚不可达时标明目标地址未通过验证及具体阻碍，继续排查，不能假报成功。页面检查覆盖实际设备列表、控制连接及 Android 已启动；脚本 HTTP/ADB 成功只是必要检查。

## 构建并安装

只有网页及设备均正常后，先输出公网地址并询问本次正式/测试包；用户确定构建安装后再拉取最新代码。读取最新工程脚本建立环境与包名/Gradle 任务的真实映射；`gradlew` 是本地 ExampleApp 实际存在的 wrapper，`gradew` 只有服务器实际存在且阅读确认后才用。

示例（任务必须先从目标工程确认）：

```bash
sh gradlew :app:assembleDebug
# 或正式 APK 对应的任务，而不是 bundleRelease 的 AAB
sh gradlew :app:assembleRelease
```

ExampleApp 的本地 AssemblePlugin 对 `bundleRelease` 含 MEGA 上传和导出链接钩子。`check` 默认仅装包预览，优先无上传钩子的 APK 任务。应检查远程最新实现，不默认远程与本地一致。

识别本轮真实 APK，复制到 `/home/ubuntu/apk/` 的唯一文件名，使用明确 serial 安装：

```bash
docker exec ws-scrcpy adb -s redroid11:5555 install -r /apk/ACTUAL_APK.apk
```

这些是示例，路径、容器名和 serial 必须替换成实际查询值。保存构建/安装日志；签名冲突不能擅自卸载。安装命令退出码为 0 且返回 `Success` 即确认完成，直接简短告知用户安装成功、包环境和公网地址。默认不启动 App、不执行 `am start`、不查前台 Activity/桌面、不截图或复检安装后网页画面、不进行业务或广告测试；仅在用户明确要求这些额外操作时执行。安装成功后的交付不能被应用画面验证阻塞。Android 侧 `adb root` 通常不影响安装，需要它时确认设备支持后执行并重新连接，不把宿主机 root 与 Android root 混为一谈。

## 容器恢复、网络与公网访问经验

- 停止容器的 `docker ps` / `docker port` 可能没有端口信息，先读取 `docker inspect` 的 `HostConfig.PortBindings`、`Mounts` 和状态。`exited/created` 用 `docker start` 恢复；运行容器不重启。以现有挂载保存模拟器状态，不把示例数据目录套到旧容器上。
- 加载 `binder_linux devices=binder,hwbinder,vndbinder` 后即使宿主 `/dev/binder` 未出现，也继续检查已加载模块参数、容器日志及 Android 启动状态；不能单凭设备节点缺失要求重装内核。
- 增加 Docker 网络后，inspect/DNS 返回地址不代表 Android 实际拥有该 IPv4。若 `adb connect <容器名>:5555` 返回 `No route to host`，分别检查 ws-scrcpy/Redroid 的 `ip addr`、共享网络、路由和 Android 的 5555 监听。部分 Redroid 会清掉新增 `eth1` 的 IPv4，已有 `eth0` 网桥仍正常；可改用从本轮 inspect 和 Android 网卡共同核实的已有网桥 IP。用最终 serial 验证 `adb get-state`、`getprop sys.boot_completed`、网页发现，保存结果；不写死示例 `192.0.2.1:5555`。
- 旧容器可能将 8000 和 5555 同时发布到所有接口。启动前先备份实际防火墙规则，限制本服务控制端口：网页只允许已核实用户出口或已有认证代理；ADB 拒绝外部入口，保留内部容器/回环通信。按真实外网接口、DNAT 前目的端口和 IPv4/IPv6 路径核实规则顺序；不要只配 UFW、全局 flush 或重建容器来修改映射。
- 可以从本次 `SSH_CONNECTION` 获取 SSH 客户端源地址；sudo 可能清除此变量，应在提权前通过受控参数传入。它只是候选出口，存在 VPN、代理或跳板时须核实浏览器出口，再限制对应来源。不得因拿不到地址开放任意来源；需要时仅补问用户出口地址。记录访问方式、允许来源与规则是否持久，网络变化/重启后重新检查，不不断堆积历史允许地址。
- 在访问端用实际公网 URL 验证 HTTP 和网页设备控制，网页首页 200 不能代替设备画面验证。等待设备列表完成加载；短暂 `Unavailable` 时先有界重试。流入口可能通过新窗口打开，若同页只改变 hash 没有进入流，使用完整 hash URL 打开新页面或重新加载，确认 canvas/video 已出现真实 Android 画面；不要反复重启健康容器。
- 每次最终回复都包含公网 URL 和验证结论，清楚说明来源限制；不能把本地 127.0.0.1 地址描述为公网。网页与设备验证成功后再询问本次正式包/测试包，缺少选择时保持待续，不能替用户选择或提前构建。

## 构建环境与长任务经验

- 非交互 SSH、`sudo -n` 或 `bash -lc` 不一定加载 `.bashrc` 中的 Android SDK 环境。发现 `ANDROID_HOME` / `ANDROID_SDK_ROOT` 为空时，先检查项目 `local.properties`、保存的构建环境、实际用户启动配置中的对应赋值及有限的已知目录。只读取相关设置，避免整份启动配置或环境泄露秘密；不为读取变量直接执行未知启动脚本。核实 SDK 根目录后，仅给本次构建进程设置环境，不全局改服务器配置。ExampleApp 本次实际 SDK 位于 `/path/to/sdk/cmdline-tools`，该路径是项目历史事实，其他服务器必须重新确认。
- 不通过某个精确目录名判定平台缺失。例如 Android 37 平台可能位于 `platforms/android-37.0`；结合已安装目录、`source.properties` / `package.xml` 中的 API 信息确认，使用 SDK/Gradle 的实际识别结果。先核实已有组件和 Java，确实缺少时才处理依赖，不因自己的路径断言失败重复安装或升级。
- 两种构建类型均以服务器最新 AppConfig/Gradle 的真实 `applicationId`、签名和版本为准；脚本可能在 `app/build.gradle.kts` 中覆盖版本常量，不仅查看 AppConfig。构建前明确 APK 任务及上传钩子；ExampleApp 本次 `assembleRelease` 生成正式 APK，MEGA 逻辑在 `bundleRelease`，不能运行 AAB 任务代替装机或额外要求 MEGA 登录。
- 长构建使用服务器私密任务目录保存独立日志、实际命令、提交号、开始/结束时间、退出码和产物信息，采用可轮询进程/任务状态，不让单次 SSH 超时导致误判失败或重复启动构建。与同一工程的配置修改和其他构建协调锁，保留用户未提交文件和生成物，不默认 clean。
- R8 混淆大型广告依赖可能耗时数分钟。日志停在 `minifyReleaseWithR8` 不等于停滞；必要时看 Java 进程 CPU、可用内存和退出状态。CPU 持续工作且内存充足时等待原任务，不重启或并发重跑。本次正式包构建约 8 分钟；该时间仅为经验，不能当固定超时。脱敏汇报阶段和实质错误，不重复输出整份警告日志；仅有 warning 不能当构建失败，也不能在退出前宣称构建完成。
- 以 Gradle 退出码、成功任务和本轮产物确认结果，核实包名、版本及 APK 签名；只复制交付 APK 到已核实的 `/apk` 挂载，采用唯一文件名并比较校验和。安装前核实目标 serial 和 ABI：x86 Redroid 可能已有 ARM 转译，须看 `ro.product.cpu.abilist` 与 native bridge 属性，不因宿主架构就认定 ARM APK 无法安装，也不擅改正式包 ABI。
- 安装返回 `Success` 后即保存成功状态并交付，不再自动启动或验证应用前台画面。只有安装失败才排查实际安装错误；构建和安装成功不扩展为应用、广告或线上业务验证。
