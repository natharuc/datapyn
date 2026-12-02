//! The native host only supervises Python and routes commands/events.
//! User code and DataFrames never execute in a WebView or the Rust event loop.

use serde_json::{json, Value};
use std::{
    collections::HashMap,
    io::{BufRead, BufReader, Write},
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
use tauri::{Emitter, Manager};
use tokio::sync::oneshot;

#[path = "runtime_lifecycle.rs"]
mod lifecycle;
use lifecycle::RuntimeLifecycle;

const REQUEST_TIMEOUT: Duration = Duration::from_secs(120);
// Match the Python supervisor limit and reject before writing to its pipe.
const MAX_REQUEST_BYTES: usize = 24 * 1024 * 1024;
#[derive(Debug, Clone, serde::Serialize)]
pub struct RuntimeRequestError {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub details: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error_info: Option<Value>,
}

impl From<String> for RuntimeRequestError {
    fn from(message: String) -> Self {
        Self {
            code: "runtime_error".into(),
            message,
            details: None,
            error_info: None,
        }
    }
}

impl From<&str> for RuntimeRequestError {
    fn from(message: &str) -> Self {
        message.to_owned().into()
    }
}

impl std::fmt::Display for RuntimeRequestError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str(&self.message)
    }
}

impl std::ops::Deref for RuntimeRequestError {
    type Target = str;
    fn deref(&self) -> &str {
        &self.message
    }
}

type Pending = Arc<Mutex<HashMap<u64, oneshot::Sender<Result<Value, RuntimeRequestError>>>>>;

fn request_timeout() -> RuntimeRequestError {
    "Python request timed out; the execution may still be running. Use Cancel to stop it.".into()
}

fn startup_timeout(timeout: Duration) -> RuntimeRequestError {
    RuntimeRequestError {
        code: "runtime_startup_timeout".into(),
        message: "O ambiente Python não respondeu durante a inicialização. Tente novamente para reiniciá-lo.".into(),
        details: Some(json!({"startup_stage":"handshake","timeout_ms":timeout.as_millis()})),
        error_info: None,
    }
}

async fn wait_for_response(
    method: &str,
    deadline: tokio::time::Instant,
    receiver: oneshot::Receiver<Result<Value, RuntimeRequestError>>,
) -> Result<Value, RuntimeRequestError> {
    // Large files and database uploads can legitimately take hours. They have
    // operation IDs, progress and explicit cancellation. A transport write is
    // still bounded above; disconnecting Python fails every pending receiver.
    if matches!(method, "data.import" | "result.export_table") {
        return receiver
            .await
            .unwrap_or_else(|_| Err("Python runtime disconnected".into()));
    }
    match tokio::time::timeout_at(deadline, receiver).await {
        Ok(Ok(result)) => result,
        Ok(Err(_)) => Err("Python runtime disconnected".into()),
        Err(_) => Err(request_timeout()),
    }
}

#[derive(Default)]
pub struct Backend {
    client: Mutex<Option<Arc<RuntimeClient>>>,
}

impl Backend {
    pub async fn request(
        &self,
        app: tauri::AppHandle,
        method: String,
        params: Value,
    ) -> Result<Value, RuntimeRequestError> {
        self.request_with(method, params, || RuntimeClient::start(app))
            .await
    }

    // Keep the exact native validation/routing path testable without opening a
    // WebView. Production and headless transport acceptance share this boundary.
    async fn request_with(
        &self,
        method: String,
        params: Value,
        start: impl FnOnce() -> Result<RuntimeClient, String> + Send,
    ) -> Result<Value, RuntimeRequestError> {
        if !allowed_method(&method) {
            return Err(format!("Unsupported runtime method: {method}").into());
        }
        if !params.is_object() {
            return Err("Runtime parameters must be an object".into());
        }
        let client = {
            let mut current = self
                .client
                .lock()
                .map_err(|_| "Runtime state unavailable")?;
            if current
                .as_ref()
                .is_some_and(|client| client.lifecycle.is_closed())
            {
                current.take();
            }
            if current.is_none() {
                *current = Some(Arc::new(start()?));
            }
            Arc::clone(current.as_ref().ok_or("Runtime failed to start")?)
        };
        client.request(method, params).await
    }

    pub async fn restart_startup(&self) -> Result<bool, String> {
        let previous = {
            let mut current = self
                .client
                .lock()
                .map_err(|_| "Runtime state unavailable")?;
            if current
                .as_ref()
                .is_some_and(|client| client.lifecycle.abort_startup())
            {
                current.take()
            } else {
                None
            }
        };
        if let Some(client) = previous {
            tauri::async_runtime::spawn_blocking(move || client.stop())
                .await
                .map_err(|error| error.to_string())?;
            Ok(true)
        } else {
            Ok(false)
        }
    }

