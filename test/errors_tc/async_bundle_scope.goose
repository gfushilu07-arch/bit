import file;
import task;

struct Inputs { left: linear file::Reader, right: linear file::Reader }

// error: unpack resource fields before passing them to a cold coroutine
async fn cold(pair: Inputs) {
    let a, b = take pair;
    defer file::close(take a);
    defer file::close(take b);
    await task::checkpoint();
}

async fn packed(a: linear file::Reader, b: linear file::Reader) {
    let pair = Inputs { left: take a, right: take b };
    async scope group {
        // error: unpack resource bundle pair and register each close before suspension
    }
    let l, r = take pair;
    file::close(take l);
    file::close(take r);
}

async fn unguarded(a: linear file::Reader, b: linear file::Reader) {
    let pair = Inputs { left: take a, right: take b };
    let l, r = take pair;
    defer file::close(take l);
    async scope group {
        // error: reader r has no registered close at suspension
    }
    file::close(take r);
}
