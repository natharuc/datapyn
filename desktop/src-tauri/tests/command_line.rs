//! The real `datapyn` command, down to the Python runtime and back.

use std::{
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
};

fn datapyn(state: &std::path::Path) -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_datapyn"));
    command.env("DATAPYN_RUNTIME_STATE_PATH", state);
    command
}

#[test]
fn arguments_output_and_exit_code_cross_unchanged() {
    let state = tempfile::tempdir().unwrap();
    std::fs::write(
        state.path().join("agent_access.json"),
        r#"{"version": 1, "enabled": true, "connections": ["c1"], "locale": "en-US"}"#,
    )
    .unwrap();
    std::fs::write(
        state.path().join("connections.json"),
        r#"{"version": 1, "groups": [], "connections": [{"id": "c1", "name": "Memory", "config": {"db_type": "sqlite", "database": ":memory:"}}]}"#,
    )
    .unwrap();
    let version = datapyn(state.path()).arg("--version").output().unwrap();
    assert_eq!(
        String::from_utf8_lossy(&version.stdout).trim(),
        concat!("DataPyn ", env!("CARGO_PKG_VERSION"))
    );
    // Everything here means something to cmd or to a shell.
    let sql = r#"SELECT '%PATH% ^ & | <x> "y" $HOME \' AS "a b", 1 < 2 AS n"#;
    let query = datapyn(state.path())
        .args(["query", "Memory", sql, "--json"])
        .output()
        .unwrap();
    let answer: serde_json::Value = serde_json::from_slice(&query.stdout).unwrap();
    assert_eq!(
        answer["rows"][0][0],
        r#"%PATH% ^ & | <x> "y" $HOME \"#,
        "{}",
        String::from_utf8_lossy(&query.stderr)
    );
    assert_eq!(query.status.code(), Some(0));
    assert_eq!(
        datapyn(state.path()).status().unwrap().code(),
        Some(2),
        "a call without a command explains itself"
    );
    // A relative path belongs to the folder of the caller.
    let export = datapyn(state.path())
        .current_dir(state.path())
        .args(["export", "Memory", "one.csv", "SELECT 1 AS n"])
        .status()
        .unwrap();
    assert!(export.success() && state.path().join("one.csv").is_file());
    // An AppImage moves to its own folder before it starts the program.
    #[cfg(target_os = "linux")]
    {
        let package = std::path::Path::new(env!("CARGO_BIN_EXE_datapyn")).parent();
        let export = datapyn(state.path())
            .current_dir(package.unwrap())
            .env("PWD", state.path())
            .args(["export", "Memory", "two.csv", "SELECT 2 AS n"])
            .status()
            .unwrap();
        assert!(export.success() && state.path().join("two.csv").is_file());
    }
}

#[test]
fn an_agent_talks_to_the_mcp_server_and_its_end_ends_the_runtime() {
    let state = tempfile::tempdir().unwrap();
    let mut server = datapyn(state.path())
        .arg("mcp")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut output = BufReader::new(server.stdout.take().unwrap());
    writeln!(
        server.stdin.as_mut().unwrap(),
        r#"{{"jsonrpc":"2.0","id":1,"method":"initialize","params":{{"protocolVersion":"2025-11-25","capabilities":{{}}}}}}"#
    )
    .unwrap();
    let mut line = String::new();
    output.read_line(&mut line).unwrap();
    let answer: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_eq!(answer["result"]["serverInfo"]["name"], "datapyn");
    // Agents end a server by force. The runtime holds the other end of this
    // pipe, so it only closes when that process is gone too.
    server.kill().unwrap();
    server.wait().unwrap();
    line.clear();
    assert_eq!(output.read_line(&mut line).unwrap(), 0);
}
