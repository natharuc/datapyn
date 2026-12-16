use super::*;
#[cfg(windows)]
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::sync::mpsc::{self, Receiver};

const FIXTURE: &str = r#"
import json, os, subprocess, sys, time
mode, handshakes, session = sys.argv[1], 0, None
child = None
if mode == 'never_with_child':
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
print(json.dumps({'event': 'fixture.ready', 'payload': {
    'pid': os.getpid(), 'child_pid': child.pid if child else None}}), flush=True)
if mode == 'never_with_child':
    # Ignore both requests and EOF: native cleanup must reach its forced Job
    # termination after the existing graceful-shutdown interval.
    while True:
        time.sleep(1)
try:
    for line in sys.stdin:
        request = json.loads(line)
        if mode.startswith('never'):
            continue
        if request['method'] == 'system.info':
            handshakes += 1
            if handshakes > 1:
                continue
            result = {'protocol_version': 2 if mode == 'wrong_version' else 1, 'pid': os.getpid()}
            if mode == 'malformed':
                result = {}
        elif request['method'] == 'session.create':
            session = 'preserved'
            result = {'session_id': session}
        else:
            result = {'session_id': session, 'pid': os.getpid()}
        print(json.dumps({'id': request['id'], 'result': result}), flush=True)
finally:
    if child is not None:
        child.terminate()
        child.wait()
"#;

struct Fixture {
    client: Arc<RuntimeClient>,
    events: Receiver<Value>,
    pid: u32,
    child_pid: Option<u32>,
    #[cfg(windows)]
    child_process: Option<OwnedHandle>,
}

impl Fixture {
    fn command(mode: &str) -> Command {
        let python = runtime_command().unwrap().get_program().to_os_string();
        let mut command = Command::new(python);
        command.args(["-u", "-c", FIXTURE, mode]);
        command
    }

    fn start(mode: &str) -> Self {
        let (sender, events) = mpsc::channel();
        let client = Arc::new(
            RuntimeClient::start_command(Self::command(mode), move |message| {
                let _ = sender.send(message);
            })
            .unwrap(),
        );
        let ready = events.recv_timeout(Duration::from_secs(10)).unwrap();
        assert_eq!(ready["event"], "fixture.ready");
        let child_pid = ready["payload"]["child_pid"].as_u64().map(|pid| pid as u32);
        #[cfg(windows)]
        let child_process = child_pid.map(|pid| {
            use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_TERMINATE};
            let handle = unsafe { OpenProcess(PROCESS_TERMINATE, 0, pid) };
            assert!(!handle.is_null(), "fixture child process cannot be owned");
            unsafe { OwnedHandle::from_raw_handle(handle) }
        });
        Self {
            client,
            events,
            pid: ready["payload"]["pid"].as_u64().unwrap() as u32,
            child_pid,
            #[cfg(windows)]
            child_process,
        }
    }

    fn request(&self, method: &str, timeout: Duration) -> Result<Value, RuntimeRequestError> {
        tauri::async_runtime::block_on(self.client.request_with_timeout(
            method.into(),
            json!({}),
            timeout,
        ))
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        self.client.stop();
        #[cfg(windows)]
        if let Some(child) = &self.child_process {
            // Even if a Job regression fails the assertion below, clean only
            // this fixture's held process object, never a recycled PID.
            unsafe {
                windows_sys::Win32::System::Threading::TerminateProcess(child.as_raw_handle(), 1);
            }
        }
    }
}

fn assert_process_exited(pid: u32) {
    #[cfg(windows)]
    {
        use windows_sys::Win32::{
            Foundation::{CloseHandle, GetLastError, ERROR_INVALID_PARAMETER},
            System::Threading::{
                GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION,
            },
        };
        // Query only the subprocess created by this test; no desktop control.
        let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
        if process.is_null() {
            assert_eq!(unsafe { GetLastError() }, ERROR_INVALID_PARAMETER);
            return;
        }
        let deadline = Instant::now() + Duration::from_secs(5);
        let mut code = 259; // STILL_ACTIVE
        while code == 259 && Instant::now() < deadline {
            assert_ne!(unsafe { GetExitCodeProcess(process, &mut code) }, 0);
            if code == 259 {
                thread::sleep(Duration::from_millis(10));
            }
        }
        unsafe { CloseHandle(process) };
        assert_ne!(code, 259, "owned subprocess {pid} survived startup cleanup");
    }
    #[cfg(not(windows))]
    {
        let status = Command::new("kill")
            .args(["-0", &pid.to_string()])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .unwrap();
        assert!(!status.success(), "owned subprocess {pid} is still alive");
    }
}

