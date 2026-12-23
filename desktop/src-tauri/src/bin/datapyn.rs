//! `datapyn`: the command line and the MCP server, for terminals and AI agents.

#[path = "../command_line.rs"]
mod command_line;
#[path = "../runtime_location.rs"]
mod runtime_location;
#[cfg(windows)]
#[path = "../windows_job.rs"]
mod windows_job;

fn main() {
    std::process::exit(command_line::run(std::env::args_os().skip(1)));
}
