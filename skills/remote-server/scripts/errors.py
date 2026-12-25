"""Public codes only. Never forward subprocess output or arbitrary exception text."""
import re
import subprocess

SERVER_START_HINT='远程服务器连接不上，请前往 服务器管理控制台 开启远程服务器，然后重试。'

HINTS={
 'initialize_first':'预检只读取已初始化的项目，请先完成 init',
 'bundle_tools_missing':'检查远端 zip、keytool、jarsigner 和 Python pexpect',
 'verify_upload_owner':'先确认项目或技能负责上传，登记唯一上传方',
 'verify_remote_directory':'请核实 MEGA 绝对目标目录',
 'insufficient_heap_budget':'当前可用内存不足以容纳 AAB 堆上限及 1 GiB 余量，先检查服务器负载',
 'review_packaging':'核对渠道属性来源、项目上传钩子与加密 ZIP 流程',
 'browser_runtime':'检查 Codex Node 和 Playwright 依赖',
 'browser_launch':'检查隔离 Chrome 或 Chromium 是否可启动',
 'browser_source':'请核实本次浏览器出口与已允许的来源，不扩大访问范围',
 'browser_device':'核对公网地址、设备编号和 MSE 设备流入口',
 'browser_resolution':'实际视频流分辨率过低，检查编码设置与内置 fit，不重建正常容器',
 'browser_stream':'未确认实时视频或控制连接，已阻止安装',
 'check_binder':'检查当前内核的 binder_linux 模块，无需重启正常容器',
 'verify_device_images':'核对已有容器镜像 ID 和挂载后再恢复',
 'inspect_firewall':'检查 INPUT、DOCKER-USER 及 IPv6，禁止公开 ADB',
 'sdk_platform':'核实所有模块需要的 API 和 android.jar，不升级已有工具链',
 'gradle_memory':'检查 Gradle 内存和 R8 任务，不默认 clean',
 'firebase_package':'核对 google-services.json 文件名、变体与包名',
 'dependencies':'检查依赖解析和仓库可用性',
 'pack_release_only':'所有项目的 pack 仅允许正式包 Release，测试包请用 check',
 'pack_channel_unresolved':'请核实项目渠道和精确 Release 任务，禁止使用聚合任务',
 'pack_channel_conflict':'请求渠道、项目登记或服务器实际渠道冲突，请核实渠道映射',
 **dict.fromkeys(('SSH: timed out','SSH: refused','SSH: unreachable','ssh_failed'),SERVER_START_HINT),
 'git_auth_required':'请在构建服务器配置 Git 读取权限，勿发送密码或令牌',
 'git_host_key':'核对服务器信任的 Git 主机密钥','git_repo_or_access':'核对仓库路径及读取权限',
 'use_clean_repository':'请仅提供不含凭据的仓库地址',
 'existing_job':'查原任务后用 --resume 续查', 'browser_unconfirmed':'核实实时画面后续查原任务',
 'resume_later':'用 --resume 查询原任务','session_interrupted_or_sudo_failed':'先核实原任务状态',
 'wrong_origin':'核对仓库与工程目录','verify_branch':'核对登记分支及上游',
 'inspect_tracked_changes':'保留未提交修改，先核对文件','candidate_changed':'重新比对并确认修改',
 'baseline_changed':'线上配置已变化，重新比对','config_scope_changed':'核对新增或缺失的文件',
 'verify_config_scope':'按 config.md 核实配置范围','config_setup':'补齐配置目录和文件清单',
 'inspect_install_log':'先核对原安装结果','verify_export':'检查已有上传和导出记录',
 'verify_certificate':'核对正式签名','wrong_package':'核对正式包名','invalid_json':'检查候选 JSON 格式',
 'partial_rollback':'保留备份，核对未回滚文件','config_rolled_back':'写入失败，已回滚本轮修改'}


def code(exc):
    if isinstance(exc,subprocess.TimeoutExpired):return 'timeout'
    if type(exc)==ValueError and re.fullmatch(r'[a-zA-Z0-9_. -]{1,72}',str(exc)):return str(exc)
    if type(exc)==ValueError and str(exc) in ('SSH: host key','SSH: permission denied','SSH: timed out','SSH: refused','SSH: unreachable','SSH: cancelled'):return str(exc)
    return type(exc).__name__
