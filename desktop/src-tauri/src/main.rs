#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // An AppImage has a single way in, also for the command line.
    #[cfg(target_os = "linux")]
    if std::env::args_os()
        .nth(1)
        .is_some_and(|argument| argument == "--cli")
    {
        std::process::exit(datapyn_desktop_lib::command_line::run(
            std::env::args_os().skip(2),
        ));
    }
    datapyn_desktop_lib::run();
}
