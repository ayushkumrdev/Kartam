//! Per-device auth. The laptop holds a device key (from the server admin:
//! `python -m kartam_server.devices add <id>`), trades it for a short-lived session token at
//! `POST /v1/token`, and opens the WebSocket with that token in the Authorization header.
//! Neither the key nor the token ever goes in a URL.
//!
//! Set `KARTAM_DEVICE_ID` and `KARTAM_DEVICE_KEY`. Without them the app connects without auth,
//! which only a development server accepts.

use anyhow::{bail, Context, Result};
use serde::Deserialize;

pub struct DeviceCredentials {
    pub id: String,
    pub key: String,
}

impl DeviceCredentials {
    pub fn from_env() -> Option<Self> {
        let id = std::env::var("KARTAM_DEVICE_ID").ok().filter(|s| !s.trim().is_empty())?;
        let key = std::env::var("KARTAM_DEVICE_KEY").ok().filter(|s| !s.trim().is_empty())?;
        Some(Self { id: id.trim().into(), key: key.trim().into() })
    }
}

/// `ws://host:port/v1/session` → `http://host:port/v1/token` (wss → https).
pub fn token_url(ws_url: &str) -> Result<String> {
    let (scheme, rest) = ws_url.split_once("://").context("server URL has no scheme")?;
    let http = match scheme {
        "wss" => "https",
        "ws" => "http",
        other => bail!("unsupported server URL scheme {other}"),
    };
    let host = rest.split(['/', '?', '#']).next().unwrap_or_default();
    if host.is_empty() {
        bail!("server URL has no host");
    }
    // The device key must never cross the network unencrypted.
    if http == "http" && !is_loopback(host) {
        bail!("device keys are only sent over wss:// (TLS), not {scheme}://{host}");
    }
    Ok(format!("{http}://{host}/v1/token"))
}

fn is_loopback(host: &str) -> bool {
    let name = if let Some(rest) = host.strip_prefix('[') {
        rest.split(']').next().unwrap_or_default() // [::1]:8765
    } else {
        host.rsplit_once(':').map_or(host, |(h, _)| h)
    };
    matches!(name, "localhost" | "127.0.0.1" | "::1")
}

#[derive(Deserialize)]
struct TokenReply {
    token: String,
}

/// A fresh session token, or None when no device credentials are set.
pub async fn session_token(ws_url: &str) -> Result<Option<String>> {
    let Some(creds) = DeviceCredentials::from_env() else { return Ok(None) };
    let url = token_url(ws_url)?;
    let resp = reqwest::Client::new()
        .post(&url)
        .bearer_auth(&creds.key)
        .header("X-Kartam-Device", &creds.id)
        .timeout(std::time::Duration::from_secs(10))
        .send()
        .await
        .with_context(|| format!("token request to {url}"))?;
    let status = resp.status();
    if status == reqwest::StatusCode::UNAUTHORIZED {
        bail!("the server doesn't know this laptop ({}) or it was revoked", creds.id);
    }
    if !status.is_success() {
        bail!("token request failed: HTTP {status}");
    }
    Ok(Some(resp.json::<TokenReply>().await?.token))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_urls() {
        assert_eq!(token_url("wss://kartam.bharatgen.dev/v1/session").unwrap(),
                   "https://kartam.bharatgen.dev/v1/token");
        assert_eq!(token_url("ws://127.0.0.1:8765/v1/session").unwrap(),
                   "http://127.0.0.1:8765/v1/token");
        assert_eq!(token_url("ws://[::1]:8765/v1/session").unwrap(), "http://[::1]:8765/v1/token");
        assert!(token_url("ws://10.0.0.5:8765/v1/session").is_err(), "no keys over plain ws");
        assert!(token_url("http://x/v1/session").is_err());
    }
}
