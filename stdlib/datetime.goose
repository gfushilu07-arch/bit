// Wall time and fixed UTC offsets. Deadlines stay on the task clock in time.
namespace datetime;
import os;
import std;

// Whole Unix seconds rounded down, followed by 0..999999999 nanoseconds.
// One nanosecond before the epoch has seconds = -1 and nanosecond = 999999999.
struct Timestamp {
    seconds:    i64 = 0,
    nanosecond: i64 = 0,
}

// Proleptic Gregorian date and local time. offset_minutes is east of UTC.
// Years 0000..9999, months 1..12, no leap seconds or named time zones.
struct Calendar {
    year:           i64 = 1970,
    month:          i64 = 1,
    day:            i64 = 1,
    hour:           i64 = 0,
    minute:         i64 = 0,
    second:         i64 = 0,
    nanosecond:     i64 = 0,
    offset_minutes: i64 = 0,
}

const billion = 1000000000;
const day_seconds = 86400;

// Split a signed Unix nanosecond count without rounding through floating point.
fn from_unix_ns(ns: i64) -> Timestamp {
    return Timestamp { seconds: div_euclid(ns, billion), nanosecond: ns % billion };
}

// Read the host wall clock, including when the current task uses virtual time.
fn now() -> Timestamp { return from_unix_ns(time_ns()); }

// Returns zero and false on overflow or an unnormalized fraction.
fn to_unix_ns(t: Timestamp) -> i64, bool {
    let low = from_unix_ns(-9223372036854775807 - 1);
    let high = from_unix_ns(9223372036854775807);
    if t.nanosecond < 0 || t.nanosecond >= billion ||
       t.seconds < low.seconds || t.seconds > high.seconds ||
       (t.seconds == low.seconds && t.nanosecond < low.nanosecond) ||
       (t.seconds == high.seconds && t.nanosecond > high.nanosecond) { return 0, false; }
    // low.seconds * billion alone is below i64.min.
    if t.seconds < 0 { return (t.seconds + 1) * billion + (t.nanosecond - billion), true; }
    return t.seconds * billion + t.nanosecond, true;
}

// Days since 0000-01-01. All arguments are in 0..10000, including the
// exclusive upper bound used by the inverse search. Year zero is a leap year.
fn year_start(y: i64) -> i64 {
    return y * 365 + (y + 3) / 4 - (y + 99) / 100 + (y + 399) / 400;
}

fn month_days(y: i64, m: i64) -> i64 {
    if m == 2 {
        if y % 4 == 0 && (y % 100 != 0 || y % 400 == 0) { return 29; }
        return 28;
    }
    if m == 4 || m == 6 || m == 9 || m == 11 { return 30; }
    return 31;
}

fn in_range(t: Timestamp) -> bool {
    return t.seconds >= -year_start(1970) * day_seconds &&
           t.seconds < (year_start(10000) - year_start(1970)) * day_seconds &&
           t.nanosecond >= 0 && t.nanosecond < billion;
}

// Interpret the supplied offset exactly. Reject invalid fields or a UTC
// result outside years 0000..9999, without rolling dates into another month.
fn from_calendar(c: Calendar) -> Timestamp, bool {
    if c.year < 0 || c.year > 9999 || c.month < 1 || c.month > 12 ||
       c.day < 1 || c.day > month_days(c.year, c.month) ||
       c.hour < 0 || c.hour > 23 || c.minute < 0 || c.minute > 59 ||
       c.second < 0 || c.second > 59 ||
       c.offset_minutes < -1439 || c.offset_minutes > 1439 { return Timestamp { .. }, false; }
    var days = year_start(c.year) - year_start(1970) + c.day - 1;
    for m in 1..c.month { days += month_days(c.year, m); }
    let seconds = days * day_seconds + (c.hour * 60 + c.minute - c.offset_minutes) * 60 + c.second;
    let t = Timestamp { seconds: seconds, nanosecond: c.nanosecond };
    if !in_range(t) { return Timestamp { .. }, false; }
    return t, true;
}