    pub fn shutdown(&self) {
        if let Ok(mut current) = self.client.lock() {
            if let Some(client) = current.take() {
                client.stop();
            }
        }
    }
}

fn allowed_method(method: &str) -> bool {
    matches!(
        method,
        "system.info"
            | "system.activity"
            | "system.flush_workspace"
            | "session.create"
            | "session.close"
            | "connection.connect"
            | "connection.recover"
            | "telemetry.settings.get"
            | "telemetry.settings.set"
            | "telemetry.event"
            | "telemetry.client"
            | "schema.get"
            | "execution.run"
            | "execution.review"
            | "execution.cancel"
            | "result.page"
            | "result.column_values"
            | "result.release"
            | "workspace.read"
            | "workspace.write"
            | "connections.list"
            | "connections.save"
            | "connections.delete"
            | "connections.clone"
            | "connections.move"
            | "connections.reorder"
            | "connections.import"
            | "connections.export"
            | "groups.save"
            | "groups.delete"
            | "connection.disconnect"
            | "explorer.list"
            | "explorer.details"
            | "explorer.query"
            | "explorer.use_database"
            | "language.prepare"
            | "language.complete"
            | "language.cancel"
            | "language.format"
            | "language.diagnostics"
            | "parameters.scan"
            | "connection.test"
            | "connection.test_cancel"
            | "ssh.host_key.trust"
            | "ssh.tunnels.list"
            | "ssh.tunnels.save"
            | "ssh.tunnels.delete"
            | "ssh.tunnels.test"
            | "connection.idle_timeout"
            | "data.import"
            | "data.import_cancel"
            | "variable.inspect"
            | "variable.delete"
            | "variable.archive.list"
            | "variable.archive.export"
            | "variable.archive.import"
            | "result.export"
            | "result.export_text"
            | "result.export_cancel"
            | "result.summary"
            | "result.chart"
            | "result.chart_export"
            | "result.artifact_write"
            | "result.export_table"
            | "document.read"
            | "document.script_export"
            | "packages.list"
            | "packages.search"
            | "packages.install"
            | "packages.update"
            | "packages.uninstall"
            | "packages.sources"
            | "pynia.catalog"
            | "pynia.state"
            | "pynia.select_agent"
            | "pynia.prompt"
            | "pynia.cancel"
            | "pynia.clear"
            | "pynia.config"
            | "pynia.answer_permission"
            | "pynia.attach"
            | "pynia.tool_reply"
            | "pynia.authenticate"
            | "pynia.inline"
            | "pynia.install"
            | "notifications.settings.get"
            | "notifications.settings.set"
            | "notifications.evaluate"
            | "notifications.send"
            | "notifications.test"
            | "snapshot.settings.get"
            | "snapshot.settings.set"
            | "transactions.settings.get"
            | "transactions.settings.set"
            | "sql.safety.settings.get"
            | "sql.safety.settings.set"
            | "snapshot.list"
            | "snapshot.save"
            | "snapshot.restore"
            | "snapshot.delete"
            | "workspace.profiles.list"
            | "workspace.profiles.create"
            | "workspace.profiles.rename"
            | "workspace.profiles.clone"
            | "workspace.profiles.delete"
            | "workspace.profiles.restore"
            | "workspace.profiles.select"
            | "workspace.profiles.state"
            | "workspace.profiles.save"
            | "workspace.profiles.patch"
            | "configurations.inspect"
            | "configurations.defaults.get"
            | "configurations.import"
            | "configurations.export"
            | "diagnostics.info"
            | "diagnostics.save"
    )
}

struct RuntimeClient {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    pending: Pending,
    next_id: AtomicU64,
    lifecycle: Arc<RuntimeLifecycle>,
    #[cfg(windows)]
    _job: windows_job::Job,
    #[cfg(test)]
    _test_storage: Option<tempfile::TempDir>,
}

impl RuntimeClient {
    fn start(app: tauri::AppHandle) -> Result<Self, String> {
        let mut command = runtime_command()?;
        let state = app
            .path()
            .app_local_data_dir()
            .map_err(|error| error.to_string())?;
        configure_app_storage(&mut command, &state);
        Self::start_command(command, move |message| {
            let _ = app.emit("runtime-event", message);
        })
    }

    #[cfg(test)]
    fn start_with_events(emit: impl Fn(Value) + Send + 'static) -> Result<Self, String> {
        let storage = tempfile::Builder::new()
            .prefix("datapyn-native-test-")
            .tempdir()
            .map_err(|error| error.to_string())?;
        let mut command = runtime_command()?;
        configure_app_storage(&mut command, storage.path());
        command.env("DATAPYN_SNAPSHOT_ROOT", storage.path().join("snapshots"));
        let mut client = Self::start_command(command, emit)?;
        // Parallel transport tests must never share the user's profile. Keep
        // the directory alive until the owned broker has been stopped.
        client._test_storage = Some(storage);
        Ok(client)
    }

