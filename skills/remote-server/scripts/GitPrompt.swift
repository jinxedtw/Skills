import AppKit
import Foundation
import Darwin

func stop(_ code: Int32 = 1) -> Never { exit(code) }
func clean(_ input: String) -> URLComponents? {
    guard let url = URLComponents(string: input), url.scheme == "https",
          let host = url.host, !host.isEmpty, url.query == nil, url.fragment == nil,
          url.user == nil, url.password == nil, url.path.count > 1,
          input.range(of: #"^https://[A-Za-z0-9.-]+(:[0-9]+)?/[A-Za-z0-9_./-]+$"#,options:.regularExpression) != nil,
          !url.path.split(separator:"/").contains("..") else { return nil }
    return url
}
func parseAddress(_ value:String) -> (String,String?,String?)? {
    guard var parts=URLComponents(string:value), parts.query==nil, parts.fragment==nil else {return nil}
    let username=parts.user, password=parts.password
    parts.user=nil;parts.password=nil
    guard let safe=parts.string, clean(safe) != nil, (username==nil)==(password==nil) else {return nil}
    return (safe,username,password)
}
func valid(_ text: String) -> Bool {
    !text.isEmpty && text.rangeOfCharacter(from: .controlCharacters) == nil
}

func credentials(_ entry: String, _ separate: String, for target: String) -> (String,String)? {
    let value = entry.trimmingCharacters(in: .newlines)
    guard valid(value) else { return nil }
    if value.contains("://") {
        guard separate.isEmpty, case let (url, user?, password?)? = parseAddress(value),
              url == target, valid(user), valid(password) else { return nil }
        return (user,password)
    }
    if !separate.isEmpty {
        guard !(value.contains("@") && value.hasSuffix(":")), valid(separate) else { return nil }
        return (value,separate)
    }
    guard value.hasSuffix(":"), let at = value.firstIndex(of: "@") else { return nil }
    let user = String(value[..<at])
    let password = String(value[value.index(after: at)...].dropLast())
    return valid(user) && valid(password) ? (user,password) : nil
}

let args = CommandLine.arguments
if args.count == 2 && args[1] == "selftest" {
    guard clean("https://example.invalid/a/b") != nil, clean("https://user:example@example.invalid/a/b") == nil else {stop()}
    guard parseAddress("https://demo:fixture@example.invalid/group/project.git")?.0 == "https://example.invalid/group/project.git", parseAddress("https://demo:fixture@example.invalid")==nil else {stop()}
    let target = "https://example.invalid/group/project.git"
    guard credentials("demo@a@b::\n","",for:target)?.1 == "a@b:",
          credentials("demo@fixture:","",for:target)?.0 == "demo",
          credentials("demo@example.invalid","fixture",for:target)?.0 == "demo@example.invalid",
          credentials("https://demo:fixture@example.invalid/group/project.git","",for:target)?.1 == "fixture",
          credentials("https://demo:fixture@example.invalid/other","",for:target) == nil,
          credentials("https://demo:a%0Ab@example.invalid/group/project.git","",for:target) == nil,
          credentials("demo@fixture:","other",for:target) == nil,
          credentials("demo@:","",for:target) == nil,
          credentials("@fixture:","",for:target) == nil,
          credentials("demo@fixture","",for:target) == nil else {stop()}
    exit(0)
}
guard args.count == 3, ["address","login","retry"].contains(args[1]) else { stop() }
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let address = args[1] == "address"
if !address && clean(args[2]) == nil { stop(3) }
var message = args[1] == "retry" ? "上次认证未通过，请核对账号、令牌和仓库读取权限。\n" : ""
while true {
    let dialog = NSAlert()
    dialog.messageText = address ? "Git 仓库地址" : "Git 仓库认证"
    dialog.informativeText = message + (address ? "请填写含仓库路径的 HTTPS 地址。可粘贴带凭据的链接，核对目标后再保存。" : args[2] + "\n首行可粘贴 username@password: 或本仓库的完整 HTTPS 凭据链接，第二行留空。也可分两行输入。凭据将保存至本机 Git 钥匙串。")
    let frame=NSRect(x:0,y:address ? 0 : 38,width:420,height:28)
    let first:NSTextField=NSSecureTextField(frame:frame)
    first.placeholderString = address ? "https://host/owner/repo.git" : "用户名、username@password: 或完整 HTTPS 链接"
    let secret=NSSecureTextField(frame:NSRect(x:0,y:0,width:420,height:28))
    secret.placeholderString="仅分栏填写时输入密码或只读令牌"
    let pane=NSView(frame:NSRect(x:0,y:0,width:420,height:address ? 30 : 70))
    pane.addSubview(first)
    if !address { pane.addSubview(secret); first.nextKeyView=secret }
    dialog.accessoryView=pane
    dialog.addButton(withTitle:address ? "使用此仓库" : "保存并继续")
    dialog.addButton(withTitle:"取消").keyEquivalent="\u{1b}"
    dialog.window.initialFirstResponder=first
    app.activate(ignoringOtherApps:true)
    guard dialog.runModal() == .alertFirstButtonReturn else { stop(2) }
    var cleanAddress=args[2], user=first.stringValue, password=secret.stringValue
    first.stringValue="";secret.stringValue=""
    if address {
        guard let (target,login,token)=parseAddress(user.trimmingCharacters(in: .newlines)), login.map(valid) ?? true, token.map(valid) ?? true else {message="请检查 HTTPS 链接和凭据格式。\n"; continue}
        cleanAddress=target
        let check=NSAlert()
        check.messageText="核对 Git 仓库"
        check.informativeText=target + (login == nil ? "" : "\n将把账号和密码或令牌保存到本机 Git 钥匙串。")
        check.addButton(withTitle:login == nil ? "使用此仓库" : "保存并继续")
        check.addButton(withTitle:"取消").keyEquivalent="\u{1b}"
        guard check.runModal() == .alertFirstButtonReturn else {stop(2)}
        guard let account=login, let key=token else {print(target);exit(0)}
        user=account;password=key
    } else {
        guard let pair = credentials(user,password,for:cleanAddress) else {
            message = "格式错误或仓库地址不匹配，请重新输入。\n"
            continue
        }
        (user,password) = pair
    }
    guard let url=clean(cleanAddress), let name=url.host else {stop(3)}
    for text in [user,password] {guard !text.isEmpty, text.rangeOfCharacter(from:.controlCharacters)==nil else {stop(3)}}
    let host=name+(url.port.map { ":"+String($0) } ?? "")
    let pipe=Pipe(), child=Process()
    child.executableURL=URL(fileURLWithPath:"/usr/bin/git")
    child.arguments=["credential-osxkeychain","store"]
    child.standardInput=pipe;child.standardError=FileHandle.nullDevice;child.standardOutput=FileHandle.nullDevice
    try child.run()
    pipe.fileHandleForWriting.write(Data("protocol=https\nhost=\(host)\npath=\(url.path.dropFirst())\nusername=\(user)\npassword=\(password)\n\n".utf8))
    pipe.fileHandleForWriting.closeFile();child.waitUntilExit()
    if address && child.terminationStatus==0 {print(cleanAddress)}
    exit(child.terminationStatus == 0 ? 0 : 4)
}
