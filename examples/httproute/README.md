# httproute

[Sunbit 0.1 · SUNB-99](https://multica.ai/sunbit/issues/SUNB-99) 的纯源码路由包。只依赖 url，使用路径或固定 Git 修订引入。表中每项指定方法、路径、处理函数编号和是否捕获末段。应用负责把编号映射到处理函数，例子见 [用户资料路由](../userd/route.goose)。

~~~goose
import httproute;
const rules = [
    httproute::Rule { verb: "GET", path: "/items/", handler: 1, capture: true },
    httproute::Rule { verb: "POST", path: "/items/latest", handler: 2 },
];
fn main() {
    let result = httproute::lookup(rules, "GET", "/items/%37?full");
    assert(result.kind == httproute::Kind.Found && result.handler == 1);
    assert(result.value == "7" && result.query);
}
~~~

按原始路径匹配静态段。先选择完整静态路径，再选择以斜线结尾并捕获最后一个非空段的规则。同一路径存在但方法不匹配时返回 Method 和声明顺序的 Allow，即使参数规则可以匹配也不回落。相同方法及模式重复时返回 BadRules。GET、POST、PUT、DELETE 可以注册，其他方法只参与匹配。调用方可以在监听前用 valid 检查配置。

先分离查询，参数只解码一次，原样保留加号。拒绝非法 UTF-8、分隔符、点段、控制字符和超过 256 字节的参数。结果独立持有参数，接收缓冲区复用后仍可跨等待使用。调用方决定是否接受查询以及如何解析查询。路由不读取正文。

参照 [axum 0.8.6 路由](https://github.com/tokio-rs/axum/blob/axum-v0.8.6/axum/src/routing/mod.rs) 将路径选择和后续处理分开。小表按两轮线性扫描匹配，重复注册用逐对比较检查，避免附加运行时依赖。包内运行 bit test --locked --offline，仓库内用 python3 test/user_contract.py --exe build/bit 复验两种后端的路径、请求正文与错误分类。
