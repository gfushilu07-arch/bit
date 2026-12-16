import userapi;

fn main() {
    assert(!userapi::number(0) && userapi::number(1) && userapi::number(2147483647));
    assert(!userapi::number(-1) && !userapi::number(2147483648));
    var bytes: u8[129] = ['a'; 129];
    assert(userapi::valid_name(bytes[..128]) && !userapi::valid_name(bytes));
    for bad in ["", "\n", "\x7f", "\x00", "\xff"] { assert(!userapi::valid_name(bad)); }
    var profile = userapi::Profile { id: 7, version: 1 };
    profile.name.append("李\"一\\");
    assert(userapi::valid_name(profile.name));
    assert(userapi::body(userapi::Reply { result: userapi::Result.Created, profile: profile }) ==
           "{\"id\":7,\"name\":\"李\\\"一\\\\\",\"version\":1}");
    assert(userapi::body(userapi::Reply { result: userapi::Result.Deleted }) == "");
    assert(userapi::body(userapi::Reply { result: userapi::Result.Healthy }) == "{\"ok\":true}");
    assert(userapi::status(userapi::Result.Duplicate) == 409);
    assert(userapi::status(userapi::Result.Conflict) == 409);
    assert(userapi::status(userapi::Result.Busy) == 503);
    assert(userapi::status(userapi::Result.Unknown) == 504);
    assert(userapi::error_name(userapi::Result.Duplicate) != userapi::error_name(userapi::Result.Conflict));
}
