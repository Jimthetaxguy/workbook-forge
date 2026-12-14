//! Bounded, framework-neutral operations over an owned workbook session.
//!
//! Workbook text is data. This adapter never interprets it as executable agent
//! instructions, and filesystem access is restricted to the host's export root.
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use serde_json::{Map, Value, json};

use crate::toolkit::{
    self, CalculationReport, CellReference, CellValue, Edit, Session, ToolkitError, WorkbookModel,
};
use crate::xlsx::{self, ImportedWorkbook};

pub const MAX_REQUEST_BYTES: usize = 1024 * 1024;
pub const MAX_RESPONSE_BYTES: usize = 256 * 1024;
const MAX_ITEMS: usize = 100;
type Result<T> = std::result::Result<T, ToolkitError>;
type Arguments = Map<String, Value>;

/// The same versioned catalog shipped with the Python package.
pub fn operation_catalog() -> Value {
    serde_json::from_str(include_str!("agent_operations.json"))
        .expect("the embedded operation catalog must be valid JSON")
}

enum OwnedWorkbook {
    Authored(Session),
    Imported(Box<ImportedWorkbook>),
}
impl OwnedWorkbook {
    fn names(&self) -> Option<crate::DefinedNames> {
        match self {
            Self::Authored(session) => session.names(),
            Self::Imported(imported) => imported.names(),
        }
    }
    /// The model and its revision, read under one lock: the model holds none.
    fn shared_snapshot(&self) -> (Arc<WorkbookModel>, u64) {
        match self {
            Self::Authored(session) => session.shared_snapshot(),
            Self::Imported(imported) => imported.shared_snapshot(),
        }
    }
    fn revision(&self) -> u64 {
        match self {
            Self::Authored(session) => session.revision(),
            Self::Imported(imported) => imported.revision(),
        }
    }
    fn validate_imported(&self, edits: &[Edit]) -> Result<()> {
        match self {
            Self::Authored(_) => Ok(()),
            Self::Imported(imported) => imported
                .validate_edits(edits)
                .map_err(|error| ToolkitError::new("unsupported_operation", error.to_string())),
        }
    }
    fn apply(&self, edits: Vec<Edit>, revision: u64) -> Result<u64> {
        match self {
            Self::Authored(session) => session.apply(edits, Some(revision)),
            Self::Imported(imported) => imported
                .apply(edits, Some(revision))
                .map_err(|error| ToolkitError::new("unsupported_operation", error.to_string())),
        }
    }
}

struct AgentState {
    workbook: OwnedWorkbook,
    index: Option<ReadIndex>,
}

impl AgentState {
    fn new(workbook: OwnedWorkbook) -> Self {
        Self {
            workbook,
            index: None,
        }
    }
}

