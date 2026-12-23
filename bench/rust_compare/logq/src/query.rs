use serde::de::{Deserializer, MapAccess, Visitor};
use serde_json::Value;
use std::fmt;

// Parsing into a normal JSON object would silently keep the *last* duplicate.
struct Record<'a>(Option<&'a str>);

impl<'de> Visitor<'de> for Record<'_> {
    type Value = bool;

    fn expecting(&self, fmt: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt.write_str("a JSON object")
    }

    fn visit_map<M: MapAccess<'de>>(self, mut fields: M) -> Result<bool, M::Error> {
        let mut matches = None;
        // Consume the complete input even if the first field already matches.
        while let Some((key, value)) = fields.next_entry::<String, Value>()? {
            if key == "level" && matches.is_none() {
                matches = Some(value.as_str() == self.0);
            }
        }
        Ok(self.0.is_none() || matches == Some(true))
    }
}

pub fn query_line(line: &[u8], level: Option<&str>) -> Result<u64, String> {
    let text = std::str::from_utf8(line).map_err(|_| "invalid UTF-8")?;
    let mut parser = serde_json::Deserializer::from_str(text);
    let matched = parser
        .deserialize_map(Record(level))
        .map_err(|e| e.to_string())?;
    parser.end().map_err(|e| e.to_string())?;
    if !matched {
        return Ok(0);
    }
    Ok(1)
}

#[test]
fn selects_first_level() {
    let record = br#"{"level":"warn","level":"info"}"#;
    assert_eq!(query_line(record, Some("warn")), Ok(1));
    assert_eq!(query_line(record, Some("info")), Ok(0));
}
