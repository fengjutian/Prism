fn main() {
    // 应用图标是编译期嵌进 exe 的资源（任务栏/标题栏/安装包都读它），
    // 而 tauri-build 只声明了 tauri.conf.json 和 capabilities 两个依赖，
    // 换图标不会触发重新编译 —— Windows 任务栏就会一直显示旧图标。
    println!("cargo:rerun-if-changed=icons/icon.ico");
    println!("cargo:rerun-if-changed=icons/icon.png");
    println!("cargo:rerun-if-changed=icons");
    tauri_build::build()
}
