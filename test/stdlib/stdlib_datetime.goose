// runtime-debug: signed extremes, Gregorian dates and exact offset conversions.
import datetime;

fn roundtrip(ns: i64, utc: const u8[:]) {
    let t = datetime::from_unix_ns(ns);
    let text, ok = datetime::format_rfc3339(t);
    assert(ok && text == utc);
    let again, parsed = datetime::parse_rfc3339(text);
    let n, fits = datetime::to_unix_ns(again);
    assert(parsed && fits && n == ns && again == t);
}

fn shifted(input: const u8[:], utc: const u8[:], offset: i64, local: const u8[:]) {
    let t, ok = datetime::parse_rfc3339(input);
    let z, good = datetime::format_rfc3339(t);
    assert(ok && good && z == utc);
    let text, valid = datetime::format_rfc3339(t, offset);
    let back, parsed = datetime::parse_rfc3339(text);
    assert(valid && text == local && parsed && t == back);
    let c, projected = datetime::to_calendar(t, offset);
    let again, accepted = datetime::from_calendar(c);
    assert(projected && accepted && again == t && c.offset_minutes == offset);
}

fn bad(input: const u8[:]) {
    let t, ok = datetime::parse_rfc3339(input);
    assert(!ok);
}

fn no_ns(t: datetime::Timestamp) {
    let n, ok = datetime::to_unix_ns(t);
    assert(!ok && n == 0);
}

fn no_date(t: datetime::Timestamp, offset: i64) {
    let text, ok = datetime::format_rfc3339(t, offset);
    assert(!ok && text.len == 0);
}

fn main() {
    let low = -9223372036854775807 - 1;
    let high = 9223372036854775807;
    roundtrip(low, "1677-09-21T00:12:43.145224192Z");
    roundtrip(-1000000001, "1969-12-31T23:59:58.999999999Z");
    roundtrip(-1000000000, "1969-12-31T23:59:59Z");
    roundtrip(-1, "1969-12-31T23:59:59.999999999Z");
    roundtrip(0, "1970-01-01T00:00:00Z");
    roundtrip(1, "1970-01-01T00:00:00.000000001Z");
    roundtrip(120000000, "1970-01-01T00:00:00.12Z");
    roundtrip(high, "2262-04-11T23:47:16.854775807Z");
    let early, a = datetime::parse_rfc3339("1677-09-21T00:12:43.145224191Z");
    let late, b = datetime::parse_rfc3339("2262-04-11T23:47:16.854775808Z");
    assert(a && b);
    no_ns(early);
    no_ns(late);
    for t in [datetime::Timestamp { seconds: low, .. }, datetime::Timestamp { seconds: high, .. },
              datetime::Timestamp { nanosecond: -1, .. }, datetime::Timestamp { nanosecond: 1000000000, .. }] {
        no_ns(t);
        no_date(t, 0);
    }
    shifted("0000-02-29t23:59:59.000z", "0000-02-29T23:59:59Z", 1, "0000-03-01T00:00:59+00:01");
    shifted("2000-03-01T00:00:00+05:45", "2000-02-29T18:15:00Z", -210, "2000-02-29T14:45:00-03:30");
    shifted("1999-12-31T23:59:59.001020-00:01", "2000-01-01T00:00:59.00102Z", 1439, "2000-01-01T23:59:59.00102+23:59");
    shifted("1970-01-01T00:00:00-00:00", "1970-01-01T00:00:00Z", -1439, "1969-12-31T00:01:00-23:59");
    shifted("2024-02-29T12:00:00.123456789+00:00", "2024-02-29T12:00:00.123456789Z", 0, "2024-02-29T12:00:00.123456789Z");
    let start, first = datetime::parse_rfc3339("0000-01-01T00:00:00Z");
    let end, last = datetime::parse_rfc3339("9999-12-31T23:59:59.999999999Z");
    assert(first && last && start.seconds == -62167219200 && end.seconds == 253402300799);
    no_date(start, -1);
    no_date(end, 1);
    no_date(start, 1440);
    no_date(end, -1440);
    no_date(end, high);
    no_date(start, low);
    for c in [datetime::Calendar { year: low, .. }, datetime::Calendar { month: high, .. },
              datetime::Calendar { offset_minutes: high, .. }, datetime::Calendar { nanosecond: low, .. }] {
        let value, valid = datetime::from_calendar(c);
        assert(!valid);
    }
    bad("");
    bad("0000-01-01T00:00:00+00:01");
    bad("9999-12-31T23:59:59-00:01");
    bad("1900-02-29T00:00:00Z");
    bad("2100-02-29T00:00:00Z");
    bad("2000-04-31T00:00:00Z");
    bad("2024-01-00T00:00:00Z");
    bad("2024-13-01T00:00:00Z");
    bad("2024-01-01T24:00:00Z");
    bad("2024-01-01T23:60:00Z");
    bad("2016-12-31T23:59:60Z");
    bad("2024-01-01T00:00:00+24:00");
    bad("2024-01-01T00:00:00+01:60");
    bad("2024-01-01T00:00:00-0x:00");
    bad("2024-01-01T00:00:00+0800");
    bad("2024-01-01T00:00:00.1");
    bad("2024-01-01T00:00:00.");
    bad("2024-01-01T00:00:00.Z");
    bad("2024-01-01T00:00:00.1234567890Z");
    bad("2024-01-01T00:00:00,5Z");
    bad("2024-01-01T00:00:00Z\0");
    bad("2024-01-01T00:00:00Z\n");
    bad("2024-01-01 00:00:00Z");
    let valid = "2024-12-01T23:59:59.123456789-12:34";
    for i in valid.len {
        var corrupted: u8[>..] = [];
        corrupted.append(valid);
        corrupted[i] = 0xff;
        bad(corrupted);
        bad(valid[..i]);
    }
    print("datetime ok");
}