/// Owns a transient session. Calls are serialized, including preview and export,
/// so every response and file refers to a coherent revision of this adapter.
pub struct AgentWorkbook {
    state: Mutex<AgentState>,
    output_dir: PathBuf,
}
impl AgentWorkbook {
    pub fn new(model: WorkbookModel, output_dir: impl AsRef<Path>) -> Result<Self> {
        Self::new_at(model, 0, output_dir)
    }
    /// [`AgentWorkbook::new`] starting at `revision`: for a v1 document that
    /// carried a legacy `revision` key (`toolkit::read_document`), so it
    /// answers and accepts the revision it did before the key left the model.
    pub fn new_at(
        model: WorkbookModel,
        revision: u64,
        output_dir: impl AsRef<Path>,
    ) -> Result<Self> {
        let session = Session::with_names_at(model, None, revision)?;
        Ok(Self {
            state: Mutex::new(AgentState::new(OwnedWorkbook::Authored(session))),
            output_dir: export_directory(output_dir.as_ref())?,
        })
    }
    pub fn from_imported(imported: ImportedWorkbook, output_dir: impl AsRef<Path>) -> Result<Self> {
        Ok(Self {
            state: Mutex::new(AgentState::new(OwnedWorkbook::Imported(Box::new(imported)))),
            output_dir: export_directory(output_dir.as_ref())?,
        })
    }
    /// Handle one JSON envelope. Malformed requests and operation failures are
    /// responses, rather than panics, and leave the adapter available for reuse.
    pub fn handle(&self, request: Value) -> Value {
        let mut state = match self.state.lock() {
            Ok(workbook) => workbook,
            Err(_) => {
                return failure(None, None, 0, "session_failure", "agent lock poisoned");
            }
        };
        let AgentState { workbook, index } = &mut *state;
        let (model, revision) = workbook.shared_snapshot();
        if serde_json::to_vec(&request).map_or(true, |bytes| bytes.len() > MAX_REQUEST_BYTES) {
            return failure(
                None,
                None,
                revision,
                "resource_limit",
                "request exceeds 1 MiB",
            );
        }
        let (id, operation, arguments) = match parse_envelope(&request) {
            Ok(envelope) => envelope,
            Err(error) => {
                let id = request
                    .get("id")
                    .and_then(Value::as_str)
                    .filter(|id| id.len() <= 128);
                let operation = request
                    .get("operation")
                    .and_then(Value::as_str)
                    .filter(|operation| !operation.is_empty());
                return failure(id, operation, revision, &error.code, &error.message);
            }
        };
        let outcome = self.execute(
            workbook,
            (&model, revision),
            operation,
            arguments,
            id,
            index,
        );
        if workbook.revision() != revision {
            *index = None;
        }
        match outcome {
            Ok(result) => bounded_response(success(id, operation, workbook.revision(), result)),
            Err(error) => failure(
                id,
                Some(operation),
                workbook.revision(),
                &error.code,
                &error.message,
            ),
        }
    }
    /// Return a transport error with the current revision and no request identity.
    pub fn transport_error(&self, code: &str, message: &str) -> Value {
        let revision = self
            .state
            .lock()
            .map(|w| w.workbook.revision())
            .unwrap_or(0);
        failure(None, None, revision, code, message)
    }
    fn execute(
        &self,
        workbook: &OwnedWorkbook,
        snapshot: (&WorkbookModel, u64),
        operation: &str,
        arguments: &Arguments,
        id: Option<&str>,
        index: &mut Option<ReadIndex>,
    ) -> Result<Value> {
        // The model and the revision it was read at, as one pair.
        let (model, revision) = snapshot;
        match operation {
            "discover" => {
                only(arguments, &[])?;
                Ok(operation_catalog())
            }
            "describe" => {
                only(arguments, &[])?;
                Ok(json!({
                    "sheets":model.sheets.iter().map(|sheet|json!({"id":sheet.id,"name":sheet.name,"populated_cells":sheet.cells.len()})).collect::<Vec<_>>(),
                    "inputs":model.inputs,"outputs":model.outputs,
                    "limits":operation_catalog()["limits"],
                    "source":{"kind":if matches!(workbook,OwnedWorkbook::Imported(_)){"xlsx"}else{"authored"}}
                }))
            }
            "read" | "explain" => {
                read_page(snapshot, workbook, arguments, operation == "explain", index)
            }
            "calculate" => {
                only(arguments, &["outputs", "workers"])?;
                let workers = integer(arguments, "workers", Some(1), "invalid_request")?;
                if !(1..=8).contains(&workers) {
                    return Err(error("invalid_request", "workers must be between 1 and 8"));
                }
                let selected = select_outputs(model, arguments.get("outputs"))?;
                Ok(compact_report(&calculate_with_names(
                    selected,
                    workbook.names(),
                    workers as usize,
                    revision,
                )?))
            }
            "preview_inputs" | "set_inputs" => {
                let preview = operation == "preview_inputs";
                only(
                    arguments,
                    if preview {
                        &["values", "expected_revision", "outputs"]
                    } else {
                        &["values", "expected_revision"]
                    },
                )?;
                check_revision(revision, arguments, true)?;
                let values = input_values(arguments)?;
                let edits = toolkit::validate_inputs(model, &values).map_err(input_error)?;
                let (candidate, proposed) = validate_candidate(workbook, snapshot, &edits)?;
                if preview {
                    let before = select_outputs(model, arguments.get("outputs"))?;
                    let after = select_outputs(&candidate, arguments.get("outputs"))?;
                    let changes = edits.iter().map(|edit| {
                        let (sheet,address) = resolve(model, &edit.sheet, &edit.address).expect("validated input binding");
                        json!({"sheet":sheet.name,"address":address,"before":sheet.cells.get(&address).map(|cell| &cell.value).unwrap_or(&CellValue::Blank),"after":edit.value})
                    }).collect::<Vec<_>>();
                    let names = workbook.names();
                    // One shared context for both passes so volatiles do not
                    // re-roll across the before/after comparison.
                    let context = crate::CalcContext::capture(0);
                    let before_report =
                        calculate_with_names_ctx(before, names.clone(), 1, revision, &context)?;
                    let after_report =
                        calculate_with_names_ctx(after, names, 1, proposed, &context)?;
                    Ok(
                        json!({"applied":false,"base_revision":revision,"proposed_revision":proposed,"changes":changes,"before":compact_report(&before_report),"after":compact_report(&after_report)}),
                    )
                } else {
                    self.commit(workbook, snapshot, edits, proposed, (id, operation, None))
                }
            }
            "edit" => {
                only(arguments, &["edits", "expected_revision"])?;
                check_revision(revision, arguments, true)?;
                let raw = arguments
                    .get("edits")
                    .and_then(Value::as_array)
                    .ok_or_else(|| error("invalid_request", "edits must be an array"))?;
                if raw.is_empty() || raw.len() > MAX_ITEMS {
                    return Err(error(
                        "invalid_request",
                        "edits must contain 1 to 100 entries",
                    ));
                }
                let mut edits = Vec::with_capacity(raw.len());
                for item in raw {
                    let object = item
                        .as_object()
                        .ok_or_else(|| error("invalid_request", "each edit must be an object"))?;
                    only(object, &["sheet", "address", "value", "formula", "style"])?;
                    if matches!(workbook, OwnedWorkbook::Imported(_))
                        && object.contains_key("style")
                    {
                        return Err(error(
                            "unsupported_operation",
                            "imported style edits are unsupported",
                        ));
                    }
                    if (object.contains_key("value") && object.contains_key("formula"))
                        || !["value", "formula", "style"]
                            .iter()
                            .any(|name| object.contains_key(*name))
                    {
                        return Err(error(
                            "invalid_request",
                            "edit needs value, formula or style; value and formula are mutually exclusive",
                        ));
                    }
                    validate_scalar_property(object.get("value"))?;
                    edits.push(
                        serde_json::from_value::<Edit>(item.clone())
                            .map_err(|e| error("invalid_request", e.to_string()))?,
                    );
                }
                let (_, proposed) = validate_candidate(workbook, snapshot, &edits)?;
                self.commit(
                    workbook,
                    snapshot,
                    edits,
                    proposed,
                    (id, operation, Some(raw)),
                )
            }
            "export" => {
                only(arguments, &["filename", "expected_revision"])?;
                check_revision(revision, arguments, true)?;
                let filename = text(arguments, "filename", "invalid_request")?;
                if !safe_filename(filename) {
                    return Err(error(
                        "invalid_request",
                        "filename must be a single safe .xlsx name",
                    ));
                }
                let target = self.output_dir.join(filename);
                if target.symlink_metadata().is_ok() {
                    return Err(error("export_error", "output path already exists"));
                }
                // No file is created if any required result is unavailable.
                let selected = select_outputs(model, None)?;
                if !calculate_with_names(selected, workbook.names(), 1, revision)?
                    .diagnostics
                    .is_empty()
                {
                    return Err(error("export_error", "required calculation is unsupported"));
                }
                let path = match workbook {
                    OwnedWorkbook::Authored(_) => xlsx::export_xlsx(model, &target),
                    OwnedWorkbook::Imported(imported) => imported.export(&target),
                }
                .map_err(|e| error("export_error", e.to_string()))?;
                let bytes = std::fs::metadata(path)
                    .map_err(|e| error("export_error", e.to_string()))?
                    .len();
                Ok(json!({"filename":filename,"revision":revision,"bytes":bytes}))
            }
            _ => Err(error("unknown_operation", "unknown agent operation")),
        }
    }
    fn commit(
        &self,
        workbook: &OwnedWorkbook,
        snapshot: (&WorkbookModel, u64),
        edits: Vec<Edit>,
        proposed_revision: u64,
        context: (Option<&str>, &str, Option<&Vec<Value>>),
    ) -> Result<Value> {
        let (model, revision) = snapshot;
        let (id, operation, submitted) = context;
        let changed = edits
            .iter()
            .enumerate()
            .map(|(index, edit)| {
                let (sheet, address) =
                    resolve(model, &edit.sheet, &edit.address).expect("validated edit");
                let mut fields = Vec::new();
                for (name, present) in [
                    ("value", edit.value.is_some()),
                    ("formula", edit.formula.is_some()),
                    ("style", edit.style.is_some()),
                ] {
                    if submitted.map_or(present, |items| items[index].get(name).is_some()) {
                        fields.push(name);
                    }
                }
                json!({"sheet":sheet.name,"address":address,"fields":fields})
            })
            .collect::<Vec<_>>();
        let receipt = json!({"previous_revision":revision,"revision":proposed_revision,"changed_cells":changed});
        ensure_response_size(&success(id, operation, proposed_revision, receipt.clone()))?;
        workbook.apply(edits, revision)?;
        Ok(receipt)
    }
}

