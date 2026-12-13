// error: returning a reference rooted in scratch, which dies with the call of fail
import exception;
fn fail() {
    var scratch: u8[>..] = [];
    scratch.push('x');
    exception::throw(scratch[..]);
}
fn main() { exception::try<u8[:]>(fail); }
