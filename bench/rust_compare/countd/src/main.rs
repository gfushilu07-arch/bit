//! The finite-request variant of countd. No signal ownership or daemon mode.
use std::env;
use std::io::{self, Read, Write};
use std::net::{Shutdown, TcpListener, TcpStream};
use std::process::ExitCode;
use std::sync::{
    atomic::{AtomicU32, Ordering},
    Mutex,
};
use std::thread;
use std::time::{Duration, Instant};

const LIMIT: u32 = 65_536;
const CLIENTS: u32 = 4;

fn remaining(deadline: Instant) -> io::Result<Duration> {
    deadline
        .checked_duration_since(Instant::now())
        .ok_or(io::ErrorKind::TimedOut.into())
}

fn count(mut peer: TcpStream, deadline: Instant) -> io::Result<bool> {
    let mut data = [0; 16_384];
    let mut total = 0;
    loop {
        peer.set_read_timeout(Some(remaining(deadline)?))?;
        let n = peer.read(&mut data)?;
        if n == 0 {
            break;
        }
        // Read through EOF even on overflow, so the peer gets the rejection.
        if total <= LIMIT {
            total += n as u32;
        }
    }
    let reply = if total > LIMIT { u32::MAX } else { total }.to_be_bytes();
    let mut pending = &reply[..];
    while !pending.is_empty() {
        peer.set_write_timeout(Some(remaining(deadline)?))?;
        let n = peer.write(pending)?;
        if n == 0 {
            return Err(io::ErrorKind::WriteZero.into());
        }
        pending = &pending[n..];
    }
    peer.shutdown(Shutdown::Write)?;
    Ok(total <= LIMIT)
}

fn serve(requests: u32, log: bool) -> io::Result<()> {
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    writeln!(io::stdout(), "READY {}", listener.local_addr()?.port())?;
    io::stdout().flush()?;
    let accepted = Mutex::new(0);
    let failed = AtomicU32::new(0);
    // Acquire a slot before accept. Serialize the admission count and log only.
    let worker = || -> io::Result<()> {
        loop {
            let (peer, deadline) = {
                let mut n = accepted.lock().map_err(|_| io::ErrorKind::Other)?;
                if *n == requests {
                    return Ok(());
                }
                let (peer, _) = listener.accept()?;
                let deadline = Instant::now() + Duration::from_secs(3);
                *n += 1;
                if log {
                    writeln!(io::stderr(), "ACCEPT {n}")?;
                }
                (peer, deadline)
            };
            if !matches!(count(peer, deadline), Ok(true)) {
                failed.fetch_add(1, Ordering::Relaxed);
            }
        }
    };
    thread::scope(|scope| -> io::Result<()> {
        let jobs: Vec<_> = (0..requests.min(CLIENTS))
            .map(|_| scope.spawn(worker))
            .collect();
        for job in jobs {
            job.join().map_err(|_| io::ErrorKind::Other)??;
        }
        Ok(())
    })?;
    writeln!(io::stdout(), "STOP {requests} {}", failed.into_inner())?;
    io::stdout().flush()
}

fn main() -> ExitCode {
    let mut log = false;
    let mut limit = None;
    for arg in env::args().skip(1) {
        if arg == "--log-accept" && !log {
            log = true;
            continue;
        }
        if limit.is_some() || !arg.bytes().all(|b| b.is_ascii_digit()) {
            limit = None;
            break;
        }
        let Ok(value) = arg.parse::<u32>() else { break };
        limit = Some(value);
    }
    let Some(requests @ 1..=2_147_483_647) = limit else {
        eprintln!("usage: countd [--log-accept] [positive-request-count]");
        return ExitCode::from(2);
    };
    if let Err(error) = serve(requests, log) {
        eprintln!("countd: service error {error}");
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}
