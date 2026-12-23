//! Hand a terminal, or the pipes of an AI agent, over to the Python runtime.
//! It parses no argument: everything goes on as it came.

use crate::runtime_location::runtime_command;
use std::ffi::OsString;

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
