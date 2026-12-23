mod query;

use std::env;
use std::fs::File;
use std::io::{self, BufRead, BufReader, Write};
use std::process::ExitCode;

const USAGE: &str = "usage: logq [--level VALUE] [--count] [FILE|-]\n";
type Failure = (u8, String);

fn output_error(_: io::Error) -> Failure {
    (1, "stdout: cannot write output\n".into())
}

fn run() -> Result<(), Failure> {
    let usage = || (2, USAGE.into());
    let mut level = None;
    let mut count = false;
    let mut path = None;
    let mut args = env::args().skip(1);
    let mut out = io::stdout().lock();
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--help" => {
                out.write_all(USAGE.as_bytes()).map_err(output_error)?;
                return out.flush().map_err(output_error);
            }
            "--count" => count = true,
            "--level" => {
                level = Some(
                    args.next()
                        .filter(|s| !s.starts_with("--"))
                        .ok_or_else(usage)?,
                );
            }
            _ if path.is_some() || (arg != "-" && arg.starts_with('-')) => return Err(usage()),
            _ => path = Some(arg),
        }
    }

    let (mut input, name, err): (Box<dyn BufRead>, _, _) = match path.as_deref() {
        None | Some("-") => (Box::new(io::stdin().lock()), "stdin", "cannot read input"),
        Some(p) => {
            let file = File::open(p).map_err(|_| (1, format!("{p}: cannot read file\n")))?;
            (
                Box::new(BufReader::with_capacity(65536, file)),
                p,
                "cannot read file",
            )
        }
    };
    let mut matches = 0_u64;
    let mut number = 0;
    let mut line = Vec::new();
    loop {
        line.clear();
        if input
            .read_until(b'\n', &mut line)
            .map_err(|_| (1, format!("{name}: {err}\n")))?
            == 0
        {
            break;
        }
        number += 1;
        if line.last() == Some(&b'\n') {
            line.pop();
            if line.last() == Some(&b'\r') {
                line.pop();
            }
        }
        let weight = query::query_line(&line, level.as_deref())
            .map_err(|reason| (1, format!("{name}:{number}: {reason}\n")))?;
        matches += weight;
        if !count && weight > 0 {
            out.write_all(&line).map_err(output_error)?;
            out.write_all(b"\n").map_err(output_error)?;
        }
    }
    if count {
        writeln!(out, "{matches}").map_err(output_error)?;
    }
    out.flush().map_err(output_error)
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err((status, message)) => {
            let _ = io::stderr().write_all(message.as_bytes());
            ExitCode::from(status)
        }
    }
}
