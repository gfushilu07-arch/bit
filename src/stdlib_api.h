// The standard library has no private declarations. Document only reviewed
// qualified names (including individual fields). All overloads of a function
// share a name. Keep this separate from the compiler's access checks.
#pragma once

namespace goose {

inline const set<string_view> &StandardDocNames(string_view module) {
    static const map<string_view, set<string_view>> api = {
        { "base64", {
            "base64::encode", "base64::decode"
        } },
        { "binary", {
            "binary::range_ok", "binary::read_bytes", "binary::read_u8", "binary::read_i8",
            "binary::read_u16le", "binary::read_i16le", "binary::read_u32le", "binary::read_i32le",
            "binary::read_u64le", "binary::read_i64le", "binary::read_f32le", "binary::read_f64le",
            "binary::read_u16be", "binary::read_i16be", "binary::read_u32be", "binary::read_i32be",
            "binary::read_u64be", "binary::read_i64be", "binary::read_f32be", "binary::read_f64be",
            "binary::read_name", "binary::Reader", "binary::Reader.data", "binary::Reader.pos",
            "binary::reader", "binary::skip", "binary::subreader", "binary::write_u8", "binary::write_i8",
            "binary::write_u16le", "binary::write_i16le", "binary::write_u32le", "binary::write_i32le",
            "binary::write_u64le", "binary::write_i64le", "binary::write_f32le", "binary::write_f64le",
            "binary::write_u16be", "binary::write_i16be", "binary::write_u32be", "binary::write_i32be",
            "binary::write_u64be", "binary::write_i64be", "binary::write_f32be", "binary::write_f64be"
        } },
        { "channel", {
            "channel::Sender", "channel::Receiver", "channel::bounded", "channel::clone", "channel::close",
            "channel::SendResult", "channel::SendResult.Sent", "channel::SendResult.Closed",
            "channel::SendResult.Closed.value", "channel::ReceiveResult", "channel::ReceiveResult.Item",
            "channel::ReceiveResult.Item.value", "channel::ReceiveResult.Closed", "channel::send",
            "channel::recv", "channel::readable"
        } },
        { "csv", {
            "csv::each_record", "csv::format_field"
        } },
        { "datetime", {
            "datetime::Timestamp", "datetime::Timestamp.seconds", "datetime::Timestamp.nanosecond",
            "datetime::Calendar", "datetime::Calendar.year", "datetime::Calendar.month",
            "datetime::Calendar.day", "datetime::Calendar.hour", "datetime::Calendar.minute",
            "datetime::Calendar.second", "datetime::Calendar.nanosecond", "datetime::Calendar.offset_minutes",
            "datetime::now", "datetime::from_unix_ns", "datetime::to_unix_ns",
            "datetime::from_calendar", "datetime::to_calendar", "datetime::parse_rfc3339",
            "datetime::format_rfc3339"
        } },
        { "dictionary", {
            "dictionary", "dictionary.count", "get", "contains", "insert", "get_or_insert", "update",
            "remove", "clear", "reserve", "each"
        } },
        { "exception", {
            "exception::try", "exception::throw"
        } },
        { "ffi", {
            "ffi::cstr", "ffi::bytes"
        } },
        { "file", {
            "file::Reader", "file::Writer", "file::CreateResult", "file::CreateResult.Created",
            "file::CreateResult.Created.value", "file::CreateResult.CreateError",
            "file::CreateResult.CreateError.code", "file::OpenResult", "file::OpenResult.Opened",
            "file::OpenResult.Opened.value", "file::OpenResult.OpenError", "file::OpenResult.OpenError.code",
            "file::ReadResult", "file::ReadResult.Data", "file::ReadResult.Data.len", "file::ReadResult.Eof",
            "file::ReadResult.ZeroLimit", "file::ReadResult.InvalidLimit", "file::ReadResult.ReadError",
            "file::ReadResult.ReadError.code", "file::ErrorKind", "file::ErrorKind.Other",
            "file::ErrorKind.NotFound", "file::ErrorKind.AlreadyExists", "file::ErrorKind.PermissionDenied",
            "file::Identity", "file::Identity.Missing", "file::Identity.Regular",
            "file::Identity.Regular.volume", "file::Identity.Regular.index", "file::Identity.Other",
            "file::Identity.Error", "file::identity",
            "file::error_kind", "file::open_reader", "file::read_into", "file::read_into_checked",
            "file::close"
        } },
        { "io", {
            "io::ReadResult", "io::ReadResult.Data", "io::ReadResult.Data.len", "io::ReadResult.Data.bytes",
            "io::ReadResult.Eof", "io::ReadResult.ReadError", "io::ReadResult.ReadError.code",
            "io::error_kind", "io::STOP_INTERRUPT", "io::STOP_TERMINATE", "io::enable_stop", "io::wait_stop", "io::wait_thread",
            "io::notify_progress", "io::wait_progress",
            "io::read_at", "io::open_reader", "io::create_new", "io::Progress", "io::Progress.Known",
            "io::Progress.Known.count", "io::Progress.Unknown", "io::WriteResult", "io::WriteResult.Written",
            "io::WriteResult.Written.count", "io::WriteResult.WriteError", "io::WriteResult.WriteError.code",
            "io::WriteResult.WriteError.progress", "io::write_at"
        } },
        { "json", {
            "json::format_string", "json::format_key", "json::format_bool", "json::format_int",
            "json::format_number", "json::Node", "json::Node.next", "json::Node.first", "json::Node.key",
            "json::Node.val", "json::Value", "json::Value.Null", "json::Value.Bool", "json::Value.Bool.v",
            "json::Value.Int", "json::Value.Int.v", "json::Value.Num", "json::Value.Num.v",
            "json::Value.Str", "json::Value.Str.s", "json::Value.Arr", "json::Value.Arr.count",
            "json::Value.Obj", "json::Value.Obj.count", "json::parse", "json::member", "json::each",
            "json::as_f64", "json::as_i64", "json::as_bool", "json::as_string", "json::Reader",
            "json::Reader.text", "json::Reader.pos", "json::Reader.error", "json::Reader.error_at",
            "json::reader", "json::finish", "json::message", "json::peek", "json::read_number",
            "json::read_int", "json::read_bool", "json::read_string", "json::each_member",
            "json::each_element", "json::skip"
        } },
        { "mat", {
            "float2x2", "float3x3", "float4x4", "double2x2", "double3x3", "double4x4", "float2x2_identity",
            "float3x3_identity", "float4x4_identity", "double2x2_identity", "double3x3_identity",
            "double4x4_identity", "mul", "outer_product", "transpose", "row", "determinant", "inverse",
            "to3x3", "to2x2", "to4x4", "translate", "scale", "rotate", "rotate_x", "rotate_y", "rotate_z",
            "transform_point", "transform_vector", "perspective", "ortho", "look_at"
        } },
        { "math", {
            "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "exp", "log", "log2", "log10",
            "pow", "hypot", "cbrt", "exp2", "expm1", "log1p", "sinh", "cosh", "tanh", "mul_add", "floor",
            "ceil", "round", "trunc", "copysign", "PI", "TAU", "E", "INF", "NAN", "radians", "degrees",
            "is_nan", "is_inf", "is_finite", "fract", "inverse_lerp", "smoothstep", "wrap_angle"
        } },
        { "net", {
            "net::Address", "net::Address.family", "net::Address.bytes", "net::Address.port",
            "net::Address.scope", "net::Listener", "net::Socket", "net::OpenResult",
            "net::OpenResult.Opened", "net::OpenResult.Opened.value", "net::OpenResult.OpenError",
            "net::OpenResult.OpenError.code", "net::Progress", "net::Progress.Known",
            "net::Progress.Known.count", "net::Progress.Unknown", "net::WriteResult",
            "net::WriteResult.Written", "net::WriteResult.Written.count", "net::WriteResult.WriteError",
            "net::WriteResult.WriteError.code", "net::WriteResult.WriteError.progress", "net::ipv4",
            "net::loopback", "net::ipv6", "net::parse_ip", "net::listen", "net::connect", "net::accept",
            "net::close", "net::local_addr", "net::read_some", "net::write_some", "net::shutdown_write",
            "net::ExactStatus", "net::ExactStatus.Complete", "net::ExactStatus.Eof",
            "net::ExactStatus.Truncated", "net::ExactStatus.ReadError", "net::ExactStatus.ReadError.code",
            "net::ExactStatus.InvalidSize", "net::ExactRead", "net::ExactRead.bytes", "net::ExactRead.count",
            "net::ExactRead.status", "net::read_exact", "net::WriteAllResult", "net::WriteAllResult.Written",
            "net::WriteAllResult.Written.count", "net::WriteAllResult.WriteError",
            "net::WriteAllResult.WriteError.code", "net::WriteAllResult.WriteError.confirmed",
            "net::WriteAllResult.WriteError.progress", "net::WriteAllResult.NoProgress",
            "net::WriteAllResult.NoProgress.count", "net::WriteAllResult.Interrupted",
            "net::WriteAllResult.Interrupted.count", "net::WriteAllResult.Interrupted.reason",
            "net::WriteAllResult.InvalidSize", "net::write_all"
        } },
        { "os", {
            "trim_memory", "read_file", "write_file", "write_file_atomic", "append_file", "file_exists",
            "delete_file", "rename_file", "make_dir", "is_dir", "delete_dir", "list_dir", "DirEntryKind",
            "DirEntryKind.File", "DirEntryKind.Directory", "DirEntryKind.Link", "DirEntryKind.Other",
            "DirEntry", "DirEntry.name", "DirEntry.kind", "each_dir_entry", "read_line", "read_line_status",
            "read_stdin", "write_stdout", "write_stderr", "flush_stdout", "flush_stdout_checked",
            "arg_count", "arg", "env", "resource_dir", "args", "time_ns", "clock_ns", "sleep_ms", "time",
            "clock", "sleep", "random_seed", "random_bytes"
        } },
        { "path", {
            "path::Style", "path::Style.Posix", "path::Style.Windows", "path::native", "path::join",
            "path::split", "path::file_name", "path::parent"
        } },
        { "process", {
            "process::Status", "process::Status.Exited", "process::Status.Signaled",
            "process::Status.StartError", "process::Status.TimedOut", "process::Status.OutputLimit",
            "process::Status.IoError", "process::Status.Invalid", "process::Result",
            "process::Result.status", "process::Result.code", "process::Result.stdout_len",
            "process::Result.stderr_len", "process::run", "process::run_managed"
        } },
        { "quat", {
            "quat", "quat.x", "quat.y", "quat.z", "quat.w", "floatq", "doubleq", "floatq_identity",
            "doubleq_identity", "dot", "length_sq", "length", "normalize", "conjugate", "inverse", "mul",
            "rotate", "angle_axis", "to_angle_axis", "rotation", "quat_look_at", "nlerp", "slerp",
            "from_euler", "euler_angles", "mat3_cast", "mat4_cast", "compose", "quat_cast"
        } },
        { "records", {
            "records::Scanner", "records::lines", "records::split", "records::Event",
            "records::Event.NeedMore", "records::Event.Record", "records::Event.Record.len",
            "records::Event.TooLong", "records::Event.End", "records::next"
        } },
        { "regex", {
            "regex::Regex", "regex::compile", "regex::find", "regex::matches", "regex::each_match",
            "regex::count", "regex::Captures", "regex::Captures.text", "regex::Captures.slots",
            "regex::group", "regex::each_captures", "regex::format_replaced"
        } },
        { "sha256", {
            "sha256::State", "sha256::init", "sha256::update", "sha256::digest"
        } },
        { "slice_pool", {
            "slice_pool", "slice_pool.items", "alloc_slice", "free_slice", "alloc_copy", "realloc_slice",
            "take_slice", "take_copy", "release", "resize", "recycle_all", "trim"
        } },
        { "slot_pool", {
            "slot_pool", "slot_pool.items", "alloc_index", "alloc_ref", "alloc_with", "alloc_index_with",
            "free", "free_ref", "recycle_all", "take", "take_with", "release", "release_all"
        } },
        { "std", {
            "min", "max", "clamp", "abs", "rem", "div_euclid", "sign", "lerp", "next_pow2", "popcount",
            "clz", "ctz", "mul_hi", "mul_wide", "add_carry", "sub_borrow", "rotl", "rotr", "byte_swap",
            "is_pow2", "ilog2", "isqrt", "gcd", "lcm", "swap", "hash", "hash_combine", "rng", "rng.s",
            "rand_u64", "rand_int", "rand_range", "rand_flt", "rand_f32", "rand_gaussian", "shuffle",
            "swap_at", "each_rev", "each_chunk", "find", "find_index", "position", "contains", "any", "all",
            "count", "min_by", "max_by", "last", "lower_bound", "binary_search", "rfind", "starts_with",
            "ends_with", "ByteSet", "ByteSet.members", "byte_set", "find_any", "find_pair", "map", "filter",
            "fold", "sum", "concat", "fill", "copy_from", "copy_into", "reverse", "to_lower", "to_upper",
            "sort", "stable_sort", "push_n", "insert_at", "remove_at", "swap_remove", "retain", "dedup",
            "heap_push", "heap_pop", "make_heap", "format_uint", "format_int", "format_uleb", "parse_uleb",
            "format_flt", "parse_int", "parse_uint", "parse_flt", "compare", "is_space", "ascii::is_digit",
            "ascii::is_alpha", "ascii::is_alnum", "ascii::hex_value", "trim_start", "trim_end", "trim",
            "split", "each_split", "split_once", "words", "each_word", "join", "format_replaced",
            "each_utf8", "utf8::valid", "push_utf8"
        } },
        { "stream", {
            "stream::next", "stream::close"
        } },
        { "task", {
            "task::Wait", "task::Unit", "task::Unit.Value", "task::Ready", "task::Instant",
            "task::Instant.ns", "task::Group", "task::Stream", "task::Join", "task::Outcome",
            "task::Outcome.Completed", "task::Outcome.Completed.value", "task::Outcome.Failed",
            "task::Outcome.Failed.code", "task::Outcome.Cancelled", "task::Outcome.Cancelled.reason",
            "task::SourceSite", "task::SourceSite.file", "task::SourceSite.line", "task::Failure",
            "task::Failure.sequence", "task::Failure.code", "task::Failure.created",
            "task::Failure.suspended", "task::Failure.failed", "task::REQUESTED", "task::DEADLINE",
            "task::CLOSED", "task::CAPACITY", "task::STALLED", "task::finished", "task::below",
            "task::select", "task::checkpoint", "task::cancel", "task::request_cancel", "task::fail",
            "task::spawn", "task::launch", "task::stream", "task::join", "task::run", "task::run_virtual",
            "task::run_report", "task::discard"
        } },
        { "time", {
            "time::now_ns", "time::after_ms", "time::sleep_ms", "time::ready_at"
        } },
        { "vec", {
            "vec2", "vec2.x", "vec2.y", "vec3", "vec3.x", "vec3.y", "vec3.z", "vec4", "vec4.x", "vec4.y",
            "vec4.z", "vec4.w", "float2", "float3", "float4", "double2", "double3", "double4", "int2",
            "int3", "int4", "float2_0", "float2_1", "float3_0", "float3_1", "float4_0", "float4_1",
            "double2_0", "double2_1", "double3_0", "double3_1", "double4_0", "double4_1", "int2_0", "int2_1",
            "int3_0", "int3_1", "int4_0", "int4_1", "dot", "cross", "length_sq", "length", "normalize",
            "distance", "lerp", "xy", "xyz"
        } },
    };
    auto it = api.find(module);
    if (it == api.end()) throw CompileError { cat("no public standard module ", module) };
    return it->second;
}

} // namespace goose
