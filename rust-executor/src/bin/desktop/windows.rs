use super::{Mode, Request};
use std::ffi::OsStr;
use std::fs::{File, OpenOptions};
use std::io::{self, Read, Write};
use std::mem::{size_of, size_of_val, zeroed};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::ptr::{null, null_mut};
use uuid::Uuid;
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Security::Authorization::ConvertSidToStringSidW;
use windows_sys::Win32::Security::Isolation::{
    CreateAppContainerProfile, DeleteAppContainerProfile, DeriveAppContainerSidFromAppContainerName,
};
use windows_sys::Win32::Security::{FreeSid, PSID, SECURITY_CAPABILITIES};
use windows_sys::Win32::System::JobObjects::*;
use windows_sys::Win32::System::Threading::*;

fn wide(s: impl AsRef<OsStr>) -> Vec<u16> {
    s.as_ref().encode_wide().chain([0]).collect()
}
fn check(ok: i32) -> io::Result<()> {
    if ok == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}
fn system(exe: &str) -> PathBuf {
    PathBuf::from(std::env::var_os("SystemRoot").unwrap_or_else(|| "C:\\Windows".into()))
        .join("System32")
        .join(exe)
}

fn marker_dir() -> PathBuf {
    std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join("Prism")
        .join("sandbox-markers")
}

fn run_icacls(root: &Path, grant: bool, principal: &str) -> io::Result<()> {
    let mut cmd = Command::new(system("icacls.exe"));
    cmd.arg(root);
    if grant {
        cmd.arg("/grant").arg(format!("{principal}:(OI)(CI)M"));
    } else {
        cmd.arg("/remove:g").arg(principal);
    }
    if !cmd
        .arg("/L")
        .creation_flags(CREATE_NO_WINDOW)
        .output()?
        .status
        .success()
    {
        return Err(io::Error::other("AppContainer directory permission failed"));
    }
    Ok(())
}

fn sid_principal(sid: PSID) -> io::Result<String> {
    unsafe {
        let mut text = null_mut();
        check(ConvertSidToStringSidW(sid, &mut text))?;
        let mut len = 0;
        while *text.add(len) != 0 {
            len += 1;
        }
        let principal = format!(
            "*{}",
            String::from_utf16_lossy(std::slice::from_raw_parts(text, len))
        );
        LocalFree(text.cast());
        Ok(principal)
    }
}

fn derived_principal(profile_name: &str) -> io::Result<String> {
    let name = wide(profile_name);
    let mut sid = null_mut();
    let hr = unsafe { DeriveAppContainerSidFromAppContainerName(name.as_ptr(), &mut sid) };
    if hr < 0 {
        return Err(io::Error::from_raw_os_error(hr));
    }
    let principal = sid_principal(sid);
    unsafe {
        FreeSid(sid);
    }
    principal
}

