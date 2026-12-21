# 本地登记 v2

默认 `~/.codex/remote-build/build-services.json`。用户指定路径时在子命令前加 `--file 路径`。以下从 Skill 目录执行 [registry.py](scripts/registry.py)，使用 Python 3 标准库。禁止整份打印，禁止明文凭据或 MFA 进入 JSON、工具参数和日志。目录 700，文件 600，保存在 Git 外。

```sh
python3 scripts/registry.py list
python3 scripts/registry.py history ExampleApp --limit 10
```

只读命令在内存兼容 v1，未建文件返回空列表。按字段白名单展示，时间转用户时区。历史按开始时间倒序，旧记录缺失字段留空。旧 last_build 导入一条 legacy 历史，仅本地路径匹配才关联 last_upload，无法还原早期未保存任务。不要把旧构建成功等同上传成功。

首次写入自动升级，也可执行 `python3 scripts/registry.py migrate`。原文先备份到同目录唯一 .bak，文件锁内重读并原子替换。未知版本、格式异常停止。v2 重复迁移不改内容。保留未知字段和原凭据引用。仅完全相同的旧连接和共享状态自动合并，存在不同指纹、账号或凭据时保留独立记录，核对后再选择。

## 写入和复用

`python3 scripts/registry.py server SERVER_ID` 或 `project PROJECT` 从标准输入读一个非敏感 JSON 对象，递归合并，数组整体替换。不要直接重写登记文件。用 `server` 先保存新服务器，已有服务器复用原 ID。通过本地私密读取按 ID 取必要字段，不把凭据发送到对话。更换主机、用户或端口时建独立记录再关联并重新初始化，指纹变化先停下核实。切换服务器后重验工程、配置基线、构建目录与上传账号，旧值只作参考。

- `servers[id]` 保存 host、port、username、auth_method、keychain_account 或 SSH key 引用（旧 password_file 仅用于 [迁移](keychain.md)）、host_key_fingerprint、connection_status、last_validation（os_id/version_id/verified_at）。共享 review 保存容器、网络、挂载、端口、镜像、访问策略、URL、serial、验证时间。按执行用户和 HOME 保存核实过的 Java/SDK 路径、MEGA 账号标识与验证时间，使用前实查。不能跨用户复用会话。
- `projects[代号]` 保存 server_id、repository、source_repository、project_mode、project_dir、config_dir、default_branch、initialized、initialized_at、last_sync（branch/commit/synced_at）、config_sync、review.last_* 装包记录。未选服务器可先保存 project_mode。项目 SDK 覆盖优先于共享默认值。
- `build` 保存 module、package_environment、artifact_type、channel、channel_resolved、command 及 environment_commands。无渠道显式保存 null 与 true。build.upload 保存 provider、owner、remote_dir、execution_user。命令只存无秘密参数数组。一次性覆盖只进任务。
- `jobs[id]` 保存独立历史，见 [jobs.md](jobs.md)。last_build、last_upload 是兼容摘要。下载链接只进入私密登记和用户交付。

## 本地配置同步登记

项目新增 `config_sync`：

```json
{
  "local_dir": "/ABSOLUTE/LOCAL_CONFIG_DIR",
  "remote_root": "/ABSOLUTE/REMOTE_CONFIG_ROOT",
  "files": ["AppConfig.kt", "data/ACTUAL_CONFIG.json"],
  "status": "unchecked",
  "baseline_manifest_file": "/PRIVATE/PATH/BASELINE_MANIFEST",
  "baseline_snapshot_dir": "/PRIVATE/PATH/BASELINE_SNAPSHOT",
  "last_compared_at": "ACTUAL_TIMESTAMP",
  "last_synced_at": "ACTUAL_TIMESTAMP"
}
```

- 用户给出本地目录后立即保存 `local_dir`，与原有 `config_dir`（可能只指向远端 data）并存。未核实同步前状态为 `unchecked`，不能伪造基线或同步成功。
- `status` 可为 `unchecked`、`in_sync`、`conflict`、`awaiting_local_edit`、`awaiting_upload_confirmation`、`upload_failed`。已确认快照只记录实际文件哈希，凭据和配置值不写主登记。
- 完整文件列表须纳入实际 AppConfig 构建配置；额外签名文件/ZIP 不自动纳入。范围不同也视为冲突，不能忽略缺失文件。
- 本地/线上冲突必须等待用户选择线上覆盖本地；覆盖前备份本地。先输出本地完整路径，让用户自己编辑；本地具体差异确认后才上传。
- 基线记录编辑前线上和本地共同状态；上传前比较“线上 vs 基线”和“本地 vs 已确认候选”，不能将用户预期编辑误判成并发冲突，也不能跳过线上变化检查。

项目 init_status 仅保留最近一次初始化尝试的脱敏摘要，和 last_sync 分开。init_docs_digest 按工程目录、分支和说明文件摘要核验。不同代号即使仓库相同，也各自登记目录、分支、配置、构建参数和历史。
