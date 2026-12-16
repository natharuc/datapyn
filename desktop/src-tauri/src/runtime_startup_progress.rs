//! Fixed bootstrap milestones emitted by the Python sidecar on stderr.

use std::sync::Mutex;

#[derive(Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord)]
enum StartupMilestone {
    #[default]
    ProcessStarted,
    PythonEntry,
    ImportsReady,
    SupervisorReady,
    HandshakeReceived,
}

impl StartupMilestone {
    fn from_marker(line: &str) -> Option<Self> {
        match line {
            "DATAPYN_STARTUP:python_entry" => Some(Self::PythonEntry),
            "DATAPYN_STARTUP:imports_ready" => Some(Self::ImportsReady),
            "DATAPYN_STARTUP:supervisor_ready" => Some(Self::SupervisorReady),
            "DATAPYN_STARTUP:handshake_received" => Some(Self::HandshakeReceived),
            _ => None,
        }
    }

    fn details(self) -> (&'static str, &'static str) {
        match self {
            Self::ProcessStarted => ("process_started", "o início do processo"),
            Self::PythonEntry => ("python_entry", "a entrada no código Python"),
            Self::ImportsReady => ("imports_ready", "o carregamento dos módulos"),
            Self::SupervisorReady => ("supervisor_ready", "a preparação do supervisor"),
            Self::HandshakeReceived => ("handshake_received", "o recebimento da solicitação"),
        }
    }
}

#[derive(Default)]
pub(super) struct StartupProgress(Mutex<StartupMilestone>);

impl StartupProgress {
    pub fn observe(&self, line: &str) -> bool {
        let Some(milestone) = StartupMilestone::from_marker(line) else {
            return false;
        };
        if let Ok(mut last) = self.0.lock() {
            *last = (*last).max(milestone);
        }
        true
    }

    pub fn last_confirmed(&self) -> (&'static str, &'static str) {
        self.0
            .lock()
            .map(|stage| *stage)
            .unwrap_or_default()
            .details()
    }
}

#[cfg(test)]
mod tests {
    use super::StartupProgress;

    #[test]
    fn startup_progress_accepts_only_fixed_markers_and_never_goes_backwards() {
        let progress = StartupProgress::default();
        assert_eq!(progress.last_confirmed().0, "process_started");
        assert!(!progress.observe("DATAPYN_STARTUP:handshake_received unexpected data"));
        assert!(progress.observe("DATAPYN_STARTUP:python_entry"));
        assert_eq!(progress.last_confirmed().0, "python_entry");
        assert!(progress.observe("DATAPYN_STARTUP:imports_ready"));
        assert_eq!(progress.last_confirmed().0, "imports_ready");
        assert!(progress.observe("DATAPYN_STARTUP:supervisor_ready"));
        assert!(progress.observe("DATAPYN_STARTUP:imports_ready"));
        assert_eq!(progress.last_confirmed().0, "supervisor_ready");
        assert!(progress.observe("DATAPYN_STARTUP:handshake_received"));
        assert_eq!(progress.last_confirmed().0, "handshake_received");
    }
}
