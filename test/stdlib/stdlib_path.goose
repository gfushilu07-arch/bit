// runtime-debug: exercise both lexical styles regardless of the host.
import path;

fn joined(style: path::Style, base: const u8[:], next: const u8[:], expected: const u8[:]) {
    let result, ok = path::join(style, base, next);
    assert(ok && result == expected);
}

fn refused(style: path::Style, base: const u8[:], next: const u8[:]) {
    let result, ok = path::join(style, base, next);
    assert(!ok && result.len == 0);
}

fn parts(style: path::Style, s: const u8[:], dir: const u8[:], leaf: const u8[:]) {
    let d, parent_ok = path::parent(style, s);
    let n, name_ok = path::file_name(style, s);
    assert(parent_ok && name_ok && d == dir && n == leaf);
}

fn no_parts(style: path::Style, s: const u8[:]) {
    let d, n, ok = path::split(style, s);
    assert(!ok && d.len == 0 && n.len == 0);
}

fn main() {
    let posix = path::Style.Posix;
    let win = path::Style.Windows;
    for style in [posix, win] {
        joined(style, "", "", "");
        joined(style, "", "name", "name");
        joined(style, "dir/", "", "dir/");
        joined(style, "a//", "b", "a//b");
        refused(style, "prefix", "/abs");
        refused(style, "", "/abs");
        refused(style, "prefix", "b\0c");
        refused(style, "a\0b", "c");
        no_parts(style, "");
        no_parts(style, "/");
        no_parts(style, "in\0valid");
        parts(style, "child", "", "child");
        parts(style, "a///b///", "a", "b");
        parts(style, "a/.", "a", ".");
        parts(style, "a/../", "a", "..");
    }
    joined(posix, "/", "a", "/a");
    joined(posix, "link", "../b", "link/../b");
    joined(posix, "a\\", "C:b", "a\\/C:b");
    joined(posix, "x", [255, 92], ['x', '/', 255, 92]);
    parts(posix, [255, '/', 92, 254], [255], [92, 254]);
    parts(posix, "//leaf/", "//", "leaf");
    no_parts(posix, "///");
    joined(win, "C:", "leaf", "C:leaf");
    joined(win, "D:relative", "leaf", "D:relative\\leaf");
    joined(win, "D:\\", "中文 路径", "D:\\中文 路径");
    joined(win, "c:/a", "../b", "c:/a\\../b");
    joined(win, "\\\\host\\share", "a", "\\\\host\\share\\a");
    joined(win, "abc", "�", "abc\\�");
    parts(win, "C:name", "C:", "name");
    parts(win, "C:/dir\\", "C:/", "dir");
    parts(win, "C:\\dir/a\\b", "C:\\dir/a", "b");
    parts(win, "\\rooted", "\\", "rooted");
    parts(win, "//host/share\\dir/", "//host/share\\", "dir");
    no_parts(win, "\\");
    no_parts(win, "C:");
    no_parts(win, "C:/");
    no_parts(win, "\\\\host\\share");
    no_parts(win, "//host/share/");
    refused(win, "C:", "\\rooted");
    refused(win, "a", "C:relative");
    refused(win, "a", "z:/absolute");
    refused(win, "a", "\\\\server\\share");
    refused(win, "a", "1:bad");
    refused(win, "//server", "share");
    refused(win, "//server/", "share");
    refused(win, "///share", "x");
    refused(win, "\\\\?\\C:\\foo", "x");
    refused(win, "//./device", "x");
    refused(win, "中文", [255]);
    refused(win, [0xED, 0xA0, 0x80], "leaf");
    no_parts(win, [0xF0, 0x9F]);
    var source: u8[3] = ['a', '/', 'b'];
    let owned, ok = path::join(posix, source, "tail");
    source[0] = 'x';
    assert(ok && owned == "a/b/tail");
    let leaf, has_leaf = path::file_name("a/b");
    let dir, has_dir = path::parent("a/b");
    assert(has_leaf && leaf == "b" && has_dir && dir == "a");
    print("path: lexical joins, roots and borrowed components passed");
}
