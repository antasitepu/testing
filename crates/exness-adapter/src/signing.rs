use crate::ExnessError;
use base64::{Engine as _, engine::general_purpose::URL_SAFE_NO_PAD};
use ed25519_dalek::{Signer, SigningKey, pkcs8::KeypairBytes};
use serde::Serialize;
use sha2::{Digest, Sha256};

const SIGN_VERSION: u8 = 1;

#[derive(Clone)]
pub struct ExnessSigner {
    api_key: String,
    signing_key: SigningKey,
}

impl std::fmt::Debug for ExnessSigner {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter
            .debug_struct("ExnessSigner")
            .field("api_key", &"<redacted>")
            .field("signing_key", &"<redacted>")
            .finish()
    }
}

#[derive(Serialize)]
struct SignedPayload<'a> {
    api_key: &'a str,
    idempotency_key: &'a str,
    timestamp: i64,
    sign_version: u8,
    method: &'a str,
    path: &'a str,
    body_hash: &'a str,
}

impl ExnessSigner {
    pub fn new(api_key: impl Into<String>, private_key_text: &str) -> Result<Self, ExnessError> {
        let api_key = api_key.into();
        if api_key.trim().is_empty() {
            return Err(ExnessError::InvalidConfig(
                "api key must not be empty".to_owned(),
            ));
        }
        let signing_key = parse_private_key(private_key_text)?;
        Ok(Self {
            api_key,
            signing_key,
        })
    }

    pub fn signed_headers(
        &self,
        method: &str,
        path_with_query: &str,
        body: &[u8],
        timestamp_ms: i64,
    ) -> Result<Vec<(&'static str, String)>, ExnessError> {
        let body_hash = URL_SAFE_NO_PAD.encode(Sha256::digest(body));
        let payload = serde_json::to_vec(&SignedPayload {
            api_key: &self.api_key,
            idempotency_key: "",
            timestamp: timestamp_ms,
            sign_version: SIGN_VERSION,
            method: &method.to_ascii_uppercase(),
            path: path_with_query,
            body_hash: &body_hash,
        })
        .map_err(|error| ExnessError::InvalidConfig(error.to_string()))?;
        let signature = self.signing_key.sign(&payload);
        Ok(vec![
            ("user-agent", "gold-monitoring/1.0".to_owned()),
            ("exn-api-key", self.api_key.clone()),
            ("exn-idempotency-key", String::new()),
            ("exn-timestamp", timestamp_ms.to_string()),
            ("exn-sign-version", SIGN_VERSION.to_string()),
            ("exn-data", URL_SAFE_NO_PAD.encode(&payload)),
            ("exn-sign", URL_SAFE_NO_PAD.encode(signature.to_bytes())),
        ])
    }
}

fn parse_private_key(text: &str) -> Result<SigningKey, ExnessError> {
    let trimmed = text.trim();
    if trimmed.starts_with(concat!("-----BEGIN ", "PRIVATE KEY-----")) {
        let keypair: KeypairBytes = trimmed.parse().map_err(|error| {
            ExnessError::InvalidConfig(format!("invalid PEM private key: {error}"))
        })?;
        return SigningKey::try_from(keypair).map_err(|error| {
            ExnessError::InvalidConfig(format!("invalid PEM private key: {error}"))
        });
    }
    let cleaned: String = trimmed
        .chars()
        .filter(|character| !character.is_whitespace())
        .collect();
    if cleaned.len() != 128 || !cleaned.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err(ExnessError::InvalidConfig(
            "private key must be 128 hex characters or an unencrypted PKCS#8 PEM".to_owned(),
        ));
    }
    let raw = hex::decode(cleaned)
        .map_err(|error| ExnessError::InvalidConfig(format!("invalid hex private key: {error}")))?;
    let seed: [u8; 32] = raw[..32]
        .try_into()
        .map_err(|_| ExnessError::InvalidConfig("invalid private key length".to_owned()))?;
    let public: [u8; 32] = raw[32..64]
        .try_into()
        .map_err(|_| ExnessError::InvalidConfig("invalid private key length".to_owned()))?;
    let signing_key = SigningKey::from_bytes(&seed);
    if signing_key.verifying_key().to_bytes() != public {
        return Err(ExnessError::InvalidConfig(
            "private key public half does not match its seed".to_owned(),
        ));
    }
    Ok(signing_key)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_exness_documented_test_vector() {
        let signer = ExnessSigner::new(
            "exnsk-synthetic-example",
            "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60\
             d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        )
        .unwrap();
        let headers = signer
            .signed_headers(
                "GET",
                "/v1/trading/access-point?account_id=123456",
                b"",
                1_773_656_070_123,
            )
            .unwrap();
        let data = headers
            .iter()
            .find(|(name, _)| *name == "exn-data")
            .unwrap()
            .1
            .clone();
        let sign = headers
            .iter()
            .find(|(name, _)| *name == "exn-sign")
            .unwrap()
            .1
            .clone();
        assert_eq!(
            data,
            "eyJhcGlfa2V5IjoiZXhuc2stc3ludGhldGljLWV4YW1wbGUiLCJpZGVtcG90ZW5jeV9rZXkiOiIiLCJ0aW1lc3RhbXAiOjE3NzM2NTYwNzAxMjMsInNpZ25fdmVyc2lvbiI6MSwibWV0aG9kIjoiR0VUIiwicGF0aCI6Ii92MS90cmFkaW5nL2FjY2Vzcy1wb2ludD9hY2NvdW50X2lkPTEyMzQ1NiIsImJvZHlfaGFzaCI6IjQ3REVRcGo4SEJTYS1fVEltVy01SkNldVFlUmttNU5NcEpXWkczaFN1RlUifQ"
        );
        assert_eq!(
            sign,
            "l-H_Acia8YoTjKFMg-3fon3NOEX8TalNVA7c01DQ9dHb7pVBJC4y06qC-DbpETzh1KToiOprqEV6uzN3t69ICQ"
        );
    }

    #[test]
    fn rejects_malformed_keys() {
        assert!(ExnessSigner::new("key", "").is_err());
        assert!(ExnessSigner::new("key", "abcd").is_err());
        assert!(ExnessSigner::new("key", &"00".repeat(64)).is_err());
    }
}
