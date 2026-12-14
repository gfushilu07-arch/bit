import net;
import task;
type Connection = linear net::Socket;

async fn detached(socket: linear net::Socket) {
    defer net::close(take socket);
    // error: a network operation must be awaited by its owner
    let saved = net::read_some(socket);
    task::discard(take saved);
}

async fn missing(listener: linear net::Listener) {
    // error: network handle listener has no registered close at suspension
    await task::checkpoint();
    net::close(take listener);
}

// error: network resources can only be constructed by the network module
fn forge() { let socket = Connection { domain: 0, ticket: 1 }; net::close(take socket); }

// error: the network driver is private
extern fn early() = "gs_net_write_delivered";
fn call_private() { early(); }

async fn detached_exact(socket: linear net::Socket) {
    defer net::close(take socket);
    // error: a network operation must be awaited by its owner
    let saved = net::read_exact<u8[4]>(socket);
    task::discard(take saved);
}

async fn detached_write(socket: linear net::Socket) {
    defer net::close(take socket);
    // error: a network operation must be awaited by its owner
    let saved = net::write_all(socket, "abcd");
    task::discard(take saved);
}
