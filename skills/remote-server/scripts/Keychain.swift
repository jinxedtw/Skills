import AppKit
import Security
import Darwin

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}
let args = CommandLine.arguments
let service = "com.codex.remote-server.ssh"
func query(_ account: String) -> [String:Any] {
    [kSecClass as String:kSecClassGenericPassword, kSecAttrService as String:service,
     kSecAttrAccount as String:account, kSecAttrSynchronizable as String:false]
}
func lookup(_ account: String) -> Data? {
    var q = query(account)
    q[kSecReturnData as String] = true
    var result: CFTypeRef?
    let status = SecItemCopyMatching(q as CFDictionary, &result)
    if status == errSecItemNotFound { return nil }
    guard status == errSecSuccess, let data = result as? Data else { fail("Keychain read failed (\(status))") }
    return data
}
func save(_ account: String, _ data: Data, replace: Bool = false) {
    guard !data.isEmpty, !data.contains(0), !data.contains(10), !data.contains(13) else { fail("Invalid SSH password format") }
    var q = query(account)
    let values = [kSecValueData as String:data]
    let status: OSStatus
    if let old = lookup(account) {
        if old == data { return }
        guard replace else { fail("Different Keychain entry exists. Original unchanged.") }
        status = SecItemUpdate(q as CFDictionary, values as CFDictionary)
    } else {
        q[kSecValueData as String] = data
        q[kSecAttrLabel as String] = "Remote Server SSH · " + account
        status = SecItemAdd(q as CFDictionary, nil)
    }
    guard status == errSecSuccess, lookup(account) == data else { fail("Keychain write verification failed (\(status))") }
}
func prompt(_ account: String) -> Data {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let dialog = NSAlert()
    dialog.messageText = "远程服务器 SSH 密码"
    dialog.informativeText = account + "\n密码保存到此 Mac 的钥匙串。取消将停止连接。"
    let field = NSSecureTextField(frame: NSRect(x:0,y:0,width:360,height:26))
    field.placeholderString = "服务器登录密码"
    dialog.accessoryView = field
    dialog.addButton(withTitle:"保存到钥匙串")
    dialog.addButton(withTitle:"取消").keyEquivalent = "\u{1b}"
    dialog.window.initialFirstResponder = field
    app.activate(ignoringOtherApps:true)
    guard dialog.runModal() == .alertFirstButtonReturn else { fail("Cancelled") }
    let value = Data(field.stringValue.utf8)
    field.stringValue = ""
    return value
}
if args.count == 2 && args[1] == "selftest" {
    let id = "test-" + UUID().uuidString
    let value = Data(UUID().uuidString.utf8)
    save(id, value)
    guard lookup(id) == value, SecItemDelete(query(id) as CFDictionary) == errSecSuccess, lookup(id) == nil else { fail("Self-test failed") }
    print("Keychain self-test OK")
    exit(0)
}
// Only the system SSH client can receive a password through its private askpass pipe.
if args.count == 2, let account = ProcessInfo.processInfo.environment["REMOTE_SERVER_ACCOUNT"] {
    var path = [CChar](repeating:0,count:4096)
    var info = stat()
    let target = account.split(separator:"|").last.map(String.init) ?? ""
    guard proc_pidpath(getppid(), &path, UInt32(path.count)) > 0,
          String(cString:path) == "/usr/bin/ssh", fstat(STDOUT_FILENO,&info) == 0,
          (info.st_mode & S_IFMT) == S_IFIFO,
          args[1].trimmingCharacters(in:.whitespacesAndNewlines) == target + "'s password:",
          let secret = lookup(account) else { fail("SSH password request rejected") }
    FileHandle.standardOutput.write(secret)
    exit(0)
}
guard args.count >= 3 else { fail("Missing operation") }
let account = args[2]
switch args[1] {
case "ensure":
    if lookup(account) == nil { save(account, prompt(account)) }
case "replace": save(account, prompt(account), replace:true)
case "import":
    guard args.count == 4 else { fail("Missing legacy path") }
    let fd = open(args[3],O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
    var info = stat()
    guard fd >= 0, fstat(fd,&info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
          info.st_uid == getuid(), info.st_nlink == 1, info.st_mode & 0o077 == 0,
          info.st_size <= 4096 else { fail("Unsafe legacy file") }
    var data = FileHandle(fileDescriptor:fd,closeOnDealloc:true).readDataToEndOfFile()
    while data.last == 10 || data.last == 13 { data.removeLast() }
    save(account,data)
case "check": guard lookup(account) != nil else { fail("Missing Keychain entry") }
default: fail("Unsupported operation")
}
