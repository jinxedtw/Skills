# pack 正式发包

从技能目录运行 `python3 -B scripts/remote.py pack <项目> --brief`。默认 Release AAB，明确指定 APK 才切换。续查保留原渠道和类型。拒绝 Debug、测试包及旧测试任务续查。不要预跑历史、预检或解析完整日志。

## 首次登记或输入变化

1. 复用初始化记录，核对服务器、工程目录、origin、分支、上游及工作区。保留未提交内容，只允许快进。同步和任务续查见 [jobs.md](jobs.md)。核对实际 wrapper、项目说明、模块、签名、包名、渠道、任务、输出、上传钩子后按 [execution.md](execution.md) 处理 review_inputs，禁止盲传摘要。
2. 以本次明确值、已核实登记和服务器实际配置交叉核对。Gradle 从 mongo 创建渠道时读 mongo.properties（packageId），其他已确认的 env 工程使用 env.properties（packageName）。只读服务端实际引用，不扫描开发工程寻找替代配置。渠道重复、冲突或不明即停。仅核实无渠道才用聚合 Release 任务。
3. 单渠道 AAB 任务为 `:app:bundle<Flavor>Release`，目录为 `app/build/outputs/bundle/<flavor>Release`。APK 使用 `:app:assemble<Flavor>Release` 和 `app/build/outputs/apk/<flavor>/release`。用真实模块替换 app。登记 build.module、channel、apk_flavor、sdk_dir、verified_profile 和已确认的非敏感参数。临时覆盖不改默认值。使用 sh gradlew，非标准任务或 gradew 先按实际工程适配。
4. 上传只有一个负责方。项目已有完整流程用 upload.owner=project，检查现有 ZIP 命名、签名、删减、加密和导出。仅重命名 AAB 的项目可用 upload.owner=skill、execution_user=root、delivery_type=zip，按实际属性文件登记 packaging=mongo_bundle 或 env_bundle。没有目标目录时先核实，不借用其它项目路径。缺失流程参见 [build-packaging.md](build-packaging.md)。
5. `--plan` 仅本地查看参数。诊断已初始化项目才用 `pack <项目> --preflight`，只核对远端现有工作树，不拉取、不建任务、不写审核缓存、不上传。review=miss 表示下次正式执行仍需审核。正常发包在启动构建前自动检查工具和同一 root 会话的 MEGA 登录。技能负责的 AAB 额外检查签名、精确变体、压缩依赖和已登记堆预算。认证异常按 [mega.md](mega.md) 区分服务、网络和凭据，禁止回显敏感信息。

## SampleApp 实测和异常恢复

- 已核实 sample 对应 `:app:bundleSampleRelease`，产物目录 `app/build/outputs/bundle/sampleRelease`。服务器 mongo 配置、项目命名、技能加密交付。只作为案例，不能代替每轮校验。
- 曾在 2 GiB 堆下遇到 R8 Java heap space。该服务器上 build.aab_heap_gb=5、两个 worker、单次 daemon 构建成功。保留该项目登记，不推广到所有主机。显式堆设置限 1–8 GiB，预检参考宿主与 cgroup 可用内存并预留 1 GiB。内存不足先检查负载。R8 耗时长或只有警告时等待同一任务，不 clean、不改混淆、不并发重打、不全局修改 Gradle。
- 仅处理本轮新产物。原始 AAB 不动，在交付副本精确删除 proguard.map，逐条校验内容、签名和证书，验证加密 ZIP 解压哈希。APK 不走 AAB 流程。技能上传使用已核实的 MEGA 目录及独立任务子目录。
- 失败先看 stage、reason、task。构建失败和上传失败分开处理。遇到断线或已有任务先核实原任务。上传或导出失败只恢复缺失步骤，不重建、不重复上传。交付前核实远端文件大小和真实导出链接。按 [SKILL.md](SKILL.md) 使用 delivered 的原任务日志、路径和链接。
