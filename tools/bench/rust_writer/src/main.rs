//! Optional rust_xlsxwriter writer for tools.bench comparisons.
//! Usage: rust_writer CELLS OUT.xlsx
use rust_xlsxwriter::Workbook;
use serde_json::json;
use std::env;
use std::time::Instant;

fn main() {
    let mut args = env::args().skip(1);
    let cells = args
        .next()
        .and_then(|text| text.parse::<usize>().ok())
        .unwrap_or_else(|| {
            eprintln!("{}", json!({"error":"usage: rust_writer CELLS OUT"}));
            std::process::exit(2);
        });
    let out = args.next().unwrap_or_else(|| {
        eprintln!("{}", json!({"error":"usage: rust_writer CELLS OUT"}));
        std::process::exit(2);
    });

    let start = Instant::now();
    let mut workbook = Workbook::new();
    let sheet = workbook.add_worksheet();
    let _ = sheet.set_name("Data");
    let columns = 10usize;
    let rows = cells.div_ceil(columns);
    let mut written = 0usize;
    for row in 0..rows {
        for column in 0..columns {
            if written >= cells {
                break;
            }
            sheet
                .write_number(row as u32, column as u16, (written + 1) as f64)
                .unwrap_or_else(|error| {
                    eprintln!("{}", json!({"error":error.to_string()}));
                    std::process::exit(1);
                });
            written += 1;
        }
    }
    workbook.save(&out).unwrap_or_else(|error| {
        eprintln!("{}", json!({"error":error.to_string()}));
        std::process::exit(1);
    });
    let elapsed_ms = start.elapsed().as_secs_f64() * 1000.0;
    println!(
        "{}",
        json!({"ok":true,"cells":cells,"elapsed_ms":elapsed_ms,"path":out})
    );
}
