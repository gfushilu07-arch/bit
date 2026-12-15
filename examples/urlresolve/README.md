# urlresolve

离线合成 HTTP(S) 地址，或按解码后的键名列出匹配的原始查询字段。无需 TLS 后端。保留同级的 [url](../url/README.md) 包，从仓库或解包根目录运行。

```sh
bit test --locked --offline --project examples/urlresolve/bit.project
bit run --locked --offline --project examples/urlresolve/bit.project -- 'https://a/b/' '../x?k&%6B=&k=a%26b+c#f'
bit run --locked --offline --project examples/urlresolve/bit.project -- 'https://a/b/' '../x?k&%6B=&k=a%26b+c#f' k
```

第一条运行命令输出 `https://a/x?k&%6B=&k=a%26b+c#f`。指定键名 `k` 后输出三行，等号是否存在、转义和次序都保留。

```text
k
%6B=
k=a%26b+c
```

没有匹配字段时输出为空。正常退出码为 0。参数个数错误返回 2，解析或写入失败返回 1。解析错误在标准错误中标出输入、错误类别和从零开始的字节位置。例如传入相对引用 `/%2` 会报告 `urlresolve: reference Kind.Escape at byte 1`。
