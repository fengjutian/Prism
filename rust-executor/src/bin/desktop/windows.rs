use super::{Mode, Request};
use std::ffi::OsStr;
use std::fs::File;
use std::io;
use std::mem::{size_of, size_of_val, zeroed};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::ptr::{null, null_mut};
use uuid::Uuid;
use windows_sys::Win32::Foundation::*;
use windows_sys::Win32::Security::Authorization::ConvertSidToStringSidW;
use windows_sys::Win32::Security::Isolation::{
    CreateAppContainerProfile, DeleteAppContainerProfile,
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

// Each process receives a new SID. Never reuse an earlier job's project access.
struct Profile {
    name: Vec<u16>,
    sid: PSID,
    principal: String,
    root: PathBuf,
}
impl Profile {
    fn acl(&self, grant: bool) -> io::Result<()> {
        let mut cmd = Command::new(system("icacls.exe"));
        cmd.arg(&self.root);
        if grant {
            cmd.arg("/grant")
                .arg(format!("{}:(OI)(CI)M", self.principal));
        } else {
            cmd.arg("/remove:g").arg(&self.principal);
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
    fn new(root: &Path) -> io::Result<Self> {
        let name = wide(format!("Prism.{}", Uuid::new_v4().simple()));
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
        let mut profile = Self {
            name,
            sid,
            principal: String::new(),
            root: root.into(),
        };
        unsafe {
            let mut text = null_mut();
            check(ConvertSidToStringSidW(profile.sid, &mut text))?;
            let mut len = 0;
            while *text.add(len) != 0 {
                len += 1;
            }
            profile.principal = format!(
                "*{}",
                String::from_utf16_lossy(std::slice::from_raw_parts(text, len))
            );
            LocalFree(text.cast());
        }
        profile.acl(true)?;
        Ok(profile)
    }
}
impl Drop for Profile {
    fn drop(&mut self) {
        if !self.principal.is_empty() {
            if let Err(err) = self.acl(false) {
                eprintln!("prism-shell: ACL cleanup: {err}");
            }
        }
        unsafe {
            FreeSid(self.sid);
            DeleteAppContainerProfile(self.name.as_ptr());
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
