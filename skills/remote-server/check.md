## 6. check：浏览器模拟器与装包预览

按 [jobs.md](jobs.md) 管理 check 任务。check 用最新代码构建 APK 并安装到远程模拟器。实现依据和部署细节见 [review.md](review.md)，可上传并执行技能内的 [scripts/deploy-review.sh](scripts/deploy-review.sh)。阅读脚本后再运行，不直接执行网络 `curl | bash` 入口。

1. 验证连接、Ubuntu、root 和项目身份。检查/恢复模拟器、验证并输出公网地址阶段不要求拉代码，不因尚未拉取而阻止提供地址。未初始化项目仍先按统一前置规则完成 init；已初始化项目无需为查看模拟器额外拉取。
2. 检查 Docker、已有登记的网页/Android 容器、端口、持久化数据、磁盘、架构和 binder。先读取 `docker inspect` 的 `HostConfig.PortBindings` 和实际挂载，停止容器的 `docker port`/`NetworkSettings.Ports` 可能为空，不能据此判定没有端口配置。复用运行容器；`exited/created` 容器可启动，保留 `/data`，不删除重建或重启正常服务。
   快速恢复仅在防火墙、容器名、端口、挂载、登记镜像 ID（web_image_id、android_image_id）和 binder 符合条件时启动已有的停止容器。运行中的容器不重启。防火墙缺失或出口变化时先核实来源和权限，未经授权不修改规则。
3. `check` 已授权所需 Docker、镜像、专用目录和必要的访问限制。binder 缺失时先尝试加载当前已安装模块，不因 `/dev/binder` 不存在就断言不支持；必要时检查 `/sys/module/binder_linux/parameters/devices` 和 Android 实际启动状态。无匹配模块、需要替换内核或重启服务器时报告阻碍，不自动执行。
4. 新部署按 [emulator.md](emulator.md) 使用 Android 16 和 ws-scrcpy，APK 目录默认 `/home/ubuntu/apk`，网页默认 8000，ADB 只绑定回环。旧容器复用实际挂载（如 `/path/to/existing-data`）和端口；若旧 ADB 发布所有接口，先在实际生效的 IPv4/IPv6 防火墙路径限制外部访问，再启动，保留数据和已有 SSH 通路。具体恢复流程见 [review.md](review.md)。
5. **每次交付公网地址**：以登记 SSH 目标和实际网页端口构造 URL，优先复用已有认证/允许来源限制。缺少认证时，核实本次访问端出口 IP，仅允许该来源访问网页；不能将 SSH 跳板/代理地址未经核实当成用户浏览器出口。Docker 发布端口需核实 DOCKER-USER、INPUT/代理及 IPv6 等实际路径，备份规则、只改本服务所需规则，不清空规则或放开 ADB。默认不交付回环/SSH 隧道地址；公网不可达时仍列出目标公网地址并明确“尚不可访问”及阻碍，不宣称验证成功。
6. 有界等待容器运行、ADB `device`、`sys.boot_completed=1` 和网页 HTTP。容器名连接失败时检查 DNS、双方实际网卡 IPv4 和共享网络；Redroid 可能清掉新增网卡的 IPv4。优先使用双方实际可达的已有网桥地址，不硬编码上次 IP，不重建容器或修改 Android 网络来绕过；保存最终验证通过的 serial。
7. 默认 `--isolated`（无需追加参数），脚本并行核实出口 IP、指定设备的 MSE 视频解码及其 proxy-adb WebSocket 数据。验证完成释放隔离浏览器，交付公网 URL。stream_verified 表示通过，失败不发送 visible、不绕过来源限制。缺依赖时检查 Codex Node、Playwright 和 Chrome/Chromium。不得改用用户桌面。未指定包环境时给出地址并只补问本次包类型。
   仅当用户明确要求保留可见标签页，显式加 `--interactive` 并用 tty 保留 stdin。browser 时复用或打开匹配的公网流，核实出口、画面及控制连接一次，不点击设备。确认后仅在 await_browser 写入 `visible <实际serial>` 加换行，保留该页。
8. **确定要打包/安装后、构建前再拉取**：读取项目 AGENTS.md 和构建说明，检查工作树、origin、分支和上游后执行 `git pull --ff-only`，保存实际提交号和时间。保留线上配置及所有未提交/未跟踪文件，不 reset/clean/stash 或自动覆盖；拉取失败则停止构建安装，已可用的公网预览地址仍可交付。本轮已拉取且按 jobs.md 确认上游和本地未变时复用，不重复拉取。然后读取最新工程脚本，核对构建类型和服务器正式配置、实际包名和 APK 任务，使用核实过的 `sh gradlew ...`（或确有的 `sh gradew ...`）构建 APK。`check` 不额外要求 MEGA 登录/上传，避开未获授权的上传钩子；不升级工具链、不默认 clean，测试包用 Debug，正式包用 Release，两者保留服务器正式配置与包名，不用 AAB 装机。SDK、非交互环境和长构建处理按 [review.md](review.md) 的构建经验执行；先核实已有工具链，不能因环境变量缺失或目录命名不同就安装/升级。
9. 校验本轮 APK 的真实包名、版本和签名，将其复制到共享目录唯一文件名并校验传输内容，明确 serial 后执行 `adb install -r`。仅在退出码为 0 且结果为 `Success` 时报告安装成功；签名冲突需卸载清数据时另行取得授权。**安装成功即结束安装流程**：默认不自动启动 App，不执行 `am start`、前台 Activity/桌面检查、应用截图、网页画面复检或业务/广告测试；只有用户明确要求时才执行这些额外操作。简短告知安装成功、正式/测试环境及公网地址。
10. 保存 `check` 的容器、实际网络/挂载/端口、镜像 digest（不可用时准确记录 image ID）、公网 URL、访问方式和允许来源、最终 serial、验证时间及本次包环境；复用前重新验证来源 IP、规则和实际连接，不能仅信任历史记录。防火墙规则若仅当前运行期生效需如实记录，下次重启后重新检查。最终每次包含公网地址与验证结果，不保存秘密，不重复部署。
