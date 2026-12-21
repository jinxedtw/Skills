# 本机 Android 签名

- `sign <本机绝对目录>` 或 `sign --output-dir <本机绝对目录>`，中文命令为“签名”。在技能目录运行 `python3 -B scripts/remote.py sign --output-dir "/指定目录"`。没有目录就请用户指定或选择已有文件夹，禁止推断目录。可选 `--filename release.jks --alias release`，默认值同示例。已有文件不覆盖。
- 每次用户提供正式配置目录（包括 init 补传、config、pack、check 前置配置）先执行 `sign --check-only "/指定目录"`。只检查文件名和是否为空，不校验证书。已登记目录由 init、config 自动检查。仅有远端配置时不猜测本地路径。
- 遇到 `confirm_sign`，先询问是否在显示的目录生成新签名，提供生成、提供原签名、跳过三个选项。已有应用优先找回原签名，不能把新密钥当作原密钥使用。用户同意且确认输出目录后才执行 sign。拒绝时不写文件，本轮 init/config 可用 `--skip-sign` 继续；构建所需的签名校验仍然生效。
- 使用 JDK keytool 生成 JKS（RSA 3072，10000 天），密码仅由用户在 Mac 隐藏弹窗输入两次，库和密钥共用密码。取消、密码不一致或验证失败即停止。成功只报告路径、别名、证书 SHA-256，提醒用户分别备份密钥和密码。生成不修改 properties，不自动上传、提交或替换已登记证书。同步签名需单独明确授权。
