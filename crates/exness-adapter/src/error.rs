#[derive(Debug, thiserror::Error)]
pub enum ExnessError {
    #[error("request failed for {endpoint}: {source}")]
    Request {
        endpoint: &'static str,
        #[source]
        source: reqwest::Error,
    },
    #[error("exness returned {status} for {endpoint}: {body}")]
    Status {
        endpoint: &'static str,
        status: reqwest::StatusCode,
        body: String,
    },
    #[error("invalid exness payload for {endpoint}: {message}")]
    InvalidPayload {
        endpoint: &'static str,
        message: String,
    },
    #[error("invalid exness configuration: {0}")]
    InvalidConfig(String),
    #[error("websocket transport failed: {message}")]
    WebSocket { message: String },
}

impl ExnessError {
    pub(crate) fn invalid(endpoint: &'static str, message: impl Into<String>) -> Self {
        Self::InvalidPayload {
            endpoint,
            message: message.into(),
        }
    }
}
