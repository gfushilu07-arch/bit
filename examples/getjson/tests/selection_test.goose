import getjson;

fn selected(body: const u8[:], name: const u8[:], expected: const u8[:]) {
    let state, value = getjson::select_value(body, name);
    assert(state == getjson::Selection.Found && value == expected);
}

fn rejected(body: const u8[:], expected: getjson::Selection) {
    let state, value = getjson::select_value(body, "id");
    assert(state == expected && value.len == 0);
}

fn main() {
    selected("{\"meta\":[{\"id\":1}],\"id\": 90071992547409931234567 }", "id", "90071992547409931234567");
    selected("{\"\\u0069d\" : 1.00e+2 }", "id", "1.00e+2");
    selected("{\"id\": \"a\\n\\tb\"}", "id", "\"a\\n\\tb\"");
    selected("{\"id\": [1, {\"a\": false}, null] }", "id", "[1, {\"a\": false}, null]");
    selected("{\"\\uD83D\\uDE00\":true}", "😀", "true");
    selected("{\"\\u0069\\u0064\":42}", "id", "42");
    selected("{\"\\u0069d\":1,\"\\\\u0069d\":2}", "\\u0069d", "2");
    selected("{\"\":null}", "", "null");
    rejected("{\"meta\":{\"id\":1}}", getjson::Selection.Missing);
    rejected("{\"id\":1,\"\\u0069d\":2}", getjson::Selection.Duplicate);
    rejected("{\"id\":1,\"other\":[true,]}", getjson::Selection.Invalid);
    rejected("{\"id\":1} {}", getjson::Selection.Invalid);
    rejected("{\"id\":1,\"bad\":\"\xff\"}", getjson::Selection.Invalid);
    rejected("[{\"id\":1}]", getjson::Selection.Invalid);
}
