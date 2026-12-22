# bit lang 官网

[bit.mbu.ltd](https://bit.mbu.ltd/) · [English](https://bit.mbu.ltd/en/) · [SUNB-146](https://multica.ai/sunbit/issues/01a29d76-4b23-7474-a121-693aaa6c9845)

官网面向第一次使用 bit lang 的开发者。读者可以对照源码和编译器实测输出，选择平台，再用 `bit` 运行和编译本地项目。源码、归档路径和旧版本仍可能使用 Sunbit 名称。

## 本地构建

从仓库根目录执行，使用 Python 3.10 以上版本和已构建的 `bit`。Windows 使用 `build/Release/bit.exe` 或实际编译器路径。构建目标必须为空。静态资源和字体都在本地，浏览器无需加载第三方脚本。

```sh
out=$(mktemp -d)
python3 -B website/build.py --bit build/bit --out "$out"
python3 -m http.server --directory "$out" --bind 127.0.0.1 8080
```

`index.html` 是双语模板，`[[中文|English]]` 在构建时展开。`examples/` 中每个源文件都有同名 `.out`，传入 `--bit` 时构建器在临时目录逐一检查格式、类型和离线执行结果。CI 的编译器测试也运行这条命令。仅调试布局时可以省略 `--bit`。网页展示预先验证的输出，未提供远程代码执行服务。没有 JavaScript 时，四个例子和三套安装步骤全部展开。

上线前检查两个入口、手机菜单、语言切换、按键焦点、可复制的源码和命令、输出、深链接及无脚本内容。可直接打开 `/en/?example=slice&os=linux#examples`。本次在 Chrome 使用 Playwright 1.58.2，覆盖 320 至 1440 像素的十种宽度。对中英文各两种宽度运行 axe-core 自动检查，另核验 11 个外链。四个例子在公开源码 `f50a334d`、已验收的 `snapshot-949caaa` 和更名后的开发版输出一致。

## 发布与回退

只传输生成目录的内容。`docs/site/` 是独立的历史文档构建，官网直接链接到 GitHub 的文档。不要把仓库、模板、部署配置、调试日志或临时压缩包放到 Web 根目录。

- 共享主机运行 Caddy 2.11.2。主配置已有 `import /etc/caddy/sites.d/*.caddy`。本站只使用 [bit.mbu.ltd.caddy](bit.mbu.ltd.caddy) 和 `/srv/bit.mbu.ltd/`。首次配置前核对现有磁盘配置和运行配置一致，用临时配置导入原有片段及新站点，检查只新增一条对应域名的路由。
- 上传到私有临时目录，验证本地和远端 SHA-256 一致。将静态文件放入新建的 `/srv/bit.mbu.ltd/releases/<版本>`，让 caddy 用户可读。以下命令只切换本站内容，保留上一版本供回退。将 `release` 设置为已核对的目录名。
- 首次添加或修改站点配置时，保存原片段，先在配置目录外检查，再安装到 `/etc/caddy/sites.d/bit.mbu.ltd.caddy`。执行 `caddy validate --config /etc/caddy/Caddyfile` 成功后才执行 `caddy reload --config /etc/caddy/Caddyfile`。验证失败时恢复该片段，其他站点保持原状。日常只更新静态文件，无需重新加载服务。

```sh
set -eu
cd /srv/bit.mbu.ltd
test -r "releases/${release:?}/index.html"
test -r "releases/$release/en/index.html"
readlink current || true
ln -s "releases/$release" "next-$$"
mv -Tf "next-$$" current
```

回退时将 `release` 指向上次记录的目录名，重复上述切换。首次上线若要撤回，只移出本站片段，验证主配置并热加载。不要清理共享证书存储。复核 HTTPS 域名、有效期、HTTP 到 HTTPS 的 308 跳转、两种语言、图片和其他站点的响应。

```sh
curl -sSI http://bit.mbu.ltd/
curl -fsSI https://bit.mbu.ltd/
curl -fsSI https://bit.mbu.ltd/en/
openssl s_client -connect bit.mbu.ltd:443 -servername bit.mbu.ltd </dev/null 2>/dev/null |
  openssl x509 -noout -issuer -subject -dates -ext subjectAltName
```

本次使用 [Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https)，由已启用的系统服务管理签发和续期。保持域名解析、80/443 端口和 Caddy 数据目录可用。证书管理日志可用 `journalctl -u caddy --since today | grep -F bit.mbu.ltd` 核查。2026-12-22 验收看到首次签发与续期窗口，尚未经历实际续期。[Caddy 热加载说明](https://caddyserver.com/docs/command-line#caddy-reload)

## 设计依据

2026-12-22 查阅 [Go 官网源码](https://github.com/golang/website)、[Gleam 网站](https://github.com/gleam-lang/website) 和 [Go 团队的文档实践](https://go.dev/blog/godoc)。参考它们让用户从可读示例进入工具链的方式，以及 [2024 年代码示例阅读研究预印本](https://arxiv.org/abs/2404.02377) 提出的理解成本问题。每个示例只承担一个小任务，页面保留原文件名和真实运行命令。选择预生成两份静态 HTML，避免常驻应用进程，适合共享服务器。

像素岛插画为本站生成。蓝色字母 b 对应语言名称，小鹅呼应 Goose 基线。页面使用 Space Grotesk 排标题、Manrope 排拉丁正文、JetBrains Mono 排代码。拉丁字形来自 Fontsource Variable 的 Space Grotesk 5.3.1、Manrope 5.3.2、JetBrains Mono 5.3.1，许可文本随字体保存在 [assets](assets/) 中。