fn export_directory(path: &Path) -> Result<PathBuf> {
    std::fs::create_dir_all(path).map_err(|e| error("export_error", e.to_string()))?;
    std::fs::canonicalize(path).map_err(|e| error("export_error", e.to_string()))
}
fn error(code: &str, message: impl Into<String>) -> ToolkitError {
    ToolkitError::new(code, message)
}
fn input_error(mut error: ToolkitError) -> ToolkitError {
    if error.code == "unknown_input" {
        error.code = "invalid_input".into();
    }
    error
}
fn parse_envelope(request: &Value) -> Result<(Option<&str>, &str, &Arguments)> {
    let envelope = request
        .as_object()
        .ok_or_else(|| error("invalid_request", "request must be an object"))?;
    only(envelope, &["id", "operation", "arguments"])?;
    let id = match envelope.get("id") {
        None => None,
        Some(Value::String(id)) if id.len() <= 128 => Some(id.as_str()),
        _ => {
            return Err(error(
                "invalid_request",
                "id must be text of at most 128 UTF-8 bytes",
            ));
        }
    };
    let operation = text(envelope, "operation", "invalid_request")?;
    // A static empty map avoids modifying or cloning the caller's envelope.
    static EMPTY: std::sync::OnceLock<Arguments> = std::sync::OnceLock::new();
    let arguments = match envelope.get("arguments") {
        None => EMPTY.get_or_init(Map::new),
        Some(Value::Object(arguments)) => arguments,
        _ => return Err(error("invalid_request", "arguments must be an object")),
    };
    Ok((id, operation, arguments))
}
fn only(arguments: &Arguments, names: &[&str]) -> Result<()> {
    if arguments.keys().any(|name| !names.contains(&name.as_str())) {
        return Err(error("invalid_request", "unknown argument property"));
    }
    Ok(())
}
fn text<'a>(arguments: &'a Arguments, name: &str, _code: &str) -> Result<&'a str> {
    arguments
        .get(name)
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .ok_or_else(|| error("invalid_request", format!("{name} must be nonempty text")))
}

fn integer(arguments: &Arguments, name: &str, default: Option<u64>, code: &str) -> Result<u64> {
    match arguments.get(name) {
        None => default.ok_or_else(|| error(code, format!("{name} is required"))),
        Some(value) => value
            .as_u64()
            .ok_or_else(|| error(code, format!("{name} must be a nonnegative integer"))),
    }
}
fn check_revision(revision: u64, arguments: &Arguments, required: bool) -> Result<()> {
    if required || arguments.contains_key("expected_revision") {
        let expected = integer(arguments, "expected_revision", None, "invalid_request")?;
        if expected != revision {
            return Err(error(
                "revision_conflict",
                "expected revision does not match current revision",
            ));
        }
    }
    Ok(())
}
fn validate_scalar_property(value: Option<&Value>) -> Result<()> {
    if let Some(Value::Object(object)) = value {
        only(object, &["error", "message"])?;
        if object.get("error").and_then(Value::as_str).is_none()
            || object
                .get("message")
                .is_some_and(|value| !value.is_string())
        {
            return Err(error("invalid_request", "error and message must be text"));
        }
    }
    Ok(())
}
fn input_values(arguments: &Arguments) -> Result<BTreeMap<String, CellValue>> {
    let values = arguments
        .get("values")
        .and_then(Value::as_object)
        .ok_or_else(|| error("invalid_request", "values must be an object"))?;
    if values.is_empty() || values.len() > MAX_ITEMS {
        return Err(error(
            "invalid_request",
            "values must contain 1 to 100 named inputs",
        ));
    }
    for value in values.values() {
        validate_scalar_property(Some(value))?;
    }
    serde_json::from_value(Value::Object(values.clone()))
        .map_err(|e| error("invalid_input", e.to_string()))
}
/// Apply the edits to a detached copy seeded at the snapshot's revision, and
/// return the candidate model with the revision the commit would produce.
fn validate_candidate(
    workbook: &OwnedWorkbook,
    snapshot: (&WorkbookModel, u64),
    edits: &[Edit],
) -> Result<(WorkbookModel, u64)> {
    let (model, revision) = snapshot;
    let candidate = Session::with_names_at(model.clone(), workbook.names(), revision)?;
    let proposed = candidate.apply(edits.to_vec(), Some(revision))?;
    workbook.validate_imported(edits)?;
    Ok((candidate.snapshot(), proposed))
}
fn select_outputs(model: &WorkbookModel, outputs: Option<&Value>) -> Result<WorkbookModel> {
    let names = match outputs {
        None => model.outputs.keys().cloned().collect::<Vec<_>>(),
        Some(Value::Array(names)) => names
            .iter()
            .map(|v| {
                v.as_str()
                    .filter(|name| !name.is_empty())
                    .map(str::to_owned)
                    .ok_or_else(|| error("invalid_request", "output names must be text"))
            })
            .collect::<Result<Vec<_>>>()?,
        _ => return Err(error("invalid_request", "outputs must be an array")),
    };
    if names.is_empty() && outputs.is_none() {
        return Err(error(
            "invalid_input",
            "explicit output bindings are required",
        ));
    }
    if names.is_empty()
        || names.len() > MAX_ITEMS
        || names.iter().collect::<BTreeSet<_>>().len() != names.len()
    {
        return Err(error(
            "invalid_request",
            "outputs must contain 1 to 100 unique bindings",
        ));
    }
    let mut selected = model.clone();
    selected.outputs = names
        .into_iter()
        .map(|name| {
            model
                .outputs
                .get(&name)
                .cloned()
                .map(|binding| (name, binding))
                .ok_or_else(|| error("invalid_input", "unknown output binding"))
        })
        .collect::<Result<_>>()?;
    Ok(selected)
}
fn compact_report(report: &CalculationReport) -> Value {
    json!({"revision":report.revision,"outputs":report.outputs,
        "diagnostics":report.diagnostics.iter().take(MAX_ITEMS).collect::<Vec<_>>(),
        "diagnostic_count":report.diagnostics.len(),"diagnostics_truncated":report.diagnostics.len()>MAX_ITEMS,
        "evaluated_cell_count":report.evaluated_cells.len(),"stale":report.stale})
}
fn resolve<'a>(
    model: &'a WorkbookModel,
    sheet: &str,
    address: &str,
) -> Result<(&'a toolkit::Sheet, String)> {
    let sheet = model
        .sheets
        .iter()
        .find(|s| s.name.eq_ignore_ascii_case(sheet))
        .ok_or_else(|| error("invalid_reference", "unknown worksheet"))?;
    let reference = CellReference::parse(None, address)?;
    Ok((
        sheet,
        crate::encode_ref(reference.column as usize, reference.row as usize),
    ))
}
fn label(model: &WorkbookModel, sheet: &str, address: &str) -> Result<String> {
    let (sheet, address) = resolve(model, sheet, address)?;
    Ok(format!("{}!{}", sheet.name, address))
}
/// Calculate a detached copy with the workbook's defined-name table, at the
/// revision the report must carry. The copy itself carries neither.
fn calculate_with_names(
    model: WorkbookModel,
    names: Option<crate::DefinedNames>,
    workers: usize,
    revision: u64,
) -> Result<CalculationReport> {
    Ok(Session::with_names_at(model, names, revision)?.calculate(workers))
}