    fn start_command(
        mut command: Command,
        emit: impl Fn(Value) + Send + 'static,
    ) -> Result<Self, String> {
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000); // CREATE_NO_WINDOW
        }
        let mut child = command.spawn().map_err(|error| {
            format!("Unable to start Python runtime: {error}. Run the desktop development setup.")
        })?;
        #[cfg(windows)]
        let job = match windows_job::Job::assign(&child) {
            Ok(job) => job,
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error);
            }
        };
        let stdin = child.stdin.take().ok_or("Python stdin unavailable")?;
        let stdout = child.stdout.take().ok_or("Python stdout unavailable")?;
        let stderr = child.stderr.take().ok_or("Python stderr unavailable")?;
        let pending: Pending = Arc::new(Mutex::new(HashMap::new()));
        let lifecycle = Arc::new(RuntimeLifecycle::default());
        let reader_pending = Arc::clone(&pending);
        let reader_lifecycle = Arc::clone(&lifecycle);
        thread::spawn(move || {
            for line in BufReader::new(stdout).lines() {
                let Ok(line) = line else { break };
                match serde_json::from_str::<Value>(&line) {
                    Ok(message) => {
                        if let Some(id) = message.get("id").and_then(Value::as_u64) {
                            let sender = reader_pending
                                .lock()
                                .ok()
                                .and_then(|mut map| map.remove(&id));
                            if let Some(sender) = sender {
                                let result = decode_response(&message);
                                let _ = sender.send(result);
                            }
                        } else if message.get("event").and_then(Value::as_str).is_some() {
                            emit(message);
                        }
                    }
                    Err(_) => {
                        // Never treat stdout text as a response or executable content.
                        eprintln!("DataPyn runtime emitted an invalid protocol message");
                    }
                }
            }
            reader_lifecycle.close();
            fail_pending(&reader_pending, "Python runtime disconnected");
            // Initial callers receive their request error directly. A late EOF
            // from a discarded startup attempt must not invalidate its retry.
            if reader_lifecycle.has_completed_startup() {
                emit(
                    json!({"event":"backend.exited", "payload":{"message":"Python runtime disconnected"}}),
                );
            }
        });
        thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                eprintln!("DataPyn runtime: {line}");
            }
        });
        Ok(Self {
            child: Mutex::new(Some(child)),
            stdin: Mutex::new(Some(stdin)),
            pending,
            next_id: AtomicU64::new(1),
            lifecycle,
            #[cfg(windows)]
            _job: job,
            #[cfg(test)]
            _test_storage: None,
        })
    }

    async fn request(
        self: &Arc<Self>,
        method: String,
        params: Value,
    ) -> Result<Value, RuntimeRequestError> {
        self.request_with_timeout(method, params, REQUEST_TIMEOUT)
            .await
    }

    async fn request_with_timeout(
        self: &Arc<Self>,
        method: String,
        params: Value,
        timeout: Duration,
    ) -> Result<Value, RuntimeRequestError> {
        if self.lifecycle.is_closed() {
            return Err("Python runtime disconnected".into());
        }
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let mut bytes = serde_json::to_vec(&json!({"id":id,"method":method,"params":params}))
            .map_err(|error| error.to_string())?;
        if bytes.len() + 1 > MAX_REQUEST_BYTES {
            return Err("Runtime request exceeds 24 MiB".into());
        }
        bytes.push(b'\n');
        let (sender, receiver) = oneshot::channel();
        self.pending
            .lock()
            .map_err(|_| "Runtime requests unavailable")?
            .insert(id, sender);
        let deadline = tokio::time::Instant::now() + timeout;
        let writer = Arc::clone(self);
        let write_task = tauri::async_runtime::spawn_blocking(move || {
            let mut input = writer
                .stdin
                .lock()
                .map_err(|_| "Python input unavailable")?;
            let stdin = input.as_mut().ok_or("Python runtime stopped")?;
            stdin
                .write_all(&bytes)
                .and_then(|_| stdin.flush())
                .map_err(|error| error.to_string())
        });
        let write_result = match tokio::time::timeout_at(deadline, write_task).await {
            Ok(result) => result.unwrap_or_else(|error| Err(error.to_string())),
            Err(_) => {
                // A stalled transport cannot deliver a later Cancel command.
                // Stop the broker without waiting on the blocked stdin mutex.
                self.lifecycle.close();
                let stalled = Arc::clone(self);
                let _ = tauri::async_runtime::spawn_blocking(move || stalled.stop()).await;
                Err(
                    "Python transport stalled; the runtime was stopped. Reconnect the runtime."
                        .into(),
                )
            }
        };
        if let Err(error) = write_result {
            if let Ok(mut pending) = self.pending.lock() {
                pending.remove(&id);
            }
            return Err(error.into());
        }
        let response = if method == "system.info" {
            self.wait_for_startup(deadline, receiver, timeout).await
        } else {
            wait_for_response(&method, deadline, receiver).await
        };
        if response.is_err() {
            if let Ok(mut pending) = self.pending.lock() {
                pending.remove(&id);
            }
        }
        response
    }

    async fn wait_for_startup(
        self: &Arc<Self>,
        deadline: tokio::time::Instant,
        receiver: oneshot::Receiver<Result<Value, RuntimeRequestError>>,
        timeout: Duration,
    ) -> Result<Value, RuntimeRequestError> {
        match tokio::time::timeout_at(deadline, receiver).await {
            Ok(Ok(Ok(value))) => {
                let supported = value.get("protocol_version").and_then(Value::as_u64) == Some(1);
                if self.lifecycle.is_closed() || (supported && !self.lifecycle.complete_startup()) {
                    Err("Python runtime stopped".into())
                } else {
                    // The interface reports incompatible/malformed metadata;
                    // it must not make this process ineligible for a retry.
                    Ok(value)
                }
            }
            Ok(Ok(Err(error))) => Err(error),
            Ok(Err(_)) => Err("Python runtime disconnected".into()),
            // A slow first extraction may still finish. Only the explicit
            // splash retry discards an unready process, never this deadline.
            Err(_) if self.lifecycle.is_starting() => Err(startup_timeout(timeout)),
            Err(_) => {
                Err("A consulta ao ambiente Python excedeu o tempo limite. Tente novamente.".into())
            }
        }
    }

    fn stop(&self) {
        self.lifecycle.close();
        // write_all may hold this lock while the broker stops reading. Never
        // wait for it here: killing the child below also releases that writer.
        if let Ok(mut input) = self.stdin.try_lock() {
            input.take();
        }
        fail_pending(&self.pending, "Python runtime stopped");
        if let Ok(mut process) = self.child.lock() {
            if let Some(mut child) = process.take() {
                let deadline = Instant::now() + Duration::from_secs(3);
                loop {
                    match child.try_wait() {
                        Ok(Some(_)) => break,
                        _ if Instant::now() < deadline => thread::sleep(Duration::from_millis(20)),
                        _ => {
                            #[cfg(windows)]
                            self._job.terminate();
                            let _ = child.kill();
                            let _ = child.wait();
                            break;
                        }
                    }
                }
            }
        }
        // A descendant may retain the pipe even after the supervisor exits.
        // Terminate the group explicitly; a blocked writer holds an Arc and
        // would otherwise postpone the job handle's Drop indefinitely.
        #[cfg(windows)]
        self._job.terminate();
    }
}

