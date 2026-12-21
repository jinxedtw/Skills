# pack 与 check 装包任务

pack 只允许对应渠道的 Release，续查必须匹配原渠道和正式任务。新 pack 默认 AAB，不询问产物类型，不继承历史 APK。仅本次明确指定 APK 时打 APK，续查沿用原任务类型。check 可选择 Debug 或 Release。两者共用服务器上同一套正式配置、签名配置和原包名。禁止为测试包修改 applicationId、添加包名后缀、切换测试配置或从本机复制配置和签名文件。构建前核对变体，交付前验证实际包名与服务器正式包名一致。若工程默认会切换配置或包名，停止并说明冲突。

## 参数解析

用本地 `python3 scripts/registry.py plan ExampleApp` 合并参数。stdin 示例 `{"kind":"pack","artifact_type":"aab","package_environment":"production","channel":null,"detected":{"module":"app"}}`。detected 仅放工程核实值，顶层仅放本次指定值。仅 check 测试包用 test，pack 固定 production，无渠道用 null，未提渠道省略。只补问 missing，执行前核实任务映射。check 不从历史或工程默认值取包环境。此操作不写默认值。

## 准备

1. 仅在确实要构建时，先查本地 history（含运行中任务）。同一项目同一请求断线后，按任务 ID 续查，避免重复启动。新请求不复用旧链接。使用本地 `python3 scripts/registry.py begin ExampleApp`，从 stdin 输入 JSON，例如 `{"kind":"pack","package_environment":"production","artifact_type":"aab","channel":null}`，保存返回的 id。check 用 kind=check。失败也记录实际阶段。
2. 读取并复制 [build_job.py](scripts/build_job.py) 到服务器私密目录，校验文件摘要。下文远端命令在已确认的工作树根目录以绝对脚本路径执行。使用同一 Unix 用户和 HOME。init/pull 与 config 最终复核、备份、替换及回滚用 `python3 /path/build_job.py lock-path` 输出的同一把锁，使用 `flock -n "$lock" …` 包住整个写入步骤。构建脚本自己获取该锁。锁冲突先等待原任务释放，禁止删除锁文件。不在等待用户期间持锁。
3. 每次构建前复核 origin、分支、工作树、上游。已拉取后等待过用户时先 fetch 核实上游，未变复用，变化时按主流程 ff-only 更新并重新解析任务。核实构建配置、用户参数、上传钩子与签名。用本地 `python3 scripts/registry.py record ID` 从 stdin 递归补充 branch、commit、command、module、package_name、version_name、version_code、配置清单摘要 config_sha256、执行用户、log_path 及 stage。参数均用真实值，命令数组严禁秘密。

## 后台执行

在服务器运行 `python3 /path/build_job.py start ID`，stdin 提供下列结构，替换为已核实参数。output 为本轮专用输出子目录，type 为实际要捕获的 apk、aab 或项目生成的 zip。check 只用无上传钩子的 APK 任务。若工程在树外输出，使用工程已有独立任务机制并执行同样的锁和产物核对，禁止任意扩大扫描范围。

```json
{"command":["sh","gradlew",":app:assembleRelease"],"output":"app/build/outputs/apk/release","type":"apk","commit":"FULL_HEAD"}
```

- 通过 `python3 /path/build_job.py poll ID` 轮询。远端 `~/.remote-build-jobs/ID/` 下 request.json、state.json、build.log、worker.log 和 artifacts 保留在私密目录。重复 start 被拒绝。断线后核对项目、服务器、用户、请求及进程状态再 poll。状态陈旧或进程消失先排查，不能当成已失败自动重跑。
- starting/running 持续轮询，failed 检查具体阶段及脱敏日志。ready 仅表示命令成功且发现新候选。核实实际环境、版本、渠道、签名及 SHA-256，多个候选按已确认交付范围选择。无新产物时不交付旧文件。对已隔离副本完成 [打包](build-packaging.md)、[上传](mega.md) 或 [安装](review.md)。项目钩子已执行的步骤先验证，避免重复。
- 每次阶段变化使用 record ID。stage 依次按实际进度取 prepare、gradle、verify、package、upload、export、install、done。构建核实后写 build_status=success 及 artifacts 数组（path、size_bytes、sha256）。upload 记录 owner、status、local_artifact、remote_path、verified_at、download_url。仅在已验证上传和链接，或 check 已打开浏览器且 install_status=success 时写 status=success、stage=done。错误写 status=failed 及失败阶段。恢复同一失败任务时先写 status=running，仅恢复缺失环节。需要重新构建就新建 ID。历史链接只保存在私密文件和用户交付中。
