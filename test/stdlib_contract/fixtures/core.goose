// Also run this unchanged on the previous candidate with the original lock.
import std;
import dictionary;
import slot_pool;
import slice_pool;
import regex;
import math;
import vec;
import mat;
import quat;
import binary;
import base64;
import csv;
import json;
import sha256;
import os;
import file;
import process;
import task;
import time;
import channel;
import stream;
import io;
import net;
import exception;
import ffi;

async coro fn one() yields i64 -> i64 { yield 42; return 0; }

async fn consume() -> i64 {
    async scope g {
        let tx, rx = channel::bounded<i64>(1);
        defer channel::close(take tx);
        defer channel::close(take rx);
        let s = g.stream(one());
        await time::sleep_ms(1);
        match await stream::next(s) {
            Yield item => { await stream::close(take s); return item.value; },
            Done => { return -1; },
        }
    }
}

fn main() {
    var d = dictionary<i64, i64> {};
    assert(d.insert(7, 42));
    var slots = slot_pool<i64> {};
    let i = slots.alloc_index(d.count);
    var pool = slice_pool<u8> {};
    let data = pool.alloc_slice(slots.items[i]);
    assert(data.len == 1);
    pool.free_slice(data);
    slots.free(i);
    let re = regex::compile("a+");
    assert(regex::matches(re, "aa"));
    let point = float2 { 1.0, 2.0 };
    assert(point.x == 1.0 && point.y == 2.0);
    assert(sqrt(4.0) == 2.0 && mul(float2x2_identity, float2_1).x == 1.0 && length(floatq_identity) == 1.0);
    var buf: u8[>..] = [];
    csv::format_field(buf, "42");
    var r = json::reader(buf);
    assert(json::read_int(r) == 42 && json::finish(r));
    let n, ok = binary::read_u8(buf, 0);
    assert(ok && n == '4');
    var encoded: u8[>..] = [];
    base64::encode(encoded, buf);
    assert(encoded == "NDI=" && sha256::digest(sha256::init())[0] == 0xe3);
    assert(file_exists("bit.lock") && ffi::cstr(0).len == 0);
    assert(io::error_kind(0) == file::ErrorKind.Other && net::loopback(7).port == 7);
    var stdout: u8[8] = [0; 8];
    var stderr: u8[8] = [0; 8];
    let result = process::run("bad\0name", ["arg"], "", 1000, stdout, stderr);
    assert(result.status == process::Status.Invalid);
    fn signal() { exception::throw(42); }
    exception::try<i64>(signal) { e => assert(e == 42); };
    match task::run(consume()) {
        Completed r => { assert(r.value == 42); },
        _ => { abort("stream failed"); },
    }
    print("core ok");
}