#[test]
fn initial_timeout_keeps_the_process_alive_until_explicit_retry() {
    let fixture = Fixture::start(if cfg!(windows) {
        "never_with_child"
    } else {
        "never"
    });
    let backend = Backend {
        client: Mutex::new(Some(Arc::clone(&fixture.client))),
    };
    let error = fixture
        .request("system.info", Duration::from_millis(250))
        .unwrap_err();
    assert_eq!(error.code, "runtime_startup_timeout");
    assert!(!error.message.contains("Cancel"));
    assert_eq!(error.details.unwrap()["startup_stage"], "process_started");
    assert!(!fixture.client.lifecycle.is_closed());
    assert!(fixture
        .client
        .child
        .lock()
        .unwrap()
        .as_mut()
        .unwrap()
        .try_wait()
        .unwrap()
        .is_none());
    assert!(tauri::async_runtime::block_on(backend.restart_startup()).unwrap());
    assert!(fixture.client.lifecycle.is_closed());
    assert!(fixture.client.child.lock().unwrap().is_none());
    assert_process_exited(fixture.pid);
    if let Some(pid) = fixture.child_pid {
        assert_process_exited(pid);
    }

    let (sender, fresh_events) = mpsc::channel();
    let result = tauri::async_runtime::block_on(async {
        tokio::time::timeout(
            Duration::from_secs(5),
            backend.request_with("system.info".into(), json!({}), move || {
                RuntimeClient::start_command(Fixture::command("ready_then_hang"), move |message| {
                    let _ = sender.send(message);
                })
            }),
        )
        .await
        .unwrap()
        .unwrap()
    });
    let fresh_pid = result["pid"].as_u64().unwrap() as u32;
    assert_ne!(fresh_pid, fixture.pid);
    assert_eq!(
        fresh_events.recv_timeout(Duration::from_secs(5)).unwrap()["event"],
        "fixture.ready"
    );
    // EOF from the old broker must not become a global disconnection after
    // this successful retry. It never completed its initial handshake.
    assert!(fixture
        .events
        .recv_timeout(Duration::from_millis(100))
        .is_err());
    backend.shutdown();
    assert_process_exited(fresh_pid);
}

#[test]
fn a_later_system_info_timeout_preserves_the_ready_broker_and_session() {
    let fixture = Fixture::start("ready_then_hang");
    fixture
        .request("system.info", Duration::from_secs(5))
        .unwrap();
    fixture
        .request("session.create", Duration::from_secs(5))
        .unwrap();
    let backend = Backend {
        client: Mutex::new(Some(Arc::clone(&fixture.client))),
    };
    assert!(!tauri::async_runtime::block_on(backend.restart_startup()).unwrap());
    let error = fixture
        .request("system.info", Duration::from_millis(250))
        .unwrap_err();
    assert_eq!(error.code, "runtime_error");
    assert!(!error.message.contains("Cancel"));
    assert!(!fixture.client.lifecycle.is_closed());
    let activity = fixture
        .request("system.activity", Duration::from_secs(5))
        .unwrap();
    assert_eq!(activity["pid"], fixture.pid);
    assert_eq!(activity["session_id"], "preserved");
    assert!(fixture.events.try_recv().is_err());
}

#[test]
fn malformed_or_incompatible_metadata_remains_eligible_for_explicit_retry() {
    for mode in ["malformed", "wrong_version"] {
        let fixture = Fixture::start(mode);
        let backend = Backend {
            client: Mutex::new(Some(Arc::clone(&fixture.client))),
        };
        fixture
            .request("system.info", Duration::from_secs(5))
            .unwrap();
        assert!(fixture.client.lifecycle.is_starting());
        assert!(tauri::async_runtime::block_on(backend.restart_startup()).unwrap());
        assert_process_exited(fixture.pid);
        assert!(fixture
            .events
            .recv_timeout(Duration::from_millis(50))
            .is_err());
    }
}

#[test]
fn a_late_startup_response_cannot_revive_a_discarded_process() {
    let fixture = Fixture::start("never");
    assert!(fixture.client.lifecycle.abort_startup());
    let (sender, receiver) = oneshot::channel();
    sender.send(Ok(json!({"protocol_version":1}))).unwrap();
    let result = tauri::async_runtime::block_on(fixture.client.wait_for_startup(
        tokio::time::Instant::now() + Duration::from_secs(5),
        receiver,
        Duration::from_secs(5),
    ));
    assert!(result.unwrap_err().message.contains("stopped"));
    assert!(!fixture.client.lifecycle.has_completed_startup());
}

#[test]
fn stopping_a_ready_broker_still_reports_exit_after_it_is_marked_closed() {
    let fixture = Fixture::start("ready_then_hang");
    fixture
        .request("system.info", Duration::from_secs(5))
        .unwrap();
    fixture.client.lifecycle.close();
    fixture.client.stop();
    let exited = fixture.events.recv_timeout(Duration::from_secs(5)).unwrap();
    assert_eq!(exited["event"], "backend.exited");
    assert_process_exited(fixture.pid);
}

#[test]
fn startup_completion_and_explicit_retry_have_one_atomic_winner() {
    for _ in 0..12 {
        let lifecycle = Arc::new(RuntimeLifecycle::default());
        let barrier = Arc::new(std::sync::Barrier::new(3));
        let success_state = Arc::clone(&lifecycle);
        let success_barrier = Arc::clone(&barrier);
        let success = thread::spawn(move || {
            success_barrier.wait();
            success_state.complete_startup()
        });
        let timeout_state = Arc::clone(&lifecycle);
        let timeout_barrier = Arc::clone(&barrier);
        let timeout = thread::spawn(move || {
            timeout_barrier.wait();
            timeout_state.abort_startup()
        });
        barrier.wait();
        let ready = success.join().unwrap();
        assert_ne!(ready, timeout.join().unwrap());
        assert_eq!(lifecycle.has_completed_startup(), ready);
        assert_eq!(lifecycle.is_closed(), !ready);
    }
}