/// Like [`calculate_with_names`], with a pinned calculation context.
fn calculate_with_names_ctx(
    model: WorkbookModel,
    names: Option<crate::DefinedNames>,
    workers: usize,
    revision: u64,
    context: &crate::CalcContext,
) -> Result<CalculationReport> {
    Ok(Session::with_names_at(model, names, revision)?.calculate_with(workers, context))
}

// A page token is valid for one revision. Retain one inspection and one
// ordered selection, never calculated values (even at an unchanged revision).
struct ReadIndex {
    revision: u64,
    inspection: Value,
    selection: Option<Selection>,
}
struct Selection {
    selector: Arguments,
    ordered: Vec<Position>,
    diagnostics: Vec<usize>,
}
type Position = (usize, u32, u32, String);

fn order_selection(
    model: &WorkbookModel,
    inspection: &Value,
    arguments: &Arguments,
) -> Result<Vec<Position>> {
    let dependencies = inspection.get("dependencies").and_then(Value::as_object);
    let mut ordered = Vec::new();
    if arguments.contains_key("output") {
        let mut selected = BTreeSet::new();
        let output = text(arguments, "output", "invalid_input")?;
        let output_binding = model
            .outputs
            .get(output)
            .ok_or_else(|| error("invalid_input", "unknown output binding"))?;
        let mut pending = vec![label(
            model,
            &output_binding.sheet,
            &output_binding.address,
        )?];
        while let Some(current) = pending.pop() {
            if selected.insert(current.clone())
                && let Some(direct) = dependencies
                    .and_then(|d| d.get(&current))
                    .and_then(Value::as_array)
            {
                pending.extend(direct.iter().filter_map(Value::as_str).map(str::to_owned));
            }
        }
        let sheet_indices: BTreeMap<_, _> = model
            .sheets
            .iter()
            .enumerate()
            .map(|(i, s)| (s.name.as_str(), i))
            .collect();
        ordered = selected
            .into_iter()
            .map(|key| {
                let (sheet, address) = key.rsplit_once('!').expect("engine cell label");
                let index = sheet_indices[sheet];
                let cell = CellReference::parse(None, address).expect("engine reference");
                (index, cell.row, cell.column, key)
            })
            .collect::<Vec<_>>();
    } else {
        let sheet_name = text(arguments, "sheet", "invalid_reference")?;
        let (index, sheet) = model
            .sheets
            .iter()
            .enumerate()
            .find(|(_, s)| s.name.eq_ignore_ascii_case(sheet_name))
            .ok_or_else(|| error("invalid_reference", "unknown worksheet"))?;
        let range = if arguments.contains_key("range") {
            let range = text(arguments, "range", "invalid_reference")?;
            let (start, end) = range.split_once(':').unwrap_or((range, range));
            let start = CellReference::parse(None, start)?;
            let end = CellReference::parse(None, end)?;
            if start.row > end.row || start.column > end.column {
                return Err(error("invalid_reference", "range bounds are reversed"));
            }
            Some((start, end))
        } else {
            None
        };
        for address in sheet.cells.keys() {
            let cell = CellReference::parse(None, address)?;
            if range.as_ref().is_none_or(|(start, end)| {
                cell.row >= start.row
                    && cell.row <= end.row
                    && cell.column >= start.column
                    && cell.column <= end.column
            }) {
                ordered.push((
                    index,
                    cell.row,
                    cell.column,
                    format!("{}!{address}", sheet.name),
                ));
            }
        }
    }
    ordered.sort_unstable();
    Ok(ordered)
}

// Store diagnostic positions rather than copying unbounded messages into the
// page index. Global diagnostics belong to every selection.
fn relevant_diagnostics(
    model: &WorkbookModel,
    ordered: &[Position],
    diagnostics: &[Value],
) -> Vec<usize> {
    if diagnostics.is_empty() {
        return Vec::new();
    }
    let sheets: BTreeMap<_, _> = model
        .sheets
        .iter()
        .enumerate()
        .map(|(i, sheet)| (sheet.name.as_str(), i))
        .collect();
    diagnostics
        .iter()
        .enumerate()
        .filter_map(|(index, diagnostic)| {
            let (Some(sheet), Some(address)) =
                (diagnostic["sheet"].as_str(), diagnostic["address"].as_str())
            else {
                return Some(index);
            };
            let sheet_index = *sheets.get(sheet)?;
            let cell = CellReference::parse(None, address).ok()?;
            ordered
                .binary_search_by_key(&(sheet_index, cell.row, cell.column), |(i, r, c, _)| {
                    (*i, *r, *c)
                })
                .ok()?;
            Some(index)
        })
        .collect()
}

