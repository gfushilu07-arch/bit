import queries;
import route;

fn main() {
    let host = "LocalHost:8123";
    assert(route::parse("/health", host, 8123).action == route::Action.Health);
    assert(route::parse("/count", "127.0.0.1:8123", 8123).action == route::Action.All);
    assert(route::parse("/%63ount", host, 8123).action == route::Action.Missing);
    let empty = route::parse("/count?level=", host, 8123);
    assert(empty.action == route::Action.Filter && empty.level.len == 0);
    let filter = route::parse("/count?l%65vel=%26+=%2520%00", host, 8123);
    assert(filter.action == route::Action.Filter && filter.level == "&+=%20\x00");
    for target in ["/count?", "/count?level", "/count?other=error", "/count?level=1&", "/count?level=%ff",
                   "/count?level=1&level=1", "/count?level=a&b=c", "/health?"] {
        assert(route::parse(target, host, 8123).action == route::Action.Bad);
    }
    for bad in ["localhost", "localhost:80", "127.0.0.2:8123", "localhost.example:8123", "[::1]:8123"] {
        assert(route::parse("/health", bad, 8123).action == route::Action.Bad);
    }

    // Force the sibling's reply to arrive first regardless of OS scheduling.
    qlimit<queries::Reply>(queries::capacity);
    queries::slots[0].id = 1;
    queries::slots[1].id = 2;
    assert(qput(queries::Reply { id: 2, slot: 1, status: 200, count: 20 }));
    assert(qput(queries::Reply { id: 1, slot: 0, status: 200, count: 10 }));
    assert(queries::collect(0, true, true).count == 10);
    queries::slots[0].id = 3;
    assert(qput(queries::Reply { id: 3, slot: 0, status: 200, count: 30 }));
    assert(queries::collect(1, true, false).count == 20);
    assert(queries::collect(0, true, false).count == 30);
    assert(queries::reaped == 3 && queries::dropped == 1);
}
