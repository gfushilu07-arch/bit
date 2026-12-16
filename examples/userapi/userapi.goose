// Bounded values shared by the HTTP adapter, workers and SQLite adapter.
// No view into a receive buffer or SQLite statement crosses their boundary.
namespace userapi;
import json;
import std;

const max_number = 2147483647;
const max_name = 128;
const max_body = 4096;

struct Profile {
    id:      i64            = 0,
    name:    u8[..max_name] = [],
    version: i64            = 0,
}
enum Action { Health, Create, Read, Update, Delete }
struct Command { action: Action, profile: Profile = Profile {} }

enum Result {
    Ok, Created, Deleted, Healthy, Invalid, BadId, BadName, BadVersion, NotFound, Method,
    Duplicate, Conflict, TooLarge, MediaType, Busy, Unknown, Failure,
}
struct Reply { result: Result, profile: Profile = Profile {} }

fn number(n: i64) -> bool { return n > 0 && n <= max_number; }
fn valid_name(name: const u8[:]) -> bool {
    if name.len == 0 || name.len > max_name || !utf8::valid(name) { return false; }
    for b in name { if b < 32 || b == 127 { return false; } }
    return true;
}

fn status(r: Result) -> i64 {
    return match r {
        Ok => 200, Healthy => 200, Created => 201, Deleted => 204,
        NotFound => 404, Method => 405, Duplicate => 409, Conflict => 409,
        TooLarge => 413, MediaType => 415, Busy => 503, Unknown => 504, Failure => 500,
        _ => 400,
    };
}

fn error_name(r: Result) -> const u8[:] {
    return match r {
        Invalid => "invalid_request", BadId => "invalid_id", BadName => "invalid_name",
        BadVersion => "invalid_version", NotFound => "not_found", Method => "method_not_allowed",
        Duplicate => "duplicate_id", Conflict => "version_conflict", TooLarge => "too_large",
        MediaType => "media_type", Busy => "busy", Unknown => "outcome_unknown",
        Failure => "internal", _ => "",
    };
}

fn body(reply: Reply) -> u8[>..] {
    var out: u8[>..] = [];
    if reply.result == Result.Deleted { return out; }
    if reply.result == Result.Healthy { out.append("{\"ok\":true}"); return out; }
    let err = error_name(reply.result);
    if err.len > 0 { out.append(str("{\"error\":\"", err, "\"}")); return out; }
    out.append(str("{\"id\":", reply.profile.id, ",\"name\":"));
    json::format_string(out, reply.profile.name);
    out.append(str(",\"version\":", reply.profile.version, "}"));
    return out;
}