/// 崩溃后遗留的 profile 与 ACL 无法靠 Drop 清理，因此每个任务运行前扫描
/// marker 目录。marker 以 share_mode=0 打开：仍被进程持有的 marker 无法被
/// cleanup 打开，只能清理已经死掉的任务。
struct Marker {
    path: PathBuf,
    file: Option<File>,
    keep: bool,
}
impl Marker {
    fn create(profile_name: &str, workspace: &Path) -> io::Result<Self> {
        Self::create_in(&marker_dir(), profile_name, workspace)
    }
    fn create_in(dir: &Path, profile_name: &str, workspace: &Path) -> io::Result<Self> {
        std::fs::create_dir_all(dir)?;
        let path = dir.join(format!("{profile_name}.marker"));
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .share_mode(0)
            .open(&path)?;
        let mut marker = Self {
            path,
            file: Some(file),
            keep: false,
        };
        let handle = marker.file.as_mut().expect("marker file");
        handle.write_all(workspace.to_string_lossy().as_bytes())?;
        handle.sync_data()?;
        Ok(marker)
    }
    fn keep(&mut self) {
        self.keep = true;
    }
}
impl Drop for Marker {
    fn drop(&mut self) {
        // 先关闭句柄，否则 Windows 上 share_mode=0 会阻止删除自己。
        self.file.take();
        if !self.keep {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}

fn cleanup_stale() -> io::Result<()> {
    cleanup_stale_in(&marker_dir())
}

fn cleanup_stale_in(dir: &Path) -> io::Result<()> {
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(err) => return Err(err),
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let Some(file_name) = path.file_name().and_then(|name| name.to_str()) else {
            continue;
        };
        let Some(profile_name) = file_name.strip_suffix(".marker") else {
            continue;
        };
        if !profile_name.starts_with("Prism.") {
            continue;
        }
        let Ok(mut file) = OpenOptions::new().read(true).share_mode(0).open(&path) else {
            continue;
        };
        let mut workspace = String::new();
        if file.read_to_string(&mut workspace).is_err() {
            continue;
        }
        let principal = match derived_principal(profile_name) {
            Ok(principal) => principal,
            Err(err) => {
                eprintln!("prism-shell: stale sandbox SID {profile_name}: {err}");
                continue;
            }
        };
        let mut acl_ok = true;
        if !workspace.is_empty() && Path::new(&workspace).exists() {
            if let Err(err) = run_icacls(Path::new(&workspace), false, &principal) {
                eprintln!("prism-shell: stale sandbox ACL {workspace}: {err}");
                acl_ok = false;
            }
        }
        let name = wide(profile_name);
        let hr = unsafe { DeleteAppContainerProfile(name.as_ptr()) };
        if hr < 0 {
            eprintln!("prism-shell: stale sandbox profile {profile_name}: HRESULT {hr}");
        }
        drop(file);
        if acl_ok {
            let _ = std::fs::remove_file(&path);
        }
    }
    Ok(())
}

// Each process receives a new SID. Never reuse an earlier job's project access.
struct Profile {
    name: Vec<u16>,
    sid: PSID,
    principal: String,
    root: PathBuf,
    marker: Marker,
}
impl Profile {
    fn acl(&self, grant: bool) -> io::Result<()> {
        run_icacls(&self.root, grant, &self.principal)
    }
    fn new(root: &Path) -> io::Result<Self> {
        let profile_name = format!("Prism.{}", Uuid::new_v4().simple());
        let marker = Marker::create(&profile_name, root)?;
        let name = wide(&profile_name);
        let mut sid = null_mut();
        // No capabilities, in particular no Internet or private network capability.
        let hr = unsafe {
            CreateAppContainerProfile(
                name.as_ptr(),
                name.as_ptr(),
                name.as_ptr(),
                null(),
                0,
                &mut sid,
            )
        };
        if hr < 0 {
            return Err(io::Error::from_raw_os_error(hr));
        }
        let principal = match sid_principal(sid) {
            Ok(principal) => principal,
            Err(err) => {
                unsafe {
                    FreeSid(sid);
                    DeleteAppContainerProfile(name.as_ptr());
                }
                return Err(err);
            }
        };
        let profile = Self {
            name,
            sid,
            principal,
            root: root.into(),
            marker,
        };
        profile.acl(true)?;
        Ok(profile)
    }
}
impl Drop for Profile {
    fn drop(&mut self) {
        let mut clean = self.acl(false).is_ok();
        let hr = unsafe { DeleteAppContainerProfile(self.name.as_ptr()) };
        if hr < 0 {
            clean = false;
        }
        if !clean {
            self.marker.keep();
        }
        unsafe {
            FreeSid(self.sid);
        }
    }
}

struct Attributes(Vec<usize>);
impl Attributes {
    fn new(count: u32) -> io::Result<Self> {
        let mut bytes = 0;
        unsafe {
            InitializeProcThreadAttributeList(null_mut(), count, 0, &mut bytes);
            let mut raw = vec![0usize; bytes.div_ceil(size_of::<usize>())];
            check(InitializeProcThreadAttributeList(
                raw.as_mut_ptr().cast(),
                count,
                0,
                &mut bytes,
            ))?;
            Ok(Self(raw))
        }
    }
    // Values stay live in start() until CreateProcessW returns.
    unsafe fn add<T>(&mut self, key: u32, value: &T) -> io::Result<()> {
        check(UpdateProcThreadAttribute(
            self.0.as_mut_ptr().cast(),
            0,
            key as usize,
            std::ptr::from_ref(value).cast(),
            size_of_val(value),
            null_mut(),
            null(),
        ))
    }
}
impl Drop for Attributes {
    fn drop(&mut self) {
        unsafe {
            DeleteProcThreadAttributeList(self.0.as_mut_ptr().cast());
        }
    }
}

pub(super) struct Process {
    child: OwnedHandle,
    job: OwnedHandle,
    _profile: Option<Profile>,
}
impl Process {
    pub(super) fn poll(&mut self) -> io::Result<Option<i32>> {
        unsafe {
            match WaitForSingleObject(self.child.as_raw_handle(), 0) {
                WAIT_TIMEOUT => Ok(None),
                WAIT_OBJECT_0 => {
                    let mut code = 0;
                    check(GetExitCodeProcess(self.child.as_raw_handle(), &mut code))?;
                    Ok(Some(code as i32))
                }
                _ => Err(io::Error::last_os_error()),
            }
        }
    }
}
impl Drop for Process {
    fn drop(&mut self) {
        unsafe {
            TerminateJobObject(self.job.as_raw_handle(), 1);
            WaitForSingleObject(self.child.as_raw_handle(), 2000);
        }
    }
}

pub(super) fn start(req: &Request) -> io::Result<Process> {
    if let Err(err) = cleanup_stale() {
        eprintln!("prism-shell: stale sandbox cleanup: {err}");
    }
    let profile = if req.mode == Mode::Native {
        Some(Profile::new(&req.cwd)?)
    } else {
        None
    };
    let exe = system("cmd.exe");
    let app = wide(&exe);
    let mut command = wide(format!(
        "\"{}\" /d /s /c \"{}\"",
        exe.display(),
        req.command
    ));
    let cwd = wide(&req.cwd);
    let input = File::open("NUL")?;
    let handles = [
        input.as_raw_handle(),
        io::stdout().as_raw_handle(),
        io::stderr().as_raw_handle(),
    ];
    unsafe {
        let job = CreateJobObjectW(null(), null());
        if job.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = OwnedHandle::from_raw_handle(job);
        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
        limits.BasicLimitInformation.LimitFlags =
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
        limits.BasicLimitInformation.ActiveProcessLimit = 128;
        check(SetInformationJobObject(
            job.as_raw_handle(),
            JobObjectExtendedLimitInformation,
            std::ptr::from_ref(&limits).cast(),
            size_of_val(&limits) as u32,
        ))?;
        for h in handles {
            check(SetHandleInformation(
                h,
                HANDLE_FLAG_INHERIT,
                HANDLE_FLAG_INHERIT,
            ))?;
        }
        let jobs = [job.as_raw_handle()];
        let mut caps: SECURITY_CAPABILITIES = zeroed();
        let mut attrs = Attributes::new(if profile.is_some() { 3 } else { 2 })?;
        attrs.add(PROC_THREAD_ATTRIBUTE_JOB_LIST, &jobs)?;
        attrs.add(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &handles)?;
        if let Some(p) = &profile {
            caps.AppContainerSid = p.sid;
            attrs.add(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, &caps)?;
        }
        let mut start: STARTUPINFOEXW = zeroed();
        start.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
        start.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        start.StartupInfo.hStdInput = handles[0];
        start.StartupInfo.hStdOutput = handles[1];
        start.StartupInfo.hStdError = handles[2];
        start.lpAttributeList = attrs.0.as_mut_ptr().cast();
        let mut result = zeroed();
        check(CreateProcessW(
            app.as_ptr(),
            command.as_mut_ptr(),
            null(),
            null(),
            1,
            EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW,
            null(),
            cwd.as_ptr(),
            &start.StartupInfo,
            &mut result,
        ))?;
        CloseHandle(result.hThread);
        Ok(Process {
            child: OwnedHandle::from_raw_handle(result.hProcess),
            job,
            _profile: profile,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        let dir =
            std::env::temp_dir().join(format!("prism-shell-{label}-{}", Uuid::new_v4().simple()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn wait_for_exit(request: &Request) -> i32 {
        let mut process = start(request).unwrap();
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(20);
        loop {
            if let Some(code) = process.poll().unwrap() {
                return code;
            }
            assert!(
                std::time::Instant::now() < deadline,
                "sandbox process did not exit in time"
            );
            std::thread::sleep(std::time::Duration::from_millis(25));
        }
    }

    #[test]
    fn native_appcontainer_blocks_network_while_commands_run() {
        let dir = temp_dir("network");
        let workspace = dir.join("workspace");
        std::fs::create_dir_all(&workspace).unwrap();
        let curl = system("curl.exe");

        let control = Request {
            mode: Mode::Native,
            cwd: workspace.clone(),
            command: format!("\"{}\" --version > NUL", curl.display()),
            timeout_ms: 15000,
        };
        assert_eq!(wait_for_exit(&control), 0, "curl control failed");

        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        listener.set_nonblocking(true).unwrap();
        let port = listener.local_addr().unwrap().port();
        let probe = Request {
            mode: Mode::Native,
            cwd: workspace,
            command: format!(
                "\"{}\" --max-time 2 http://127.0.0.1:{port}/ > NUL 2> NUL",
                curl.display()
            ),
            timeout_ms: 15000,
        };
        assert_ne!(
            wait_for_exit(&probe),
            0,
            "network probe unexpectedly succeeded"
        );
        assert!(
            matches!(listener.accept(), Err(error) if error.kind() == std::io::ErrorKind::WouldBlock),
            "AppContainer network was unexpectedly reachable"
        );
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn active_marker_is_not_removed_by_cleanup() {
        let dir = temp_dir("active");
        let workspace = dir.join("workspace");
        std::fs::create_dir_all(&workspace).unwrap();
        let marker = Marker::create_in(&dir, "Prism.active", &workspace).unwrap();
        let path = dir.join("Prism.active.marker");
        assert!(path.exists());
        cleanup_stale_in(&dir).unwrap();
        assert!(path.exists(), "active marker was removed");
        drop(marker);
        assert!(!path.exists());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn stale_empty_marker_is_removed() {
        let dir = temp_dir("stale");
        let path = dir.join("Prism.stale.marker");
        std::fs::write(&path, b"").unwrap();
        cleanup_stale_in(&dir).unwrap();
        assert!(!path.exists());
        let _ = std::fs::remove_dir_all(dir);
    }
}
