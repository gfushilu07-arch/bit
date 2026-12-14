// Lexical paths only. No lookup, symlink expansion or reduction of dot segments.
namespace path;
import std;

enum Style { Posix, Windows }

extern fn windows_paths() -> bool = "gs_os_windows_paths";

// Use the running program's path syntax. Select Posix explicitly for slash
// separated byte paths carried in reports on every host.
fn native() -> Style {
    if windows_paths() { return Style.Windows; }
    return Style.Posix;
}

fn separator(style: Style, c: u8) -> bool {
    return c == '/' || (style == Style.Windows && c == '\\');
}

// End of the root or volume, zero for a relative path, -1 for invalid
// input. Keep the prefix of C:name distinct from that of C:\name.
fn root_end(style: Style, s: const u8[:]) -> i64 {
    if s.len == 0 { return 0; }
    if position(s, 0) >= 0 { return -1; }
    if style == Style.Posix {
        var n = 0;
        while n < s.len && s[n] == '/' { n += 1; }
        return n;
    }
    if !utf8::valid(s) { return -1; }
    let drive = s.len >= 2 && s[1] == ':' && ascii::is_alpha(s[0]);
    let start = if drive { 2 } else { 0 };
    if position(s[start..], ':') >= 0 { return -1; }
    if drive {
        if s.len > 2 && separator(style, s[2]) { return 3; }
        return 2;
    }
    if !separator(style, s[0]) { return 0; }
    if s.len == 1 || !separator(style, s[1]) { return 1; }
    // A UNC root must include both the server and the share. The device
    // namespaces \\?\ and \\.\ have different rules and are not supported.
    var at = 2;
    for part in 2 {
        let begin = at;
        while at < s.len && !separator(style, s[at]) { at += 1; }
        let name = s[begin..at];
        if name.len == 0 || name == "." || name == ".." || name == "?" { return -1; }
        if at == s.len && part == 0 { return -1; }
        if at < s.len { at += 1; }
    }
    return at;
}

// Append a relative suffix in a fresh buffer. Reject a root or drive in
// the suffix instead of silently dropping the base. Failure returns no bytes.
// ```sunbit
// import path;
// fn main() {
//     let manifest, ok = path::join(path::Style.Posix, "app", "bit.project");
//     assert(ok);
//     print(manifest);
// }
// ```
fn join(style: Style, base: const u8[:], suffix: const u8[:]) -> u8[>..], bool {
    var out: u8[>..] = [];
    if root_end(style, base) < 0 || root_end(style, suffix) != 0 { return out, false; }
    out.append(base);
    if base.len > 0 && suffix.len > 0 && !separator(style, base[base.len - 1]) {
        if style == Style.Posix { out.push('/'); }
        else if base.len != 2 || base[1] != ':' { out.push('\\'); }
    }
    out.append(suffix);
    return out, true;
}

// Join using native separators. Dot segments and existing separators stay intact.
fn join(base: const u8[:], suffix: const u8[:]) -> u8[>..], bool {
    return join(native(), base, suffix);
}

// Borrow the parent and final component, ignoring trailing separators.
// A bare component has an empty parent. A root alone has neither part.
fn split(style: Style, s: const u8[:]) -> const u8[:], const u8[:], bool {
    let root = root_end(style, s);
    if root < 0 { return s[..0], s[..0], false; }
    var end = s.len;
    while end > root && separator(style, s[end - 1]) { end -= 1; }
    if end == root { return s[..0], s[..0], false; }
    var start = end;
    while start > root && !separator(style, s[start - 1]) { start -= 1; }
    var stop = start;
    while stop > root && separator(style, s[stop - 1]) { stop -= 1; }
    return s[..stop], s[start..end], true;
}

// Borrow the last component, including a literal . or .. component.
fn file_name(style: Style, s: const u8[:]) -> const u8[:], bool {
    let dir, name, ok = split(style, s);
    return name, ok;
}

// Borrow the last component using the native path syntax.
fn file_name(s: const u8[:]) -> const u8[:], bool {
    return file_name(native(), s);
}

// Borrow the parent without crossing a drive, UNC share or root.
fn parent(style: Style, s: const u8[:]) -> const u8[:], bool {
    let dir, name, ok = split(style, s);
    return dir, ok;
}

// Borrow the parent using the native path syntax.
fn parent(s: const u8[:]) -> const u8[:], bool {
    return parent(native(), s);
}