impl Drop for RuntimeClient {
    fn drop(&mut self) {
        self.stop();
    }
}

fn decode_response(message: &Value) -> Result<Value, RuntimeRequestError> {
    if let Some(error) = message.get("error") {
        Err(RuntimeRequestError {
            code: error
                .get("code")
                .and_then(Value::as_str)
                .unwrap_or("runtime_error")
                .to_owned(),
            message: error
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("Python request failed")
                .to_owned(),
            details: error
                .get("details")
                .filter(|value| value.is_object())
                .cloned(),
            error_info: error
                .get("error_info")
                .filter(|value| value.is_object())
                .cloned(),
        })
    } else {
        message
            .get("result")
            .cloned()
            .ok_or_else(|| RuntimeRequestError::from("Python response missing result"))
    }
}

fn fail_pending(pending: &Pending, error: &str) {
    if let Ok(mut map) = pending.lock() {
        for (_, sender) in map.drain() {
            let _ = sender.send(Err(error.into()));
        }
    }
}

fn runtime_command() -> Result<Command, String> {
    #[cfg(debug_assertions)]
    {
        use std::path::{Path, PathBuf};
        let repo = std::env::var_os("DATAPYN_REPO_ROOT")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                Path::new(env!("CARGO_MANIFEST_DIR"))
                    .join("../..")
                    .to_path_buf()
            });
        let python = std::env::var_os("DATAPYN_RUNTIME_PYTHON")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                repo.join(if cfg!(windows) {
                    ".venv/Scripts/python.exe"
                } else {
                    ".venv/bin/python"
                })
            });
        if !python.is_file() {
            return Err(format!(
                "Python environment not found at {}. Run uv sync --dev in the repository.",
                python.display()
            ));
        }
        let mut command = Command::new(python);
        command.args(["-u", "-m", "datapyn_runtime"]);
        command.current_dir(&repo);
        let mut paths = vec![repo.join("source")];
        if let Some(existing) = std::env::var_os("PYTHONPATH") {
            paths.extend(std::env::split_paths(&existing));
        }
        command.env(
            "PYTHONPATH",
            std::env::join_paths(paths).map_err(|error| error.to_string())?,
        );
        command.env("PYTHONUTF8", "1");
        Ok(command)
    }
    #[cfg(not(debug_assertions))]
    {
        let executable = std::env::current_exe().map_err(|error| error.to_string())?;
        let parent = executable
            .parent()
            .ok_or("Desktop executable directory unavailable")?;
        let runtime = parent.join(if cfg!(windows) {
            "datapyn-runtime.exe"
        } else {
            "datapyn-runtime"
        });
        if !runtime.is_file() {
            return Err(
                "Bundled Python runtime is missing. Build with the sidecar bundle configuration."
                    .into(),
            );
        }
        let mut command = Command::new(runtime);
        command.env_remove("PYTHONHOME").env_remove("PYTHONPATH");
        command.env("PYTHONUTF8", "1");
        Ok(command)
    }
}