fn read_page(
    snapshot: (&WorkbookModel, u64),
    workbook: &OwnedWorkbook,
    arguments: &Arguments,
    explain: bool,
    cache: &mut Option<ReadIndex>,
) -> Result<Value> {
    let (model, revision) = snapshot;
    only(
        arguments,
        if explain {
            &["output", "offset", "limit", "expected_revision"]
        } else {
            &[
                "sheet",
                "range",
                "output",
                "offset",
                "limit",
                "expected_revision",
            ]
        },
    )?;
    let offset = integer(arguments, "offset", Some(0), "invalid_request")?;
    let limit = integer(arguments, "limit", Some(40), "invalid_request")?;
    if !(1..=100).contains(&limit) {
        return Err(error("invalid_request", "limit must be between 1 and 100"));
    }
    check_revision(revision, arguments, offset > 0)?;
    if arguments.contains_key("sheet") == arguments.contains_key("output") {
        return Err(error(
            "invalid_request",
            "select exactly one sheet or output",
        ));
    }
    if arguments.contains_key("range") && !arguments.contains_key("sheet") {
        return Err(error("invalid_request", "range requires sheet"));
    }

    if cache
        .as_ref()
        .is_none_or(|index| index.revision != revision)
    {
        *cache = Some(ReadIndex {
            revision,
            inspection: toolkit::inspect_with_names(model, workbook.names().as_ref()),
            selection: None,
        });
    }
    let index = cache.as_mut().expect("initialized read index");
    let diagnostics = index.inspection["diagnostics"]
        .as_array()
        .map(Vec::as_slice)
        .unwrap_or_default();
    let selector = ["sheet", "range", "output"]
        .into_iter()
        .filter_map(|k| arguments.get(k).map(|v| (k.to_owned(), v.clone())))
        .collect::<Arguments>();
    if index
        .selection
        .as_ref()
        .is_none_or(|s| s.selector != selector)
    {
        let ordered = order_selection(model, &index.inspection, arguments)?;
        let diagnostics = relevant_diagnostics(model, &ordered, diagnostics);
        index.selection = Some(Selection {
            selector,
            ordered,
            diagnostics,
        });
    }
    let selection = index.selection.as_ref().expect("validated selection");
    let ordered = &selection.ordered;
    let dependencies = index
        .inspection
        .get("dependencies")
        .and_then(Value::as_object);
    let report = if explain {
        let output = text(arguments, "output", "invalid_input")?;
        let selected_model = select_outputs(model, Some(&json!([output])))?;
        Some(calculate_with_names(
            selected_model,
            workbook.names(),
            1,
            revision,
        )?)
    } else {
        None
    };
    let start = usize::try_from(offset)
        .unwrap_or(usize::MAX)
        .min(ordered.len());
    let end = start.saturating_add(limit as usize).min(ordered.len());
    let mut cells = Vec::with_capacity(end - start);
    for (sheet_index, _, _, key) in &ordered[start..end] {
        let sheet = &model.sheets[*sheet_index];
        let address = key.rsplit_once('!').unwrap().1;
        let cell = sheet.cells.get(address);
        let direct = dependencies
            .and_then(|d| d.get(key))
            .and_then(Value::as_array)
            .map(Vec::as_slice)
            .unwrap_or_default();
        let mut record = json!({
            "sheet_id": sheet.id, "sheet": sheet.name, "address": address,
            "content": cell.map(|c| json!(c)).unwrap_or_else(|| json!({"value":null})),
            "dependencies": &direct[..direct.len().min(MAX_ITEMS)],
            "dependency_count": direct.len(), "dependencies_truncated": direct.len() > MAX_ITEMS
        });
        if let Some(report) = &report {
            let value = report.values.get(key);
            let origin = if value.is_none() {
                "unavailable"
            } else if cell.is_some_and(|cell| cell.formula.is_some()) {
                "calculated"
            } else if cell.is_none_or(|cell| cell.value == CellValue::Blank) {
                "blank"
            } else {
                "authored"
            };
            record["calculated_value"] = json!(value);
            record["value_origin"] = json!(origin);
        }
        cells.push(record);
    }
    let calculated;
    let matches;
    let (diagnostics, relevant) = if let Some(report) = &report {
        calculated = json!(report.diagnostics);
        let items = calculated.as_array().expect("diagnostic list").as_slice();
        matches = relevant_diagnostics(model, ordered, items);
        (items, &matches)
    } else {
        (diagnostics, &selection.diagnostics)
    };
    let mut page = json!({
        "cells": cells, "offset": offset, "limit": limit, "total_cells": ordered.len(),
        "next_offset": (end < ordered.len()).then_some(end), "truncated": end < ordered.len(),
        "diagnostics": relevant.iter().take(MAX_ITEMS).map(|&i| &diagnostics[i]).collect::<Vec<_>>(),
        "diagnostic_count": relevant.len(), "diagnostics_truncated": relevant.len() > MAX_ITEMS
    });
    if let Some(report) = report {
        let output = text(arguments, "output", "invalid_input")?;
        page["output"] = json!(output);
        page["binding"] = json!(model.outputs.get(output));
        page["value"] = json!(report.outputs.get(output));
    }
    Ok(page)
}
fn safe_filename(filename: &str) -> bool {
    let Some(stem) = filename.strip_suffix(".xlsx") else {
        return false;
    };
    (1..=120).contains(&stem.len())
        && stem.as_bytes()[0].is_ascii_alphanumeric()
        && stem
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}
fn success(id: Option<&str>, operation: &str, revision: u64, result: Value) -> Value {
    json!({"schema_version":1,"id":id,"operation":operation,"ok":true,"revision":revision,"result":result})
}
fn failure(
    id: Option<&str>,
    operation: Option<&str>,
    revision: u64,
    code: &str,
    message: &str,
) -> Value {
    let message = message.chars().take(4096).collect::<String>();
    let response = json!({"schema_version":1,"id":id,"operation":operation,"ok":false,"revision":revision,"error":{"code":code,"message":message}});
    if serde_json::to_vec(&response).map_or(true, |bytes| bytes.len() > MAX_RESPONSE_BYTES) {
        json!({"schema_version":1,"id":id,"operation":null,"ok":false,"revision":revision,"error":{"code":"resource_limit","message":"response metadata exceeds 256 KiB"}})
    } else {
        response
    }
}
fn ensure_response_size(response: &Value) -> Result<()> {
    if serde_json::to_vec(response).map_or(true, |bytes| bytes.len() > MAX_RESPONSE_BYTES) {
        Err(error(
            "resource_limit",
            "response exceeds 256 KiB; request a smaller page or output selection",
        ))
    } else {
        Ok(())
    }
}
fn bounded_response(response: Value) -> Value {
    if let Err(error) = ensure_response_size(&response) {
        failure(
            response["id"].as_str(),
            response["operation"].as_str(),
            response["revision"].as_u64().unwrap_or(0),
            &error.code,
            &error.message,
        )
    } else {
        response
    }
}

