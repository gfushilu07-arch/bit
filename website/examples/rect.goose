struct Rect { width: i64, height: i64 }

fn area(r: Rect) -> i64 {
    r.width * r.height
}

fn main() {
    let tile = Rect { width: 8, height: 8 };
    print(area(tile), " pixels");
}
