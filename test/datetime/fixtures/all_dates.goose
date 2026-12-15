// Enumerate dates independently of the inverse year estimate, including year zero.
import datetime;

fn main() {
    var n: i64 = 0;
    for year in 0..10000 {
        let leap = year % 400 == 0 || (year % 4 == 0 && year % 100 != 0);
        let months = [31, if leap { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
        for len, i in months {
            for j in 0..len {
                let t = datetime::Timestamp { seconds: -62167219200 + n * 86400, .. };
                let c, ok = datetime::to_calendar(t);
                assert(ok && c.year == year && c.month == i + 1 && c.day == j + 1);
                n += 1;
            }
        }
    }
    print(n);
}
