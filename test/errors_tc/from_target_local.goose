// error: returning a reference rooted in scratch, which dies with this function
fn pick(bytes: const u8[:], use_input: bool) -> const u8[:] {
    var scratch: u8[1] = [66];
    fn leave(s: const u8[:]) { return s from pick; }
    leave(if use_input { bytes } else { scratch[..] });
    return bytes;
}
fn main() { print(pick("A", false)); }
