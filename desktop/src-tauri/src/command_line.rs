//! Hand a terminal, or the pipes of an AI agent, over to the Python runtime.
//! It parses no argument: everything goes on as it came.

use crate::runtime_location::runtime_command;
use std::ffi::OsString;
#[cfg(any(target_os = "linux", test))]
use std::path::{Path, PathBuf};

/// Run the command line and give back its exit code.
pub fn run(arguments: impl Iterator<Item = OsString>) -> i32 {
    let mut command = match runtime_command() {
        Ok(command) => command,
        Err(message) => {
            eprintln!("DataPyn: {message}");
            return 1;
        }
    };
    if let Ok(folder) = std::env::current_dir() {
        #[cfg(target_os = "linux")]
        let folder = match std::env::current_exe() {
            Ok(program) => caller_folder(folder, &program, std::env::var_os("PWD")),
            Err(_) => folder,
        };
        command.current_dir(folder);
    }
    command
        .arg("--cli")
        .args(arguments)
        .env("DATAPYN_TAURI_VERSION", env!("CARGO_PKG_VERSION"));
    match hand_over(command) {
        Ok(code) => code,
        Err(error) => {
            eprintln!("DataPyn: {error}");
            1
        }
    }
}

/// The files that the person names are in this folder. An AppImage moves to its
/// own folder before it starts the program, and then only PWD still tells.
#[cfg(any(target_os = "linux", test))]
fn caller_folder(current: PathBuf, program: &Path, shell: Option<OsString>) -> PathBuf {
    match shell.map(PathBuf::from) {
        Some(folder)
            if program.starts_with(&current) && folder.is_absolute() && folder.is_dir() =>
        {
            folder
        }
        _ => current,
    }
}

#[cfg(unix)]
fn hand_over(mut command: std::process::Command) -> std::io::Result<i32> {
    // The runtime takes this process over, with its signals and its exit code.
    Err(std::os::unix::process::CommandExt::exec(&mut command))
}

#[cfg(windows)]
fn hand_over(mut command: std::process::Command) -> std::io::Result<i32> {
    use windows_sys::Win32::System::Console::SetConsoleCtrlHandler;

    unsafe extern "system" fn leave_it_to_the_runtime(_event: u32) -> i32 {
        1
    }
    // Ctrl+C also reaches the runtime, which stops the query and says so.
    unsafe { SetConsoleCtrlHandler(Some(leave_it_to_the_runtime), 1) };
    let mut child = command.spawn()?;
    // An agent ends its servers by force. The runtime must not outlive this.
    let _job = crate::windows_job::Job::assign(&child).ok();
    Ok(child.wait()?.code().unwrap_or(1))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn relative_paths_belong_to_the_caller_even_from_an_app_image() {
        let (person, package) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
        let (person, inside) = (person.path().to_path_buf(), package.path().join("usr"));
        let program = inside.join("bin/datapyn-desktop");
        let folder = |current: &Path, shell: Option<&str>| {
            caller_folder(current.to_path_buf(), &program, shell.map(OsString::from))
        };
        assert_eq!(folder(&inside, person.to_str()), person);
        // Elsewhere the current folder is the right one, and PWD may be old.
        assert_eq!(folder(&person, package.path().to_str()), person);
        for unusable in [None, Some("."), Some("/no/such/folder")] {
            assert_eq!(folder(&inside, unusable), inside);
        }
    }
}
