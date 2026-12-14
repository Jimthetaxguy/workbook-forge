//! Exact-match indexes and range materialization caches for one calculation pass.

use crate::{FormulaError, Value};
use std::collections::HashMap;
use std::sync::Mutex;

/// Below this length an index costs more than one linear scan.
pub const MIN_INDEX_LEN: usize = 64;

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum IndexKey {
    Blank,
    Bool(bool),
    Text(String),
    Number(u64),
}

pub fn index_key(value: &Value) -> Option<IndexKey> {
    // Keys must mirror linear exact match: Blank ≠ empty Text, text uses the
    // same Unicode case fold as `compare` (`to_lowercase`), and -0.0 equals 0.0.
    match value {
        Value::Blank => Some(IndexKey::Blank),
        Value::Text(text) => Some(IndexKey::Text(text.to_lowercase())),
        Value::Bool(flag) => Some(IndexKey::Bool(*flag)),
        Value::Number(number) if number.is_finite() => {
            let canonical = if *number == 0.0 { 0.0 } else { *number };
            Some(IndexKey::Number(canonical.to_bits()))
        }
        _ => None,
    }
}

fn wildcard_lookup(lookup: &Value) -> bool {
    matches!(lookup, Value::Text(text) if text.chars().any(|ch| matches!(ch, '*' | '?' | '~')))
}

struct ExactMatchIndex {
    first: HashMap<IndexKey, usize>,
    last: HashMap<IndexKey, usize>,
    error_positions: Vec<usize>,
    error_values: Vec<FormulaError>,
    length: usize,
}

impl ExactMatchIndex {
    fn build(values: &[Value]) -> Self {
        let mut first = HashMap::new();
        let mut last = HashMap::new();
        let mut error_positions = Vec::new();
        let mut error_values = Vec::new();
        for (index, value) in values.iter().enumerate() {
            if let Value::Error(error) = value {
                error_positions.push(index);
                error_values.push(error.clone());
                continue;
            }
            let Some(key) = index_key(value) else {
                continue;
            };
            first.entry(key.clone()).or_insert(index);
            last.insert(key, index);
        }
        Self {
            first,
            last,
            error_positions,
            error_values,
            length: values.len(),
        }
    }

    /// `None` means fall back to a linear scan (wildcard). Otherwise the
    /// forward/reverse exact result, including `#N/A` and leading errors.
    fn position(&self, lookup: &Value, reverse: bool) -> Option<Result<usize, FormulaError>> {
        if wildcard_lookup(lookup) {
            return None;
        }
        let key = index_key(lookup);
        let match_at = key.and_then(|key| {
            if reverse {
                self.last.get(&key).copied()
            } else {
                self.first.get(&key).copied()
            }
        });
        if reverse {
            if let Some((position, error)) = self
                .error_positions
                .iter()
                .rev()
                .zip(self.error_values.iter().rev())
                .next()
                && match_at.is_none_or(|matched| *position > matched)
            {
                return Some(Err(error.clone()));
            }
        } else if let Some((position, error)) = self
            .error_positions
            .iter()
            .zip(self.error_values.iter())
            .next()
            && match_at.is_none_or(|matched| *position < matched)
        {
            return Some(Err(error.clone()));
        }
        Some(match_at.ok_or(FormulaError::NA))
    }
}

type Origin = (String, String, String);

/// Shared across formulas in one workbook calculate pass.
pub struct LookupCaches {
    enabled: bool,
    ranges: Mutex<HashMap<Origin, Vec<Vec<Value>>>>,
    exact: Mutex<HashMap<(String, String, String, String), ExactMatchIndex>>,
    equality: Mutex<HashMap<Origin, HashMap<IndexKey, Vec<usize>>>>,
}

impl Default for LookupCaches {
    fn default() -> Self {
        Self::new(true)
    }
}

