//! Timed XLSX import/export/calc/journey helpers for tools.bench.
//! Commands:
//!   import PATH
//!   export-grid CELLS OUT
//!   calc PATH
//!   journey PATH OUT
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::env;
use std::time::Instant;
use workbook_forge::toolkit::{Cell, CellValue, Edit, Sheet, WorkbookModel};
use workbook_forge::xlsx::{self, export_xlsx};

fn column_name(mut column: usize) -> String {
    let mut out = Vec::new();
    while column > 0 {
        column -= 1;
        out.push(b'A' + (column % 26) as u8);
        column /= 26;
    }
    out.reverse();
    String::from_utf8(out).unwrap()
}

fn grid_model(cells: usize) -> WorkbookModel {
    let columns = 10usize;
    let rows = cells.div_ceil(columns);
    let mut sheet = Sheet::new("Data");
    let mut written = 0usize;
    for row in 1..=rows {
        for column in 1..=columns {
            if written >= cells {
                break;
            }
            let address = format!("{}{}", column_name(column), row);
            sheet.cells.insert(
                address,
                Cell::value(CellValue::Number((written + 1) as f64)),
            );
            written += 1;
        }
    }
    WorkbookModel {
        sheets: vec![sheet],
        ..WorkbookModel::default()
    }
}

fn fail(message: impl Into<String>) -> ! {
    eprintln!("{}", json!({"error": message.into()}));
    std::process::exit(1);
}

/// Peak resident set for this process (MiB). Linux: `/proc/self/status` VmHWM.
/// Other hosts return null; the Python scale suite then isolates measurement.
fn peak_rss_mib() -> Option<f64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        let Some(rest) = line.strip_prefix("VmHWM:") else {
            continue;
        };
        let kib: f64 = rest.split_whitespace().next()?.parse().ok()?;
        return Some((kib / 1024.0 * 10.0).round() / 10.0);
    }
    None
}

