//! Process lifecycle policy, independent from the native host and transport.

use std::sync::atomic::{AtomicU8, Ordering};

const READY: u8 = 1;
const CLOSED: u8 = 2;

#[derive(Default)]
pub(super) struct RuntimeLifecycle(AtomicU8);

impl RuntimeLifecycle {
    pub fn is_starting(&self) -> bool {
        self.0.load(Ordering::Acquire) == 0
    }

    pub fn is_closed(&self) -> bool {
        self.0.load(Ordering::Acquire) & CLOSED != 0
    }

    pub fn has_completed_startup(&self) -> bool {
        self.0.load(Ordering::Acquire) & READY != 0
    }

    pub fn complete_startup(&self) -> bool {
        // A discarded attempt cannot become ready from a late response.
        matches!(
            self.0
                .compare_exchange(0, READY, Ordering::AcqRel, Ordering::Acquire),
            Ok(_) | Err(READY)
        )
    }

    pub fn abort_startup(&self) -> bool {
        self.0
            .compare_exchange(0, CLOSED, Ordering::AcqRel, Ordering::Acquire)
            .is_ok()
    }

    pub fn close(&self) {
        // Keep the completed-handshake history after intentional shutdown or
        // transport failure. Those ready sessions still need backend.exited.
        self.0.fetch_or(CLOSED, Ordering::AcqRel);
    }
}
