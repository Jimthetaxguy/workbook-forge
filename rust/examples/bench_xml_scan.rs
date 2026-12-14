//! Stream-count worksheet `<c>` cells with quick-xml (benchmark helper).
//! Usage: bench_xml_scan PATH_TO_SHEET_XML
use quick_xml::Reader;
use quick_xml::events::Event;
use serde_json::json;
use std::env;
use std::fs;
use std::time::Instant;

fn main() {
    let path = match env::args().nth(1) {
        Some(path) => path,
        None => {
            eprintln!("{}", json!({"error":"usage: bench_xml_scan PATH"}));
            std::process::exit(2);
        }
    };
    let data = match fs::read(&path) {
        Ok(data) => data,
        Err(error) => {
            eprintln!("{}", json!({"error":error.to_string()}));
            std::process::exit(1);
        }
    };
    let start = Instant::now();
    let mut reader = Reader::from_reader(data.as_slice());
    reader.config_mut().trim_text(true);
    let mut cells = 0usize;
    let mut buf = Vec::new();
    loop {
        match reader.read_event_into(&mut buf) {
            Ok(Event::Start(e)) | Ok(Event::Empty(e)) => {
                if e.local_name().as_ref() == "c" {
                    cells += 1;
                }
            }
            Ok(Event::Eof) => break,
            Err(error) => {
                eprintln!("{}", json!({"error":error.to_string()}));
                std::process::exit(1);
            }
            _ => {}
        }
        buf.clear();
    }
    let elapsed_ms = start.elapsed().as_secs_f64() * 1000.0;
    println!(
        "{}",
        json!({"ok":true,"cells":cells,"elapsed_ms":elapsed_ms,"path":path})
    );
}