fn main() {
    let mut args = env::args().skip(1);
    let command = match args.next() {
        Some(command) => command,
        None => fail("usage: bench_xlsx import|export-grid|calc|journey ..."),
    };
    match command.as_str() {
        "import" => {
            let path = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx import PATH"));
            let start = Instant::now();
            let imported = xlsx::import_xlsx(&path, BTreeMap::new(), BTreeMap::new())
                .unwrap_or_else(|error| fail(error.to_string()));
            let elapsed_ms = start.elapsed().as_secs_f64() * 1000.0;
            let cells = imported
                .snapshot()
                .sheets
                .iter()
                .map(|sheet| sheet.cells.len())
                .sum::<usize>();
            println!(
                "{}",
                json!({"ok":true,"cells":cells,"elapsed_ms":elapsed_ms})
            );
        }
        "export-grid" => {
            let cells = args
                .next()
                .and_then(|text| text.parse::<usize>().ok())
                .unwrap_or_else(|| fail("usage: bench_xlsx export-grid CELLS OUT"));
            let out = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx export-grid CELLS OUT"));
            let model = grid_model(cells);
            let start = Instant::now();
            export_xlsx(&model, &out).unwrap_or_else(|error| fail(error.to_string()));
            let elapsed_ms = start.elapsed().as_secs_f64() * 1000.0;
            println!(
                "{}",
                json!({"ok":true,"cells":cells,"elapsed_ms":elapsed_ms,"path":out})
            );
        }
        "calc" => {
            let path = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx calc PATH"));
            let imported = xlsx::import_xlsx(&path, BTreeMap::new(), BTreeMap::new())
                .unwrap_or_else(|error| fail(error.to_string()));
            let start = Instant::now();
            let first = imported.calculate(1);
            let initial_calc_ms = start.elapsed().as_secs_f64() * 1000.0;
            imported
                .apply(
                    vec![Edit::value("Inputs", "A1", CellValue::Number(7.0))],
                    None,
                )
                .unwrap_or_else(|error| fail(error.to_string()));
            let start = Instant::now();
            let second = imported.calculate(1);
            let edit_recalc_ms = start.elapsed().as_secs_f64() * 1000.0;
            println!(
                "{}",
                json!({
                    "ok": first.diagnostics.is_empty() && second.diagnostics.is_empty(),
                    "timings": {
                        "initial_calc_ms": initial_calc_ms,
                        "edit_recalc_ms": edit_recalc_ms
                    }
                })
            );
        }
        // Import → calculate → export without the journey Inputs!A1 edit (accounting corpus).
        // Returns calculated values so the Python scale suite can check the
        // accounting-corpus sidecar (independent arithmetic), never this engine.
        // Peak RSS is this process's own high-water (not the parent's children).
        "scale" => {
            let path = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx scale PATH OUT"));
            let out = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx scale PATH OUT"));
            let mut timings = serde_json::Map::new();

            let start = Instant::now();
            let imported = xlsx::import_xlsx(&path, BTreeMap::new(), BTreeMap::new())
                .unwrap_or_else(|error| fail(error.to_string()));
            timings.insert(
                "import_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );

            let start = Instant::now();
            let report = imported.calculate(1);
            timings.insert(
                "calc_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );

            let start = Instant::now();
            imported
                .export(&out)
                .unwrap_or_else(|error| fail(error.to_string()));
            timings.insert(
                "export_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );
            let total: f64 = timings.values().filter_map(Value::as_f64).sum();
            timings.insert("total_ms".into(), json!(total));
            let values = report.values.len();
            println!(
                "{}",
                json!({
                    "ok": report.diagnostics.is_empty(),
                    "timings": timings,
                    "calc_values": values,
                    "values": report.values,
                    "peak_rss_mib": peak_rss_mib(),
                })
            );
        }
        "journey" => {
            let path = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx journey PATH OUT"));
            let out = args
                .next()
                .unwrap_or_else(|| fail("usage: bench_xlsx journey PATH OUT"));
            let mut timings = serde_json::Map::new();

            let start = Instant::now();
            let imported = xlsx::import_xlsx(&path, BTreeMap::new(), BTreeMap::new())
                .unwrap_or_else(|error| fail(error.to_string()));
            timings.insert(
                "import_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );

            let start = Instant::now();
            let _first = imported.calculate(1);
            timings.insert(
                "initial_calc_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );

            let start = Instant::now();
            imported
                .apply(
                    vec![Edit::value("Inputs", "A1", CellValue::Number(7.0))],
                    None,
                )
                .unwrap_or_else(|error| fail(error.to_string()));
            let report = imported.calculate(1);
            timings.insert(
                "edit_recalc_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );

            let start = Instant::now();
            imported
                .export(&out)
                .unwrap_or_else(|error| fail(error.to_string()));
            timings.insert(
                "export_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );

            let start = Instant::now();
            let again = xlsx::import_xlsx(&out, BTreeMap::new(), BTreeMap::new())
                .unwrap_or_else(|error| fail(error.to_string()));
            let _ = again.calculate(1);
            timings.insert(
                "reimport_ms".into(),
                json!(start.elapsed().as_secs_f64() * 1000.0),
            );
            let total: f64 = timings.values().filter_map(Value::as_f64).sum();
            timings.insert("total_ms".into(), json!(total));

            // Authored formula text from the imported model only. Cached-value
            // expectations are computed in Python from fixture arithmetic
            // (tools.bench.fixtures.journey_expected_caches), never from this
            // engine report.
            let snapshot = imported.snapshot();
            let mut formulas = serde_json::Map::new();
            if let Some(calc) = snapshot.sheets.iter().find(|sheet| sheet.name == "Calc") {
                for (address, cell) in &calc.cells {
                    if let Some(formula) = &cell.formula {
                        let text = if formula.starts_with('=') {
                            formula.clone()
                        } else {
                            format!("={formula}")
                        };
                        formulas.insert(address.clone(), json!(text));
                    }
                }
            }
            println!(
                "{}",
                json!({
                    "ok": report.diagnostics.is_empty(),
                    "timings": timings,
                    "formulas": formulas
                })
            );
        }
        _ => fail(format!("unknown command: {command}")),
    }
}
