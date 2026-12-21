# Git HTTPS 弹窗

缺少仓库时 [GitPrompt.swift](scripts/GitPrompt.swift) 在本机安全输入完整 HTTPS 仓库地址，允许粘贴带账号和密码或令牌的链接。核对去除凭据的地址并确认后，凭据由系统 Git osxkeychain 按路径保存。不要向聊天索要链接里的凭据，不读取钥匙串、粘贴板或输入画面。确认前检查域名和仓库路径。取消立即停止。

服务器 Git 认证失败时，HTTPS 由 [git_bridge.py](scripts/git_bridge.py) 用 Mac 钥匙串拉取，缺凭据时打开安全弹窗。可分栏填写，或在第一栏粘贴 username@password:（首个 @ 分隔，去掉末尾一个冒号，邮箱账号请分栏填写）或与目标完全一致的 HTTPS 凭据链接，第二栏留空。格式错误可当场更正，认证失败在同一任务中重新提示，由用户选择重填或取消。取消立即停止，网络故障不重复请求凭据。仅把选定分支和其历史以临时 Git bundle 传至已验证的服务器，仍核对分支和快进。SSH 仓库继续用原有密钥。不会清除已有远端 URL、历史记录或剪贴板。缺程序时从技能目录编译 xcrun swiftc scripts/GitPrompt.swift -o ~/.codex/remote-build/bin/git-prompt 并设置 700 权限。selftest 不使用真实凭据。

# Mac 本机 SSH 密码连接

适用于 init、pack、config、check。list/history/help 不访问钥匙串。仅管理 SSH 登录密码。已配置 SSH key 或 agent 时继续使用原有方式。任何对话都不要求用户提供密码。禁止读取密码正文、截取输入过程、调用钥匙串明文导出或自制临时 askpass。

1. 从 Skill 目录执行。按 server_id 复用服务器。新密码服务器先用 registry.py server 写入 host、port、username、auth_method=keychain、connection_status=unverified。新项目关联同一服务器时复用原记录。不同端口、用户、主机分开保存。不要手填 keychain_account。
2. 本机首次使用若缺少原生程序，用下列命令编译 [Keychain.swift](scripts/Keychain.swift)。已安装不重复编译。系统可能要求用户在 Mac 上授权钥匙串访问，无法访问就停止，禁止回退到明文。

    umask 077
    mkdir -p ~/.codex/remote-build/bin
    xcrun swiftc scripts/Keychain.swift -o ~/.codex/remote-build/bin/remote-keychain
    ~/.codex/remote-build/bin/remote-keychain selftest

3. 使用 [connect.py](scripts/connect.py)，将示例 ID 换成本次实际值。自定义登记路径时在子命令前加 --file 路径。提示用户在标题为“远程服务器 SSH 密码”的窗口核对账号和主机，自行输入并保存。脚本自动复用已有条目。首次保存后尚未验证服务器，必须按主流程核对 Ubuntu、主机指纹和权限后再登记验证成功。

    python3 -B scripts/connect.py ssh server-01 'whoami; grep -E "^(ID|VERSION_ID)=" /etc/os-release; pwd; id -u'

4. 后续 SSH 用同一入口，省略远程命令可从标准输入传入已审核的 bash 脚本。不要把用户参数拼入命令。首次连接 accept-new，已有指纹只信任匹配的 known_hosts 密钥。新连接完成后用 ssh-keygen -F 查询实际主机及端口并核对本轮新增指纹，多密钥有歧义时先核实。指纹变化、超时等不触发密码重填。仅用户要求更新密码或确认认证失败时执行 python3 -B scripts/connect.py replace SERVER_ID，再复验。取消不替换。sudo 优先使用 sudo -n，需额外密码时由用户在私密终端处理。
5. 旧登记仅迁移本机私密 credentials 目录中的原文件。执行 python3 -B scripts/connect.py migrate SERVER_ID。原生程序直接导入、读回比对，登记原子更新并再次核对后才移除旧文件。旧文件不存在时只切换引用，首次连接再弹窗。密码冲突时保留旧文件，停止核实。check SERVER_ID 仅确认条目可以读取。迁移不会清理历史备份或更改服务器密码。
