# 缓存、等待与异常处理

- 发包首次登记与 R8 内存故障见 [pack.md](pack.md)。日常一次调用即可。轮询使用 job_wait.py，--stats 的 payload_bytes 为 SSH 请求体未压缩字节数，bytes 为 CLI 事件字节数。两者都不是模型 Token 用量。

- pack 在同步时按构建提交读取一次日志，随任务保存。进度和最终交付分别展示。续查复用原任务，避免构建期间分支更新导致日志错配。不要为补日志再次拉取、打包或上传。修改同步字段时同步更新模拟返回值，运行 `python3 -B -m unittest discover -s tests`，覆盖已是最新、更新、pack/check、自动初始化和断线续查。

- 日常检查执行 `python3 -B scripts/remote.py check SampleApp 正式包 --brief`。等待同一进程，阶段摘要由脚本输出，失败先看 reason 和 task。按需查看 `--stats` 中的 bundle_skipped 和耗时。不要定时另起 SSH 查询资源、日志或截图。
- 已登记项目遇到远端 HTTPS 认证回退时，优先从 Mac 实时读取精确分支的上游提交。只有它与登记提交、远端 HEAD、跟踪分支一致，且工程身份和已跟踪文件通过检查，才跳过整包传输。变化时仍只允许快进。不可只看缓存判断代码已是最新。
- 本地 Git 回退在私有 git-cache 中按仓库复用对象；每次仍在线 fetch 指定分支，在锁内生成本轮完整 bundle，服务器继续核对身份及快进条件。缓存不作为“已是最新”的证据，不复用旧产物或链接。状态登记直接复用 registry 的验证、文件锁和原子写入，避免每个阶段启动 Python 子进程；独立 registry.py 命令保持可用。
- SampleApp 等含变体的 APK 在 build.apk_flavor 登记已核实的单一变体名，例如 sample。任务须精确对应 :app:assembleSampleRelease，输出位于 app/build/outputs/apk/sample/release。首次部署检查全部模块 compileSdk，SampleApp 曾同时使用 35 和 36，36.1 不代表具备 36。核实 android.jar 和 package.xml，勿仅凭 SDK 目录名判断。
- 仅 check 在 Gradle 配置阶段自行补装平台、随即报同一目标缺失且尚未执行任务时，在原任务锁内复核提交和配置并重试。每个新平台最多一次，每任务最多两次，不自动接受许可、升级、改签名、clean 或重发。pack 不自动重试。R8 警告只做摘要，安装成功不代表运行时验证。
- 已初始化项目使用已验证的 host key、账号、仓库、上游和服务器配置。首次登记、目录失效、系统不支持或任务不标准时按 [init.md](init.md)、[pack.md](pack.md)、[jobs.md](jobs.md) 完成对应环节，保存实际结果。服务器密钥冲突必须停止核实。SSH 控制套接字仅本机用户可读，闲置 90 秒退出。中断时重开入口续查同一任务。
- review_inputs 是脚本要求检查构建文件，不需要让用户确认技术细节。首次或摘要变化时读取远端 AGENTS.md、构建说明、wrapper、Gradle 入口、签名映射和实际上传钩子。核对未跟踪文件和线上配置。APK 从正式配置确认 package 和签名证书 SHA-256（小写无冒号），通过 [registry.py](scripts/registry.py) project 写入 build.verified_profile.package 和 certificate。不能从未经验证的新包盲信签名。按正式/测试保存 build.environment_commands.production/test 对应 APK 任务。pack 单独复用 build.command、artifact_type、delivery_type、upload，确认账号、远端目录及唯一负责方。项目 ZIP 必须已有签名、包名、删减、加密和上传校验。缺失则先按 [build-packaging.md](build-packaging.md) 补足，不能绕过校验。
- 完成核对后用原命令加 --reviewed 本轮 digest，重新检查通过才写缓存并继续。修改证书或参数后 digest 会重新计算。只在项目、服务器、配置、关键脚本、任务及交付信息一致时复用。渠道覆盖、自定义任务、非标准目录按专项文档执行，不能悄悄丢参数。默认保留 Gradle 增量输出，避免 clean。已确认缓存任务声明完整的项目可登记 build.gradle_build_cache=true 为命令添加 --build-cache，不自动修改全局 Gradle 配置。
- existing_job 或断线先读 history，按相同请求加 --resume ID，禁止重复启动。正在运行的远端进程在 SSH 断开后独立工作。每次等待最多一小时，超时续查。启动断线时 --resume 会先核对远端请求摘要和任务状态。缺少记录或摘要不符时按 [jobs.md](jobs.md) 核对原任务状态。安装或上传结果不明时先查私密日志和已完成项，不重复执行。失败日志只摘取脱敏错误。项目已导出时仅验证链接，不重复上传。非标准导出日志按 [mega.md](mega.md) 恢复。
