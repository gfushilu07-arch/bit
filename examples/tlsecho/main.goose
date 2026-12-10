import tls_client;

fn main() { let code = tls_client::command(); if code != 0 { exit(code); } }
