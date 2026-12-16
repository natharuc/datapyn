//! Report handshake timeouts from the native host while Python is unavailable.

use reqwest::{redirect, Client, Url};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    fs::File,
    io::Read,
    net::{IpAddr, Ipv4Addr, Ipv6Addr},
    path::{Path, PathBuf},
    time::Duration,
};

const SETTINGS_FILE: &str = "telemetry_settings.json";
const MAX_SETTINGS_BYTES: u64 = 4096;
const DEFAULT_ENDPOINT: &str = "https://telemetry.datapyn.com/v1/events";
const REQUEST_TIMEOUT: Duration = Duration::from_secs(3);

/// Delivery is optional and must never delay the splash error or a retry.
pub(crate) fn report_timeout(state_directory: PathBuf, attempt: u64, duration: Duration) {
    tauri::async_runtime::spawn(async move {
        let Some(endpoint) = read_consent(state_directory.clone()).await else {
            return;
        };
        let Ok(client) = collector_client() else {
            return;
        };
        // Discard the observation if consent or destination changes while
        // preparing the client. An in-flight HTTP request cannot be revoked.
        if read_consent(state_directory).await.as_ref() != Some(&endpoint) {
            return;
        }

        let _ = client
            .post(endpoint)
            .json(&timeout_batch(attempt, duration))
            .send()
            .await;
    });
}

async fn read_consent(state_directory: PathBuf) -> Option<Url> {
    tauri::async_runtime::spawn_blocking(move || consented_endpoint(&state_directory))
        .await
        .ok()
        .flatten()
}

fn collector_client() -> Result<Client, reqwest::Error> {
    // The updater uses the same Ring provider, but initializes it only when an
    // update check starts. This reporter also runs before the updater is ready.
    let _ = rustls::crypto::ring::default_provider().install_default();
    Client::builder()
        .https_only(true)
        .redirect(redirect::Policy::none())
        .timeout(REQUEST_TIMEOUT)
        .user_agent("DataPyn-Telemetry/1")
        .build()
}

#[derive(Deserialize)]
struct TelemetrySettings {
    enabled: bool,
    #[serde(default = "default_endpoint")]
    endpoint: String,
}

fn default_endpoint() -> String {
    DEFAULT_ENDPOINT.to_owned()
}

fn consented_endpoint(state_directory: &Path) -> Option<Url> {
    let mut bytes = Vec::new();
    File::open(state_directory.join(SETTINGS_FILE))
        .ok()?
        .take(MAX_SETTINGS_BYTES + 1)
        .read_to_end(&mut bytes)
        .ok()?;
    if bytes.len() as u64 > MAX_SETTINGS_BYTES {
        return None;
    }
    let settings: TelemetrySettings = serde_json::from_slice(&bytes).ok()?;
    if !settings.enabled {
        return None;
    }
    public_endpoint(&settings.endpoint)
}

fn public_endpoint(value: &str) -> Option<Url> {
    if value.chars().count() > 2048 || value.chars().any(|ch| ch <= ' ' || ch == '\\') {
        return None;
    }
    let authority = value
        .strip_prefix("https://")?
        .split(['/', '?', '#'])
        .next()?;
    if authority.is_empty() || authority.contains('@') {
        return None;
    }
    let endpoint = Url::parse(value).ok()?;
    if endpoint.port().is_some() || endpoint.query().is_some() || endpoint.fragment().is_some() {
        return None;
    }
    let host = endpoint.host_str()?.trim_end_matches('.');
    let address = host.trim_start_matches('[').trim_end_matches(']').parse();
    let public = match address {
        Ok(IpAddr::V4(address)) => public_ipv4(address),
        Ok(IpAddr::V6(address)) => public_ipv6(address),
        Err(_) => host.contains('.') && !host.ends_with(".localhost") && !host.ends_with(".local"),
    };
    public.then_some(endpoint)
}

fn public_ipv4(address: Ipv4Addr) -> bool {
    let [a, b, c, _] = address.octets();
    !(address.is_private()
        || address.is_loopback()
        || address.is_link_local()
        || address.is_documentation()
        || matches!(
            (a, b, c),
            (100, 64..=127, _) | (198, 18..=19, _) | (192, 0, 0) | (192, 88, 99)
        )
        || a == 0
        || a >= 224)
}

fn public_ipv6(address: Ipv6Addr) -> bool {
    if let Some(mapped) = address.to_ipv4_mapped() {
        return public_ipv4(mapped);
    }
    let [prefix, subnet, ..] = address.segments();
    // Restrict IPv6 literals to public global unicast space and exclude
    // documentation and special-purpose prefixes within that space.
    matches!(prefix, 0x2000..=0x3fff)
        && !matches!(
            (prefix, subnet),
            (0x2001, 0..=0x1ff | 0xdb8) | (0x2002, _) | (0x3fff, 0..=0xfff)
        )
}

