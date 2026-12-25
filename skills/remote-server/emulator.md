# 模拟器默认设置

默认模拟器设置如下。此配置适用于新部署；已有环境先查 registry 和实际容器，保留已有数据、端口、防火墙与未提交工程，不自动降级、迁移、删除或重建。

- Android 16，x86_64 Redroid，ARM64 Native Bridge（Google Android 16 r07 的 libndk_translation，包含 libberberis_exec_region.so、代理库、arm64 linker/bootstrap 和配置）。不要只设置 native bridge 属性而不安装组件。
- 1080×2400、420 dpi、guest GPU。Android 容器 redroid16，数据 /var/lib/remote-server/redroid16，ADB 默认仅绑定 127.0.0.1:5556；网页 ws-scrcpy:8000。已有映射以登记值为准。
- 网页默认 MSE，编码目标 1080×2400、8,000,000 bps、30 fps、关键帧间隔 2 秒；Android 编码器会按能力对齐尺寸。CSS 按窗口等比放大、居中，并同步视频和触控层尺寸。禁用 ws-scrcpy 内置 fit，避免它把编码降低为窗口分辨率。只改 CSS 不改坐标缓冲区。
- x86_64 宿主需 binder 和 ashmem。当前 AWS 服务器核实可用内核为 5.15.0-1127-aws，服务器重启仍沿用；其他服务器先核实模块兼容，不自动套用 AWS 内核或远程重启。

## 脚本

把 deploy-review.sh、prepare-nativebridge.py、configure-emulator-ui.py 和 emulator-ui.js 上传到同一个私密目录。部署读取脚本前仍按 review.md 检查来源限制和已有容器。新建默认容器时自动准备本地 ARM64 镜像；已有容器缺组件时报错并保留现场，不自动重建。

prepare-nativebridge.py 优先复用已修复本地镜像 remote-server/redroid16-arm64:20261224。缺失时从 Google 官方固定版本下载约 1.9 GB 镜像，验证 SHA1 和动态分区元数据校验，再提取必要组件并基于固定 digest 的 Redroid 构建；需要 mount、umount、Docker、Python 3 和至少 8 GiB 临时空间。只把 payload 加入 Docker 构建上下文。来源或结构变化会停止，不能换成未知二进制。保留官方归档与提取组件以便离线恢复。

configure-emulator-ui.py 先在容器内一次核对配置摘要和所有相关文件哈希；一致时直接返回 UI_CURRENT，不下载、复制或重启，文件漂移时才重配。首次配置会备份原始文件，安装经 SHA256 验证的 Android 16 兼容 scrcpy JAR（1.19-ws8），替换旧 fit/quality 注入；服务器端协议版本改变时仅重启网页容器，随后重连实际 ADB serial。不会重启 Android、启动 App 或清空数据。上游 JAR 内容改变则停止，审核后才更新校验值。

已有模拟器应用 UI 配置后，如网页容器因协议更新而重启，按本轮实际 inspect/Android IP 重连 ADB。不要写死示例 IP。旧容器额外网络异常时用 ADB_SERIAL 指定已核实的桥接 IP，不为了部署预检给健康旧容器添加网络。

## 验证

每次 check 仍只构建安装并验证公网视频流，不自动启动应用。首次修复转译或用户要求测试启动时才做实际应用启动检查，确认进程存活、前台页面、无 ABI/Native Bridge 崩溃；属性和安装 Success 均不能代替运行验证。

registry 的 server.review.emulator_profile 设为 android16-hd-arm64 后，check --isolated 会验证解码视频至少 1000×2200；输出失败 browser_resolution 时排查编码设置，不能声称清晰度已通过。可独立调用 isolated.cjs 的末两参数 1000 2200，stderr 返回真实编码/显示/触控层尺寸。网页 HTTP 200 和 wm size 1080×2400 均不足以证明视频清晰。

各服务器的允许来源、防火墙、启动服务和内核只保存在各自 registry 中，不作为其他主机的硬编码默认值。公网网页每次按现行访问限制复验。默认不删 Android 11 旧容器或数据。