fn configure_app_storage(command: &mut Command, state: &std::path::Path) {
    // Never inherit a PyQt workspace or a development profile from the shell.
    // The broker selects individual Tauri profiles underneath this directory.
    command
        .env("DATAPYN_RUNTIME_STATE_PATH", state)
        .env("DATAPYN_RUNTIME_DATA_DIR", state)
        .env_remove("DATAPYN_WORKSPACE_PATH")
        .env_remove("DATAPYN_SNAPSHOT_ROOT")
        .env("DATAPYN_TAURI_VERSION", env!("CARGO_PKG_VERSION"));
}

#[cfg(test)]
mod storage_tests {
    use super::*;

    #[test]
    fn app_storage_does_not_inherit_other_products_or_profiles() {
        let mut command = Command::new("runtime");
        command.env("DATAPYN_WORKSPACE_PATH", "legacy-workspace");
        command.env("DATAPYN_SNAPSHOT_ROOT", "legacy-cache");
        configure_app_storage(&mut command, std::path::Path::new("tauri-data"));
        let values: std::collections::HashMap<_, _> = command.get_envs().collect();
        assert_eq!(values[std::ffi::OsStr::new("DATAPYN_WORKSPACE_PATH")], None);
        assert_eq!(values[std::ffi::OsStr::new("DATAPYN_SNAPSHOT_ROOT")], None);
        assert_eq!(
            values[std::ffi::OsStr::new("DATAPYN_RUNTIME_STATE_PATH")],
            Some(std::ffi::OsStr::new("tauri-data"))
        );
        assert_eq!(
            values[std::ffi::OsStr::new("DATAPYN_TAURI_VERSION")],
            Some(std::ffi::OsStr::new(env!("CARGO_PKG_VERSION")))
        );
    }
}

#[cfg(windows)]
mod windows_job {
    use std::{mem, os::windows::io::AsRawHandle, process::Child, ptr};
    use windows_sys::Win32::{
        Foundation::{CloseHandle, HANDLE},
        System::JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
    };

    pub struct Job(HANDLE);
    // Windows job handles are process-wide and may be closed from any thread.
    // The handle is owned by this object and remains valid until Drop.
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}
    impl Job {
        pub fn terminate(&self) {
            unsafe {
                let _ = TerminateJobObject(self.0, 1);
            }
        }

        pub fn assign(child: &Child) -> Result<Self, String> {
            unsafe {
                let handle = CreateJobObjectW(ptr::null(), ptr::null());
                if handle.is_null() {
                    return Err(format!(
                        "Unable to create runtime process group: {}",
                        std::io::Error::last_os_error()
                    ));
                }
                let job = Self(handle);
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                if SetInformationJobObject(
                    handle,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const _,
                    mem::size_of_val(&info) as u32,
                ) == 0
                    || AssignProcessToJobObject(handle, child.as_raw_handle()) == 0
                {
                    return Err(format!(
                        "Unable to supervise runtime process group: {}",
                        std::io::Error::last_os_error()
                    ));
                }
                Ok(job)
            }
        }
    }
    impl Drop for Job {
        fn drop(&mut self) {
            unsafe {
                CloseHandle(self.0);
            }
        }
    }
}

#[cfg(test)]
#[path = "runtime_startup_tests.rs"]
mod startup_tests;

#[cfg(test)]
mod tests {
    use super::*;

    fn request(client: &Arc<RuntimeClient>, method: &str, params: Value) -> Value {
        tauri::async_runtime::block_on(client.request(method.into(), params)).unwrap()
    }

    fn event(
        events: &std::sync::mpsc::Receiver<Value>,
        name: &str,
        execution_id: Option<&str>,
    ) -> Value {
        event_matching(events, |message| {
            message["event"] == name
                && execution_id.map_or(true, |id| message["payload"]["execution_id"] == id)
        })
    }

    fn event_matching(
        events: &std::sync::mpsc::Receiver<Value>,
        matches: impl Fn(&Value) -> bool,
    ) -> Value {
        let deadline = Instant::now() + Duration::from_secs(30);
        loop {
            let message = events
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("Python event deadline exceeded");
            if matches(&message) {
                return message["payload"].clone();
            }
        }
    }