impl LookupCaches {
    pub fn new(enabled: bool) -> Self {
        Self {
            enabled,
            ranges: Mutex::new(HashMap::new()),
            exact: Mutex::new(HashMap::new()),
            equality: Mutex::new(HashMap::new()),
        }
    }

    fn origin(sheet: &str, start: &str, end: &str) -> Origin {
        (
            sheet.to_ascii_lowercase(),
            start.replace('$', "").to_ascii_uppercase(),
            end.replace('$', "").to_ascii_uppercase(),
        )
    }

    pub fn get_range(&self, sheet: &str, start: &str, end: &str) -> Option<Vec<Vec<Value>>> {
        if !self.enabled {
            return None;
        }
        self.ranges
            .lock()
            .ok()?
            .get(&Self::origin(sheet, start, end))
            .cloned()
    }

    pub fn put_range(&self, sheet: &str, start: &str, end: &str, rows: Vec<Vec<Value>>) {
        if !self.enabled {
            return;
        }
        let cells = rows.iter().map(Vec::len).sum::<usize>();
        if cells < MIN_INDEX_LEN {
            return;
        }
        if let Ok(mut map) = self.ranges.lock() {
            map.entry(Self::origin(sheet, start, end)).or_insert(rows);
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn exact_position(
        &self,
        sheet: &str,
        start: &str,
        end: &str,
        column: &str,
        values: &[Value],
        lookup: &Value,
        reverse: bool,
    ) -> Option<Result<usize, FormulaError>> {
        if !self.enabled || values.len() < MIN_INDEX_LEN {
            return None;
        }
        let key = (
            sheet.to_ascii_lowercase(),
            start.replace('$', "").to_ascii_uppercase(),
            end.replace('$', "").to_ascii_uppercase(),
            column.to_string(),
        );
        let mut map = self.exact.lock().ok()?;
        let entry = map
            .entry(key)
            .or_insert_with(|| ExactMatchIndex::build(values));
        if entry.length != values.len() {
            *entry = ExactMatchIndex::build(values);
        }
        entry.position(lookup, reverse)
    }

    pub fn equality_hits(
        &self,
        sheet: &str,
        start: &str,
        end: &str,
        values: &[Value],
    ) -> Option<HashMap<IndexKey, Vec<usize>>> {
        if !self.enabled || values.len() < MIN_INDEX_LEN {
            return None;
        }
        let origin = Self::origin(sheet, start, end);
        let mut map = self.equality.lock().ok()?;
        if let Some(hits) = map.get(&origin) {
            return Some(hits.clone());
        }
        let mut hits: HashMap<IndexKey, Vec<usize>> = HashMap::new();
        for (index, value) in values.iter().enumerate() {
            if let Some(ikey) = index_key(value) {
                hits.entry(ikey).or_default().push(index);
            }
        }
        map.insert(origin, hits.clone());
        Some(hits)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn index_key_keeps_blank_and_empty_text_distinct() {
        assert_eq!(index_key(&Value::Blank), Some(IndexKey::Blank));
        assert_eq!(
            index_key(&Value::Text(String::new())),
            Some(IndexKey::Text(String::new()))
        );
        assert_ne!(
            index_key(&Value::Blank),
            index_key(&Value::Text(String::new()))
        );
    }

    #[test]
    fn index_key_equates_signed_zeros() {
        assert_eq!(
            index_key(&Value::Number(0.0)),
            index_key(&Value::Number(-0.0))
        );
        assert_eq!(
            index_key(&Value::Number(-0.0)),
            Some(IndexKey::Number(0.0f64.to_bits()))
        );
    }

    #[test]
    fn index_key_uses_unicode_lowercase_like_compare() {
        assert_eq!(
            index_key(&Value::Text("CAFÉ".into())),
            index_key(&Value::Text("café".into()))
        );
        assert_eq!(
            index_key(&Value::Text("CAFÉ".into())),
            Some(IndexKey::Text("café".into()))
        );
    }
}