// Project onto a fixed offset (-1439..1439 minutes). Both the UTC and
// projected year must fit four digits. Defaults to UTC on every host.
fn to_calendar(t: Timestamp, offset_minutes: i64 = 0) -> Calendar, bool {
    if !in_range(t) || offset_minutes < -1439 || offset_minutes > 1439 { return Calendar { .. }, false; }
    let local = t.seconds + offset_minutes * 60;
    let date = div_euclid(local, day_seconds) + year_start(1970);
    if date < 0 || date >= year_start(10000) { return Calendar { .. }, false; }
    // A Gregorian cycle has exactly 146097 days. The three rounded leap
    // counts in year_start differ from their linear terms by less than
    // two days combined, so the estimate can miss by at most one year.
    var year = date * 400 / 146097;
    if date < year_start(year) { year -= 1; }
    else if date >= year_start(year + 1) { year += 1; }
    var day = date - year_start(year);
    var month = 1;
    loop {
        let size = month_days(year, month);
        if day < size { break; }
        day -= size;
        month += 1;
    }
    let clock = local % day_seconds;
    return Calendar {
        year:   year, month: month, day: day + 1, hour: clock / 3600, minute: clock / 60 % 60,
        second: clock % 60, nanosecond: t.nanosecond, offset_minutes: offset_minutes,
    }, true;
}

fn decimal(bytes: const u8[:]) -> i64 {
    if bytes.len == 0 || bytes.len > 9 { return -1; }
    var n = 0;
    for b in bytes {
        if b < '0' || b > '9' { return -1; }
        n = 10 * n + (b - '0');
    }
    return n;
}

// Parse an explicit RFC 3339 offset and an optional 1..9 digit fraction.
// Return a UTC instant. Z, +00:00 and -00:00 map to the same instant.
// Reject leap seconds, missing offsets and excess digits without truncation.
// ```sunbit
// import datetime;
// fn main() {
//     let t, ok = datetime::parse_rfc3339("1970-01-01T08:00:00+08:00");
//     assert(ok);
//     let text, valid = datetime::format_rfc3339(t);
//     assert(valid);
//     print(text);
// }
// ```
fn parse_rfc3339(text: const u8[:]) -> Timestamp, bool {
    let invalid = Timestamp { .. };
    if text.len < 20 || text.len > 35 || text[4] != '-' || text[7] != '-' ||
       (text[10] != 'T' && text[10] != 't') || text[13] != ':' || text[16] != ':' {
        return invalid, false;
    }
    var at = 19;
    var ns = 0;
    if text[at] == '.' {
        at += 1;
        let start = at;
        while at < text.len && text[at] >= '0' && text[at] <= '9' { at += 1; }
        ns = decimal(text[start..at]);
        if ns < 0 || at == text.len { return invalid, false; }
        for i in (at - start)..9 { ns *= 10; }
    }
    var offset = 0;
    if text[at] == 'Z' || text[at] == 'z' {
        if at + 1 != text.len { return invalid, false; }
    } else {
        if at + 6 != text.len || (text[at] != '+' && text[at] != '-') || text[at + 3] != ':' {
            return invalid, false;
        }
        let h = decimal(text[at + 1..at + 3]);
        let m = decimal(text[at + 4..]);
        if h < 0 || h > 23 || m < 0 || m > 59 { return invalid, false; }
        offset = h * 60 + m;
        if text[at] == '-' { offset = -offset; }
    }
    return from_calendar(Calendar {
        year:       decimal(text[..4]), month: decimal(text[5..7]), day: decimal(text[8..10]),
        hour:       decimal(text[11..13]), minute: decimal(text[14..16]), second: decimal(text[17..19]),
        nanosecond: ns, offset_minutes: offset,
    });
}

// Return owned RFC 3339 bytes with capacity for the longest form.
// This value can cross await. Invalid input returns empty bytes and false.
// Use Z at UTC and omit insignificant trailing fractional zeros.
fn format_rfc3339(t: Timestamp, offset_minutes: i64 = 0) -> u8[..35], bool {
    var out: u8[..35] = [];
    let c, valid = to_calendar(t, offset_minutes);
    if !valid { return out, false; }
    fn pair(value: i64) { format_int(out, value, 10, 2, '0'); }
    format_int(out, c.year, 10, 4, '0');
    out.push('-'); pair(c.month);
    out.push('-'); pair(c.day);
    out.push('T'); pair(c.hour);
    out.push(':'); pair(c.minute);
    out.push(':'); pair(c.second);
    if c.nanosecond != 0 {
        var fraction, width = c.nanosecond, 9;
        while fraction % 10 == 0 { fraction /= 10; width -= 1; }
        out.push('.');
        format_int(out, fraction, 10, width, '0');
    }
    if offset_minutes == 0 { out.push('Z'); }
    else {
        var minutes = offset_minutes;
        if minutes < 0 { out.push('-'); minutes = -minutes; }
        else { out.push('+'); }
        pair(minutes / 60);
        out.push(':'); pair(minutes % 60);
    }
    return out, true;
}