    #[test]
    fn real_python_transport_preserves_sql_python_and_session_isolation() {
        let (sender, events) = std::sync::mpsc::channel();
        let client = Arc::new(
            RuntimeClient::start_with_events(move |message| {
                let _ = sender.send(message);
            })
            .unwrap(),
        );
        assert_eq!(
            request(&client, "system.info", json!({}))["protocol_version"],
            1
        );
        let first = request(&client, "session.create", json!({}))["session_id"].clone();
        request(
            &client,
            "connection.connect",
            json!({"session_id":first,"config":{"db_type":"sqlite","database":":memory:"}}),
        );
        request(
            &client,
            "execution.run",
            json!({"session_id":first,"execution_id":"sql","language":"sql","code":"SELECT 21 AS value","variable_name":"df"}),
        );
        assert_eq!(
            event(&events, "execution.finished", Some("sql"))["status"],
            "succeeded"
        );
        request(
            &client,
            "execution.run",
            json!({"session_id":first,"execution_id":"python","language":"python","code":"df.assign(value=df.value * 2)"}),
        );
        let finished = event(&events, "execution.finished", Some("python"));
        assert_eq!(finished["status"], "succeeded");
        let handle = finished["results"][0]["result_id"].clone();
        let page = request(
            &client,
            "result.page",
            json!({"session_id":first,"result_id":handle,"offset":0,"limit":10}),
        );
        assert_eq!(page["rows"][0][0], 42);
        let suggestions = request(
            &client,
            "result.column_values",
            json!({"session_id":first,"result_id":handle,"column":"value"}),
        );
        assert_eq!(suggestions["values"], json!([42]));
        assert_eq!(suggestions["kind"], "number");

        let second = request(&client, "session.create", json!({}))["session_id"].clone();
        request(
            &client,
            "execution.run",
            json!({"session_id":first,"execution_id":"loop","language":"python","code":"while True:\n    pass"}),
        );
        event(&events, "execution.started", Some("loop"));
        request(
            &client,
            "execution.run",
            json!({"session_id":second,"execution_id":"independent","language":"python","code":"pd.DataFrame({'value': [7]})"}),
        );
        assert_eq!(
            event(&events, "execution.finished", Some("independent"))["status"],
            "succeeded"
        );
        request(
            &client,
            "execution.cancel",
            json!({"session_id":first,"execution_id":"loop"}),
        );
        assert_eq!(
            event(&events, "session.reset", None)["namespace_lost"],
            true
        );
        request(
            &client,
            "execution.run",
            json!({"session_id":first,"execution_id":"recovered","language":"python","code":"pd.DataFrame({'value': [9]})"}),
        );
        assert_eq!(
            event(&events, "execution.finished", Some("recovered"))["status"],
            "succeeded"
        );
        assert!(tauri::async_runtime::block_on(client.request(
            "result.page".into(),
            json!({"session_id":first,"result_id":handle,"offset":0,"limit":10})
        ))
        .is_err());
        client.stop();
    }

    #[test]
    fn native_boundary_requires_review_before_destructive_sql() {
        let backend = Backend::default();
        let (sender, events) = std::sync::mpsc::channel();
        let request = |method: &str, params: Value| {
            let sender = sender.clone();
            tauri::async_runtime::block_on(backend.request_with(method.into(), params, move || {
                RuntimeClient::start_with_events(move |message| {
                    let _ = sender.send(message);
                })
            }))
        };
        let session = request("session.create", json!({})).unwrap()["session_id"].clone();
        assert_eq!(
            request("sql.safety.settings.get", json!({})).unwrap()["confirm_destructive_sql"],
            true
        );
        request(
            "sql.safety.settings.set",
            json!({"confirm_destructive_sql":true}),
        )
        .unwrap();
        request(
            "connection.connect",
            json!({"session_id":session,"config":{"db_type":"sqlite","database":":memory:"}}),
        )
        .unwrap();
        request("execution.run", json!({"session_id":session,"execution_id":"seed-safety","language":"sql","code":"CREATE TABLE safety_sample(value INTEGER); INSERT INTO safety_sample VALUES (1),(2)"})).unwrap();
        assert_eq!(
            event(&events, "execution.finished", Some("seed-safety"))["status"],
            "succeeded"
        );
        let mut params = json!({"session_id":session,"execution_id":"delete-safety","language":"sql","code":"DELETE FROM safety_sample WHERE value=1"});
        let denied = request("execution.run", params.clone()).unwrap_err();
        assert_eq!(denied.code, "destructive_sql_confirmation_required");
        let review = request("execution.review", params.clone()).unwrap();
        assert_eq!(review["confirmation_required"], true);
        assert_eq!(review["risks"][0]["has_where"], true);
        params["confirmation_token"] = review["confirmation_token"].clone();
        request("execution.run", params.clone()).unwrap();
        assert_eq!(
            event(&events, "execution.finished", Some("delete-safety"))["status"],
            "succeeded"
        );
        assert_eq!(
            request("execution.run", params).unwrap_err().code,
            "destructive_sql_confirmation_required"
        );
        request("execution.run", json!({"session_id":session,"execution_id":"check-safety","language":"sql","code":"SELECT value FROM safety_sample"})).unwrap();
        let finished = event(&events, "execution.finished", Some("check-safety"));
        let page = request("result.page", json!({"session_id":session,"result_id":finished["results"][0]["result_id"],"offset":0,"limit":10})).unwrap();
        assert_eq!(page["rows"], json!([[2]]));
        backend.shutdown();
    }

