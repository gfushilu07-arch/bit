namespace levels;

fn starts_with(line: const u8[:], prefix: const u8[:]) -> bool {
    return line.len >= prefix.len && line[0..prefix.len] == prefix;
}
