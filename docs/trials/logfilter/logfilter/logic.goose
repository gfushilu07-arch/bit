namespace logic;
import levels;

fn keep(line: const u8[:]) -> bool {
    return levels::starts_with(line, "ERROR ");
}