/// Process bounded JSON lines, draining oversized lines before accepting the next
/// request. The buffer never grows past the request limit, even without a newline.
pub fn serve_json_lines<R: BufRead, W: Write>(
    agent: &AgentWorkbook,
    mut reader: R,
    mut writer: W,
) -> io::Result<()> {
    loop {
        let mut line = Vec::new();
        let mut oversized = false;
        let mut received = false;
        loop {
            let chunk = reader.fill_buf()?;
            if chunk.is_empty() {
                break;
            }
            received = true;
            let newline = chunk.iter().position(|b| *b == b'\n');
            let count = newline.unwrap_or(chunk.len());
            if !oversized {
                if line.len().saturating_add(count) > MAX_REQUEST_BYTES {
                    oversized = true;
                    line.clear();
                } else {
                    line.extend_from_slice(&chunk[..count]);
                }
            }
            reader.consume(count + usize::from(newline.is_some()));
            if newline.is_some() {
                break;
            }
        }
        if !received {
            break;
        }
        let response = if oversized {
            agent.transport_error("resource_limit", "request exceeds 1 MiB")
        } else {
            match std::str::from_utf8(&line) {
                Err(_) => agent.transport_error(
                    "invalid_request",
                    "request line must contain valid UTF-8 JSON",
                ),
                Ok(text) => match crate::model::screen_json_text(text) {
                    Err(error) if error.code == "resource_limit" => {
                        agent.transport_error("resource_limit", &error.message)
                    }
                    Err(_) => agent.transport_error(
                        "invalid_request",
                        "request line must contain valid UTF-8 JSON",
                    ),
                    Ok(()) => match serde_json::from_str(text) {
                        Ok(request) => agent.handle(request),
                        Err(_) => agent.transport_error(
                            "invalid_request",
                            "request line must contain valid UTF-8 JSON",
                        ),
                    },
                },
            }
        };
        serde_json::to_writer(&mut writer, &response)?;
        writer.write_all(b"\n")?;
        writer.flush()?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::toolkit::{Cell, CellAddress, InputBinding, Sheet};
    use std::sync::atomic::{AtomicU64, Ordering};

    fn directory() -> PathBuf {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "workbook-forge-agent-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir_all(&path).unwrap();
        path
    }
    fn scenario() -> AgentWorkbook {
        AgentWorkbook::new(toolkit::operating_scenario(), directory()).unwrap()
    }
    fn call(agent: &AgentWorkbook, operation: &str, arguments: Value) -> Value {
        agent.handle(json!({"id":"test","operation":operation,"arguments":arguments}))
    }
    fn ok(response: Value) -> Value {
        assert_eq!(response["ok"], true, "{response}");
        response["result"].clone()
    }
    fn code(response: Value, expected: &str) {
        assert_eq!(response["ok"], false, "{response}");
        assert_eq!(response["error"]["code"], expected, "{response}");
    }

    #[test]
    fn scenario_preview_commit_explain_export_and_reimport() {
        let agent = scenario();
        assert_eq!(
            ok(call(&agent, "discover", json!({})))["profile"],
            "agent-workbook-v1"
        );
        let description = ok(call(&agent, "describe", json!({})));
        assert_eq!(description["source"]["kind"], "authored");
        assert!(description.get("cells").is_none());
        let preview = ok(call(
            &agent,
            "preview_inputs",
            json!({"values":{"unit_price":25},"expected_revision":0}),
        ));
        assert_eq!(preview["applied"], false);
        assert_eq!(preview["before"]["outputs"]["profit"], 1440.0);
        assert_eq!(preview["after"]["outputs"]["profit"], 3290.0);
        assert_eq!(preview["proposed_revision"], 1);
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 0);
        let receipt = ok(call(
            &agent,
            "set_inputs",
            json!({"values":{"unit_price":25},"expected_revision":0}),
        ));
        assert_eq!(receipt["revision"], 1);
        assert_eq!(receipt["changed_cells"][0]["fields"], json!(["value"]));
        let report = ok(call(&agent, "calculate", json!({"workers":2})));
        assert_eq!(report["outputs"]["revenue"], 9250.0);
        assert_eq!(report["outputs"]["profit"], 3290.0);
        assert!(
            (report["outputs"]["break_even_units"].as_f64().unwrap() - 1000.0 / 17.0).abs() < 1e-12
        );
        assert!(report.get("values").is_none());
        let explanation = ok(call(&agent, "explain", json!({"output":"profit"})));
        assert_eq!(explanation["value"], 3290.0);
        assert!(
            explanation["cells"]
                .as_array()
                .unwrap()
                .iter()
                .any(|cell| cell["value_origin"] == "calculated")
        );
        let exported = ok(call(
            &agent,
            "export",
            json!({"filename":"scenario.xlsx","expected_revision":1}),
        ));
        assert!(exported["bytes"].as_u64().unwrap() > 0);
        let bindings = toolkit::operating_scenario();
        let imported = xlsx::import_xlsx(
            agent.output_dir.join("scenario.xlsx"),
            bindings.inputs,
            bindings.outputs,
        )
        .unwrap();
        assert_eq!(
            serde_json::to_value(imported.calculate(1)).unwrap()["outputs"]["profit"],
            3290.0
        );
        code(
            call(
                &agent,
                "export",
                json!({"filename":"scenario.xlsx","expected_revision":1}),
            ),
            "export_error",
        );
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 1);
    }
    #[test]
    fn request_errors_are_atomic_and_revision_checks_are_exact() {
        let agent = scenario();
        for arguments in [
            json!({"values":{"unit_price":-1},"expected_revision":0}),
            json!({"values":{"missing":1},"expected_revision":0}),
        ] {
            code(call(&agent, "set_inputs", arguments), "invalid_input");
        }
        code(
            call(
                &agent,
                "edit",
                json!({"edits":[{"sheet":"Assumptions","address":"B1","value":25},{"sheet":"missing","address":"A1","value":2}],"expected_revision":0}),
            ),
            "invalid_reference",
        );
        for arguments in [
            json!({"edits":[],"expected_revision":0}),
            json!({"edits":[{"sheet":"Assumptions","address":"B1"}],"expected_revision":0}),
            json!({"edits":[{"sheet":"Assumptions","address":"B1","value":25,"formula":null}],"expected_revision":0}),
        ] {
            code(call(&agent, "edit", arguments), "invalid_request");
        }
        code(
            call(
                &agent,
                "set_inputs",
                json!({"values":{"unit_price":25},"expected_revision":true}),
            ),
            "invalid_request",
        );
        code(
            call(&agent, "calculate", json!({"workers":1.0})),
            "invalid_request",
        );
        code(
            call(&agent, "calculate", json!({"outputs":["profit","profit"]})),
            "invalid_request",
        );
        code(
            call(
                &agent,
                "export",
                json!({"filename":"../bad.xlsx","expected_revision":0}),
            ),
            "invalid_request",
        );
        code(
            call(&agent, "describe", json!({"ignored":true})),
            "invalid_request",
        );
        code(
            call(
                &agent,
                "set_inputs",
                json!({"values":{"unit_price":25},"expected_revision":1}),
            ),
            "revision_conflict",
        );
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 0);
        assert_eq!(
            ok(call(&agent, "calculate", json!({})))["outputs"]["profit"],
            1440.0
        );
    }
    #[test]
    fn output_selection_and_trace_do_not_use_imported_caches() {
        let mut sheet = Sheet::new("A!B");
        sheet.cells.insert("B1".into(), Cell::formula("=A1+1"));
        sheet.cells.insert(
            "C1".into(),
            Cell {
                cached_value: Some(CellValue::Number(999.0)),
                ..Cell::formula("=UNIMPLEMENTED(1)")
            },
        );
        let model = WorkbookModel {
            sheets: vec![sheet],
            outputs: BTreeMap::from([
                ("good".into(), CellAddress::new("A!B", "B1")),
                ("bad".into(), CellAddress::new("A!B", "C1")),
            ]),
            ..WorkbookModel::default()
        };
        let agent = AgentWorkbook::new(model, directory()).unwrap();
        let report = ok(call(&agent, "calculate", json!({"outputs":["good"]})));
        assert_eq!(report["outputs"]["good"], 1.0);
        assert_eq!(report["diagnostic_count"], 0);
        let trace = ok(call(&agent, "explain", json!({"output":"good"})));
        assert_eq!(trace["total_cells"], 2);
        assert_eq!(trace["cells"][0]["address"], "A1");
        assert_eq!(trace["cells"][0]["value_origin"], "blank");
        assert_eq!(trace["cells"][0]["content"], json!({"value":null}));
        let bad = ok(call(&agent, "explain", json!({"output":"bad"})));
        assert_eq!(bad["value"], Value::Null);
        assert_eq!(bad["cells"][0]["value_origin"], "unavailable");
        assert_eq!(bad["cells"][0]["content"]["cached_value"], 999.0);
        assert_eq!(bad["cells"][0]["calculated_value"], Value::Null);
        code(
            call(
                &agent,
                "export",
                json!({"filename":"unsupported.xlsx","expected_revision":0}),
            ),
            "export_error",
        );
        assert!(!agent.output_dir.join("unsupported.xlsx").exists());
    }
    #[test]
    fn paginated_closures_include_blanks_and_clip_dependencies() {
        let mut sheet = Sheet::new("Sheet");
        sheet
            .cells
            .insert("B1".into(), Cell::formula("=SUM(A1:A150)"));
        let model = WorkbookModel {
            sheets: vec![sheet],
            outputs: BTreeMap::from([("sum".into(), CellAddress::new("Sheet", "B1"))]),
            ..WorkbookModel::default()
        };
        let agent = AgentWorkbook::new(model, directory()).unwrap();
        let first = ok(call(&agent, "read", json!({"output":"sum","limit":2})));
        assert_eq!(first["total_cells"], 151);
        assert_eq!(first["next_offset"], 2);
        assert_eq!(first["cells"][1]["address"], "B1");
        assert_eq!(first["cells"][1]["dependency_count"], 150);
        assert_eq!(
            first["cells"][1]["dependencies"].as_array().unwrap().len(),
            100
        );
        assert_eq!(first["cells"][1]["dependencies_truncated"], true);
        code(
            call(&agent, "read", json!({"output":"sum","offset":2})),
            "invalid_request",
        );
        let next = ok(call(
            &agent,
            "read",
            json!({"output":"sum","offset":2,"expected_revision":0,"limit":2}),
        ));
        assert_eq!(next["cells"][0]["address"], "A2");
        ok(call(
            &agent,
            "edit",
            json!({"edits":[{"sheet":"Sheet","address":"A1","value":2}],"expected_revision":0}),
        ));
        code(
            call(
                &agent,
                "read",
                json!({"output":"sum","offset":2,"expected_revision":0}),
            ),
            "revision_conflict",
        );
    }
    #[test]
    fn oversized_responses_refuse_reads_but_not_compact_mutations() {
        let mut sheet = Sheet::new("Large");
        for row in 1..=10 {
            sheet.cells.insert(
                format!("A{row}"),
                Cell::value(CellValue::Text("é".repeat(32000))),
            );
        }
        let agent = AgentWorkbook::new(
            WorkbookModel {
                sheets: vec![sheet],
                ..WorkbookModel::default()
            },
            directory(),
        )
        .unwrap();
        code(
            call(&agent, "read", json!({"sheet":"Large"})),
            "resource_limit",
        );
        let receipt = ok(call(
            &agent,
            "edit",
            json!({"edits":[{"sheet":"Large","address":"A1","value":"x".repeat(32000),"style":null}],"expected_revision":0}),
        ));
        assert_eq!(
            receipt["changed_cells"][0]["fields"],
            json!(["value", "style"])
        );
        assert_eq!(receipt["revision"], 1);
        let huge = agent.handle(json!({"operation":"X".repeat(MAX_RESPONSE_BYTES)}));
        code(huge.clone(), "resource_limit");
        assert!(serde_json::to_vec(&huge).unwrap().len() <= MAX_RESPONSE_BYTES);
    }
    #[test]
    fn line_transport_drains_overflow_and_continues_after_invalid_utf8() {
        let agent = scenario();
        let mut input = vec![b'x'; MAX_REQUEST_BYTES + 10];
        input.extend_from_slice(
            b"\n\xff\n{not json}\n{\"operation\":\"describe\"}\n{\"operation\":\"calculate\"}",
        );
        let mut output = Vec::new();
        serve_json_lines(&agent, std::io::Cursor::new(input), &mut output).unwrap();
        let responses = output
            .split(|b| *b == b'\n')
            .filter(|line| !line.is_empty())
            .map(|line| serde_json::from_slice::<Value>(line).unwrap())
            .collect::<Vec<_>>();
        assert_eq!(responses.len(), 5);
        code(responses[0].clone(), "resource_limit");
        code(responses[1].clone(), "invalid_request");
        code(responses[2].clone(), "invalid_request");
        assert_eq!(responses[3]["ok"], true);
        assert_eq!(responses[4]["ok"], true);
    }

    #[test]
    fn a_deeply_nested_line_is_limited_and_a_duplicate_key_is_invalid() {
        let agent = scenario();
        let mut nested = vec![b'['; 200];
        nested.extend(std::iter::repeat_n(b']', 200));
        nested.extend_from_slice(
            b"\n{\"operation\":\"describe\",\"operation\":\"calculate\"}\n{\"operation\":\"describe\"}\n",
        );
        let mut output = Vec::new();
        serve_json_lines(&agent, std::io::Cursor::new(nested), &mut output).unwrap();
        let responses = output
            .split(|byte| *byte == b'\n')
            .filter(|line| !line.is_empty())
            .map(|line| serde_json::from_slice::<Value>(line).unwrap())
            .collect::<Vec<_>>();
        assert_eq!(responses.len(), 3);
        code(responses[0].clone(), "resource_limit");
        code(responses[1].clone(), "invalid_request");
        assert_eq!(responses[2]["ok"], true);
    }
    #[test]
    fn imported_preview_and_edits_enforce_the_preservation_boundary() {
        let root = directory();
        let model = toolkit::operating_scenario();
        let source = root.join("source.xlsx");
        xlsx::export_xlsx(&model, &source).unwrap();
        let source_bytes = std::fs::read(&source).unwrap();
        let imported = xlsx::import_xlsx(&source, model.inputs, model.outputs).unwrap();
        let agent = AgentWorkbook::from_imported(imported, &root).unwrap();
        assert_eq!(
            ok(call(&agent, "describe", json!({})))["source"]["kind"],
            "xlsx"
        );
        ok(call(
            &agent,
            "preview_inputs",
            json!({"values":{"unit_price":25},"expected_revision":0}),
        ));
        code(
            call(
                &agent,
                "edit",
                json!({"edits":[{"sheet":"Assumptions","address":"B1","value":25,"style":null}],"expected_revision":0}),
            ),
            "unsupported_operation",
        );
        // Absent cells inside the grid are insertions now; past Excel's last
        // column the agent's address check refuses the edit.
        code(
            call(
                &agent,
                "edit",
                json!({"edits":[{"sheet":"Assumptions","address":"XFE99","value":1}],"expected_revision":0}),
            ),
            "invalid_reference",
        );
        ok(call(
            &agent,
            "set_inputs",
            json!({"values":{"unit_price":25},"expected_revision":0}),
        ));
        ok(call(
            &agent,
            "export",
            json!({"filename":"edited.xlsx","expected_revision":1}),
        ));
        assert_eq!(std::fs::read(&source).unwrap(), source_bytes);
        let mut input = InputBinding::number("Assumptions", "Z99", None, None);
        input.required = false;
        let imported = xlsx::import_xlsx(
            &source,
            BTreeMap::from([("missing".into(), input)]),
            BTreeMap::from([("price".into(), CellAddress::new("Assumptions", "B1"))]),
        )
        .unwrap();
        let agent = AgentWorkbook::from_imported(imported, &root).unwrap();
        // An input bound to a cell the XLSX does not hold is an absent-cell
        // insertion: it previews and applies like any other input.
        for operation in ["preview_inputs", "set_inputs"] {
            ok(call(
                &agent,
                operation,
                json!({"values":{"missing":1},"expected_revision":0}),
            ));
        }
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 1);
    }

    /// Every revision on the wire follows the session, not a base of 0: the
    /// detached preview and export sessions are seeded with it.
    #[test]
    fn preview_and_export_at_a_base_revision_above_zero() {
        let agent = scenario();
        for (revision, price) in [(0, 22), (1, 25)] {
            let receipt = ok(call(
                &agent,
                "set_inputs",
                json!({"values":{"unit_price":price},"expected_revision":revision}),
            ));
            assert_eq!(receipt["previous_revision"], revision);
            assert_eq!(receipt["revision"], revision + 1);
        }
        let response = call(
            &agent,
            "preview_inputs",
            json!({"values":{"unit_price":30},"expected_revision":2}),
        );
        assert_eq!(response["revision"], 2);
        let preview = ok(response);
        assert_eq!(preview["base_revision"], 2);
        assert_eq!(preview["proposed_revision"], 3);
        assert_eq!(preview["before"]["revision"], 2);
        assert_eq!(preview["after"]["revision"], 3);
        // 370 units are sold, so profit rises by 370 for each unit of price:
        // 1440 at 20, 3290 at 25 and 5140 at 30.
        assert_eq!(preview["before"]["outputs"]["profit"], 3290.0);
        assert_eq!(preview["after"]["outputs"]["profit"], 5140.0);
        let response = call(&agent, "calculate", json!({}));
        assert_eq!(response["revision"], 2);
        assert_eq!(ok(response)["revision"], 2);
        let response = call(
            &agent,
            "export",
            json!({"filename":"base.xlsx","expected_revision":2}),
        );
        assert_eq!(response["revision"], 2);
        assert_eq!(ok(response)["revision"], 2);
        code(
            call(
                &agent,
                "preview_inputs",
                json!({"values":{"unit_price":30},"expected_revision":0}),
            ),
            "revision_conflict",
        );
    }
    /// A v1 document written before the revision left the model still answers
    /// at the revision it carried (spec 09 step 1).
    #[test]
    fn a_legacy_document_revision_seeds_the_wire_revision() {
        let mut document = serde_json::to_value(toolkit::operating_scenario()).unwrap();
        document["revision"] = json!(5);
        let (model, legacy) =
            toolkit::read_document(&serde_json::to_vec(&document).unwrap()).unwrap();
        assert_eq!(legacy, 5);
        let agent = AgentWorkbook::new_at(model, legacy, directory()).unwrap();
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 5);
        assert_eq!(ok(call(&agent, "calculate", json!({})))["revision"], 5);
        code(
            call(
                &agent,
                "set_inputs",
                json!({"values":{"unit_price":25},"expected_revision":0}),
            ),
            "revision_conflict",
        );
        let response = call(
            &agent,
            "set_inputs",
            json!({"values":{"unit_price":25},"expected_revision":5}),
        );
        assert_eq!(response["revision"], 6);
        let receipt = ok(response);
        assert_eq!(receipt["previous_revision"], 5);
        assert_eq!(receipt["revision"], 6);
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 6);
        // The same document without the key starts at 0.
        document.as_object_mut().unwrap().remove("revision");
        let (model, legacy) =
            toolkit::read_document(&serde_json::to_vec(&document).unwrap()).unwrap();
        let agent = AgentWorkbook::new_at(model, legacy, directory()).unwrap();
        assert_eq!(call(&agent, "describe", json!({}))["revision"], 0);
    }
}
