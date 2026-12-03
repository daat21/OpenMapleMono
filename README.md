<h1 align="center">Open Maple Mono</h1>
<h3 align="center">- OpenMono Nerd + Maple Mono -</h3>

## 介绍

**Open Maple Mono** 是一款基于 GitHub Actions 自动构建的 [OpenMono](https://github.com/anomalyco/openmono) + [Maple Mono](https://github.com/subframe7536/maple-font) 合成字体，思路参考 [Fusion-JetBrainsMapleMono](https://github.com/SpaceTimee/Fusion-JetBrainsMapleMono)。

## 字形特征

* 以 OpenMono Nerd 为底，Maple Mono 只补 OpenMono 缺的中日字形：约 2.1 万个码位，包括全部常用汉字、平假名、片假名、注音、中日标点和全角符号
* OpenMono 原有字形原样保留：拉丁字母、编程连字，以及比官方 Nerd Fonts 3.4.0 还多 219 个的 Nerd 图标
* 中英文 2:1 宽，等宽对齐
* 补进来的字形先规范化：合并重叠笔画、统一为 TrueType 顺时针轮廓、拆解组件；整体下移 20 单位，与 OpenMono 的拉丁字母视觉居中
* 100 Thin 到 800 ExtraBold 共 8 个字重，各带斜体，共 16 个样式（Maple Mono 没有 900，所以不做 Black）
  * Regular / Bold 以 OpenMono Nerd 为底
  * 其他字重以同字重的 OpenMono 为底，按 OpenMono Nerd 的样子补齐：
    * Nerd 版改成单格宽的箭头、破折号、几何图形等，用同字重 OpenMono 自带的单格版本，粗细与正文一致
    * Nerd 图标等 Nerd 专属字形从 OpenMono Nerd 原样复制（100–500 取 Regular，600–800 取 Bold；图标本身不分字重）
    * 中日字形用同字重的 Maple Mono
  * 各字重的字符集和每个字符的格宽完全一致

## 下载

**[OpenMapleMono.zip（最新版）](https://github.com/daat21/OpenMapleMono/releases/latest/download/OpenMapleMono.zip)** · [所有版本](https://github.com/daat21/OpenMapleMono/releases)

解压后安装需要的 `.ttf`（全部 16 个，或只装要用的字重），在终端或编辑器里把字体设为 `Open Maple Mono`，字重设为 100–800。

> 只认旧式（GDI）4 样式字体族的程序里，Regular / Bold 以外的字重显示为单独的字体族，例如 `Open Maple Mono Thin`、`Open Maple Mono Medium`。

## 版本号

`1.<OpenMono 版本数字>.<Maple Mono 版本数字>`。例如 `v1.1001.79` = OpenMono v1.001 + Maple Mono v7.9。

## 构建流程

1. 每 6 小时检查一次 OpenMono 和 Maple Mono 的最新 Release
2. 有新版本时，下载 `OpenMonoNerd-*.zip`、`OpenMono-*.zip`（只取正常字宽的 100–800 字重）和 `MapleMonoNormal-NF-CN-unhinted.zip`（校验 sha256），合成、自检后发布到 Release
3. 也可以在 Actions 页面手动运行 **Fuse Fonts**，勾选 `force` 强制重新构建

本地构建：

```sh
uv run --no-project --with fonttools==4.69.1 --with skia-pathops==0.9.2 \
  python -I -X utf8 build_openmaple.py \
  --base-dir  <OpenMonoNerd-*.ttf 所在目录> \
  --plain-dir <OpenMono-*.ttf 所在目录；可选，用于生成 Regular / Bold 以外的字重> \
  --donor-dir <MapleMonoNormal-NF-CN-*.ttf 所在目录> \
  --out-dir   fonts
```

最近一次保活检查（北京时间）：<!--LAST_CHECK-->2026-12-03 21:00:00<!--LAST_CHECK-->

## 致谢

* **OpenMono**（基于 Iosevka）：提供所有非中日字形、Nerd 图标，以及 Regular / Bold 以外的字重
* **Maple Mono**：提供所有中日字形
* **Resource Han Rounded / Source Han Sans**：Maple Mono 中日字形的基础
* **Fusion-JetBrainsMapleMono**：合成思路与自动构建流程

## 开源协议

[SIL OFL 1.1](OFL.txt)。Release 包内另附 OpenMono Nerd 自带的各图标集授权（`licenses/`）。