fn timeout_batch(attempt: u64, duration: Duration) -> Value {
    let platform = match std::env::consts::OS {
        "windows" => "windows",
        "macos" => "macos",
        "linux" => "linux",
        _ => "other",
    };
    json!({
        "schema_version": 1,
        "events": [{
            "event": "app_start",
            "version": env!("CARGO_PKG_VERSION"),
            "platform": platform,
            "db_type": "none",
            "status": "failed",
            "error_code": "timeout",
            "duration_ms": duration.as_millis().min(86_400_000) as u64,
            "attempt": attempt.min(10),
            "rows_bucket": "none"
        }]
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn consent_must_be_explicit_valid_and_bounded() {
        let directory = tempfile::tempdir().unwrap();
        let file = directory.path().join(SETTINGS_FILE);
        assert_eq!(consented_endpoint(directory.path()), None);

        for invalid in [
            "null",
            "{}",
            r#"{"enabled":"true"}"#,
            r#"{"enabled":false}"#,
            r#"{"enabled":true,"endpoint":null}"#,
            r#"{"enabled":true,"endpoint":"http://telemetry.datapyn.com/v1/events"}"#,
        ] {
            fs::write(&file, invalid).unwrap();
            assert_eq!(consented_endpoint(directory.path()), None);
        }

        fs::write(&file, r#"{"enabled":true}"#).unwrap();
        assert_eq!(
            consented_endpoint(directory.path()).unwrap().as_str(),
            DEFAULT_ENDPOINT
        );

        fs::write(&file, r#"{"enabled":true,"endpoint":"https://collector.example.com/metrics","provider":"cloudflare"}"#).unwrap();
        assert_eq!(
            consented_endpoint(directory.path()).unwrap().as_str(),
            "https://collector.example.com/metrics"
        );

        let valid_but_oversized = format!(
            r#"{{"enabled":true,"extra":"{}"}}"#,
            "x".repeat(MAX_SETTINGS_BYTES as usize)
        );
        fs::write(&file, valid_but_oversized).unwrap();
        assert_eq!(consented_endpoint(directory.path()), None);
    }

    #[test]
    fn collector_url_has_no_credentials_or_local_target() {
        for invalid in [
            "http://collector.example.com/metrics",
            "https://collector.example.com:444/metrics",
            "https://user:password@collector.example.com/metrics",
            "https://@collector.example.com/metrics",
            "https://collector.example.com/metrics?private=1",
            "https://collector.example.com/metrics#private",
            "https://collector.example.com\\metrics",
            "https://collector.example.com/white space",
            "https://localhost/metrics",
            "https://collector.localhost./metrics",
            "https://collector.local./metrics",
            "https://collector/metrics",
            "https://127.0.0.1/metrics",
            "https://127.1/metrics",
            "https://0x7f000001/metrics",
            "https://10.20.30.40/metrics",
            "https://169.254.169.254/metrics",
            "https://100.64.1.2/metrics",
            "https://[::1]/metrics",
            "https://[fd00::1]/metrics",
            "https://[::ffff:127.0.0.1]/metrics",
        ] {
            assert_eq!(public_endpoint(invalid), None, "{invalid}");
        }
        for valid in [
            DEFAULT_ENDPOINT,
            "https://collector.example.com:443/metrics",
            "https://1.1.1.1/metrics",
            "https://[2606:4700:4700::1111]/metrics",
        ] {
            assert!(public_endpoint(valid).is_some(), "{valid}");
        }
    }

    #[test]
    fn startup_timeout_batch_uses_only_fields_accepted_by_the_collector() {
        let batch = timeout_batch(1, Duration::from_secs(120));
        let platform = batch["events"][0]["platform"].as_str().unwrap();
        assert!(matches!(platform, "windows" | "macos" | "linux" | "other"));
        assert_eq!(
            batch,
            json!({"schema_version": 1, "events": [{
                "event": "app_start", "version": env!("CARGO_PKG_VERSION"),
                "platform": platform, "db_type": "none", "status": "failed", "error_code": "timeout",
                "duration_ms": 120_000, "attempt": 1, "rows_bucket": "none"
            }]})
        );

        let bounded = &timeout_batch(u64::MAX, Duration::MAX)["events"][0];
        assert_eq!(bounded["attempt"], 10);
        assert_eq!(bounded["duration_ms"], 86_400_000);
    }

    #[test]
    fn collector_client_can_start_before_the_updater() {
        assert!(collector_client().is_ok());
    }
}
