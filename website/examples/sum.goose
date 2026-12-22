fn total(values: i64[:]) -> i64 {
    var sum = 0;
    for value in values { sum += value; }
    return sum;
}

fn main() {
    let sizes = [8, 16, 32, 64];
    print(total(sizes), " bytes");
}