    #[test]
    fn native_boundary_prepares_and_publishes_sql_metadata() {
        let backend = Backend::default();
        let (sender, events) = std::sync::mpsc::channel();
        let request = |method: &str, params: Value| {
            let sender = sender.clone();
            tauri::async_runtime::block_on(backend.request_with(method.into(), params, move || {
                RuntimeClient::start_with_events(move |message| {
                    let _ = sender.send(message);
                })
            }))
            .unwrap()
        };
        let session = request("session.create", json!({}))["session_id"].clone();
        request(
            "connection.connect",
            json!({"session_id":session,"config":{"db_type":"sqlite","database":":memory:"}}),
        );
        request(
            "execution.run",
            json!({"session_id":session,"execution_id":"create-completion-table","language":"sql","code":"CREATE TABLE customers (customer_id INTEGER, customer_name TEXT);"}),
        );
        assert_eq!(
            event(
                &events,
                "execution.finished",
                Some("create-completion-table")
            )["status"],
            "succeeded"
        );
        // Discard execution/connection metadata so only a new native prepare
        // request can satisfy the following acceptance assertions.
        while events.try_recv().is_ok() {}
        let prepared = request(
            "language.prepare",
            json!({"session_id":session,"database":":memory:","code":"SELECT c. FROM customers c","refresh":true}),
        );
        assert_eq!(prepared["status"], "queued");
        let metadata = event_matching(&events, |message| {
            message["event"] == "language.context_updated"
                && message["payload"]["metadata_state"] == "ready"
                && message["payload"]["requested_scope"]["database"] == ":memory:"
        });
        assert_eq!(metadata["metadata_state"], "ready");
        assert_eq!(metadata["requested_scope"]["database"], ":memory:");
        let table = metadata["schema_snapshot"]["tables"]
            .as_array()
            .unwrap()
            .iter()
            .find(|table| table["name"] == "customers")
            .unwrap();
        let key = table["key"].as_str().unwrap();
        let columns = metadata["schema_snapshot"]["columns"][key]
            .as_array()
            .unwrap();
        assert!(columns
            .iter()
            .any(|column| column["name"] == "customer_name"));
        assert!(tauri::async_runtime::block_on(backend.request_with(
            "shell.execute".into(),
            json!({}),
            || panic!("invalid methods must not start a runtime")
        ))
        .is_err());
        backend.shutdown();
    }

    #[test]
    fn shutdown_does_not_wait_for_a_held_input_mutex() {
        let client = Arc::new(RuntimeClient::start_with_events(|_| {}).unwrap());
        let held = Arc::clone(&client);
        let (ready, waiting) = std::sync::mpsc::channel();
        let (release, released) = std::sync::mpsc::channel();
        let writer = thread::spawn(move || {
            let _input = held.stdin.lock().unwrap();
            ready.send(()).unwrap();
            let _ = released.recv_timeout(Duration::from_secs(8));
        });
        waiting.recv_timeout(Duration::from_secs(5)).unwrap();
        let started = Instant::now();
        client.stop();
        let elapsed = started.elapsed();
        let _ = release.send(());
        writer.join().unwrap();
        assert!(
            elapsed < Duration::from_secs(5),
            "shutdown waited for input: {elapsed:?}"
        );
        assert!(client.child.lock().unwrap().is_none());
    }

    #[test]
    fn large_data_operations_can_finish_after_the_normal_request_deadline() {
        tauri::async_runtime::block_on(async {
            for method in ["data.import", "result.export_table"] {
                let (sender, receiver) = oneshot::channel();
                let deadline = tokio::time::Instant::now() + Duration::from_millis(10);
                let producer = tokio::spawn(async move {
                    tokio::time::sleep(Duration::from_millis(30)).await;
                    sender.send(Ok(json!({"rows": 1_000_000}))).unwrap();
                });
                assert_eq!(
                    wait_for_response(method, deadline, receiver).await.unwrap()["rows"],
                    1_000_000
                );
                producer.await.unwrap();
            }
            let (sender, receiver) = oneshot::channel();
            let result = wait_for_response(
                "system.info",
                tokio::time::Instant::now() + Duration::from_millis(10),
                receiver,
            )
            .await;
            assert!(result.unwrap_err().contains("timed out"));
            drop(sender);
        });
    }

    #[test]
    fn pending_imports_surface_cancellation_and_disconnection_without_a_timeout() {
        tauri::async_runtime::block_on(async {
            let (sender, receiver) = oneshot::channel();
            sender.send(Err("Import cancelled".into())).unwrap();
            assert_eq!(
                wait_for_response("data.import", tokio::time::Instant::now(), receiver)
                    .await
                    .unwrap_err()
                    .message,
                "Import cancelled"
            );
            let (sender, receiver) = oneshot::channel();
            drop(sender);
            assert!(wait_for_response(
                "result.export_table",
                tokio::time::Instant::now(),
                receiver
            )
            .await
            .unwrap_err()
            .contains("disconnected"));
        });
    }

    #[test]
    fn malformed_and_error_responses_do_not_become_success() {
        assert_eq!(
            decode_response(&json!({"result":{"ok":true}})).unwrap(),
            json!({"ok":true})
        );
        assert!(decode_response(&json!({"id":1})).is_err());
        assert_eq!(
            decode_response(&json!({"error":{"message":"invalid session"}}))
                .unwrap_err()
                .message,
            "invalid session"
        );
    }

    #[test]
    fn structured_host_key_errors_survive_the_native_bridge() {
        let details = json!({"host":"ssh.example","port":22,"fingerprint":"SHA256:test","public_key":"public-only","key_type":"ssh-ed25519"});
        let error = decode_response(&json!({"error":{"code":"ssh_host_key_unknown","message":"Confirm the SSH host key","details":details}})).unwrap_err();
        let encoded = serde_json::to_value(error).unwrap();
        assert_eq!(encoded["code"], "ssh_host_key_unknown");
        assert_eq!(encoded["details"], details);
        let plain =
            decode_response(&json!({"error":{"message":"{\"code\":\"ssh_host_key_unknown\"}"}}))
                .unwrap_err();
        assert_eq!(plain.code, "runtime_error");
        assert!(plain.details.is_none());
        assert!(allowed_method("ssh.host_key.trust"));
        assert!(allowed_method("ssh.tunnels.list"));
        assert!(allowed_method("ssh.tunnels.save"));
        assert!(allowed_method("ssh.tunnels.delete"));
        assert!(allowed_method("ssh.tunnels.test"));
        assert!(!allowed_method("ssh.tunnels.exec"));
        assert!(!allowed_method("ssh.exec"));
    }
    #[test]
    fn actionable_error_summaries_survive_the_native_bridge() {
        let info = json!({"category":"permission","title":"Acesso negado","message":"Sem permissão para acessar o banco.","technical_details":"SQLSTATE 08004; provider 4060"});
        let error = decode_response(&json!({"error":{"code":"operation_failed","message":"Sem permissão para acessar o banco.","error_info":info}})).unwrap_err();
        let encoded = serde_json::to_value(error).unwrap();
        assert_eq!(encoded["error_info"], info);
        assert_eq!(encoded["message"], "Sem permissão para acessar o banco.");
        let malformed =
            decode_response(&json!({"error":{"message":"failed","error_info":"not an object"}}))
                .unwrap_err();
        assert!(malformed.error_info.is_none());
        assert!(RuntimeRequestError::from("host unavailable")
            .error_info
            .is_none());
    }
    #[test]
    fn native_bridge_only_exposes_runtime_contract() {
        assert!(allowed_method("execution.cancel"));
        assert!(allowed_method("execution.review"));
        assert!(allowed_method("connection.recover"));
        assert!(allowed_method("telemetry.settings.get"));
        assert!(allowed_method("telemetry.settings.set"));
        assert!(allowed_method("telemetry.event"));
        assert!(allowed_method("telemetry.client"));
        assert!(!allowed_method("telemetry.export"));
        assert!(allowed_method("language.cancel"));
        assert!(allowed_method("language.prepare"));
        assert!(allowed_method("workspace.read"));
        assert!(allowed_method("result.export_text"));
        assert!(allowed_method("result.column_values"));
        assert!(allowed_method("result.export_cancel"));
        assert!(allowed_method("data.import_cancel"));
        assert!(allowed_method("result.export_table"));
        assert!(allowed_method("variable.archive.export"));
        assert!(allowed_method("variable.archive.import"));
        assert!(allowed_method("transactions.settings.get"));
        assert!(allowed_method("transactions.settings.set"));
        assert!(allowed_method("sql.safety.settings.get"));
        assert!(allowed_method("sql.safety.settings.set"));
        assert!(!allowed_method("sql.safety.exec"));
        assert!(!allowed_method("transactions.exec"));
        assert!(!allowed_method("transactions.settings.unknown"));
        assert!(!allowed_method("shell.execute"));
        assert!(!allowed_method(""));
    }
}
