#!/usr/bin/env python3
"""Build portable diagram SVGs (font outlines) and PNGs for human readers.

The font is used only at generation time. Generated diagrams have no font dependency.
Example font: NotoSansCJKsc-Regular.otf from the official notofonts/noto-cjk repository.
"""
from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

import cairosvg
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

INK = "#183143"
MUTED = "#536976"
BLUE = "#25618c"
TEAL = "#16786b"
AMBER = "#98621b"
BG = "#f5f8fa"
LINE = "#d6e1e8"


class Diagram:
    def __init__(self, font, height, title):
        self.font = font
        self.glyphs = font.getGlyphSet()
        self.cmap = font.getBestCmap()
        self.upem = font["head"].unitsPerEm
        self.defs = {}
        self.parts = []
        self.height = height
        self.title = title
        self.rect(0, 0, 1280, height, BG, radius=0)

    def rect(self, x, y, width, height, fill="white", stroke=None, radius=14, dash=False):
        border = f' stroke="{stroke}" stroke-width="1.5"' if stroke else ""
        if dash:
            border += ' stroke-dasharray="7 6"'
        self.parts.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" fill="{fill}"{border}/>')

    def text(self, x, y, value, size=21, color=INK):
        cursor = 0
        uses = []
        for char in value:
            name = self.cmap.get(ord(char))
            if name is None:
                raise ValueError(f"Font missing glyph {char!r}")
            identifier = f"glyph-{ord(char):x}"
            if identifier not in self.defs:
                pen = SVGPathPen(self.glyphs)
                self.glyphs[name].draw(pen)
                self.defs[identifier] = f'<path id="{identifier}" d="{pen.getCommands()}"/>'
            uses.append(f'<use href="#{identifier}" xlink:href="#{identifier}" transform="translate({cursor},0)"/>')
            cursor += self.font["hmtx"][name][0]
        scale = size / self.upem
        self.parts.append(f'<g role="img" aria-label="{escape(value, quote=True)}" fill="{color}" transform="translate({x},{y}) scale({scale},-{scale})">{"".join(uses)}</g>')
        return cursor * scale

    def arrow(self, points, color=BLUE, dashed=False):
        pairs = " ".join(f"{x},{y}" for x, y in points)
        dash = ' stroke-dasharray="7 6"' if dashed else ""
        self.parts.append(f'<polyline points="{pairs}" fill="none" stroke="{color}" stroke-width="2.4" stroke-linejoin="round"{dash} marker-end="url(#arrow-{color[1:]})"/>')

    def title_block(self, title, subtitle):
        self.text(56, 76, title, 38)
        self.text(56, 118, subtitle, 20, MUTED)

    def node(self, x, y, number, title, details, accent=BLUE, height=170):
        self.rect(x, y, 348, height, "white", LINE)
        self.rect(x, y, 6, height, accent, radius=3)
        self.text(x + 24, y + 39, f"{number}  {title}", 25, accent)
        for index, line in enumerate(details):
            self.text(x + 24, y + 80 + index * 30, line, 19)

    def save(self, root, name):
        markers = []
        for color in (BLUE, TEAL, AMBER, MUTED):
            markers.append(f'<marker id="arrow-{color[1:]}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="{color}"/></marker>')
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
               f'width="1280" height="{self.height}" viewBox="0 0 1280 {self.height}" role="img">'
               f'<title>{escape(self.title)}</title><desc>工程现状示意图。文字已转为矢量轮廓，可跨设备阅读。各文字组保留可访问标签。</desc>'
               '<defs>' + "".join(markers) + "".join(self.defs.values()) + '</defs>'
               + "".join(self.parts) + '</svg>')
        path = root / f"{name}.svg"
        path.write_text(svg, encoding="utf-8")
        cairosvg.svg2png(bytestring=svg.encode(), write_to=str(root / f"{name}.png"), scale=1.5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--font", type=Path, required=True)
    args = parser.parse_args()
    font = TTFont(args.font)
    root = Path(__file__).resolve().parents[1] / "docs/review/images"
    root.mkdir(parents=True, exist_ok=True)

    d = Diagram(font, 1030, "代码审查自动化 Phase 1–2")
    d.title_block("代码审查自动化", "Phase 1–2 工程现状  ·  2026年12月1日  ·  主流程由程序确定，模型负责分析")
    d.rect(56, 148, 1168, 58, "#e9f2f5")
    d.text(80, 184, "已实现：独立审查与报告", 20, BLUE)
    d.text(470, 184, "已验证：真实静态工具", 20, TEAL)
    d.text(863, 184, "待改进：小模型引用质量", 20, AMBER)
    d.node(56, 250, "01", "固定输入", ["C 文件／目录与接口资料", "修改后源码＋文本补丁", "独立副本、版本哈希与清单"])
    d.node(466, 250, "02", "组织上下文", ["按语法切分，失败按行降级", "源码行号、头文件和资料引用", "记录缺失内容与预算裁剪"])
    d.node(876, 250, "03", "运行静态工具", ["Cppcheck 2.10 隔离容器", "显式平台、宏与头文件路径", "归档原始诊断、日志和版本"], TEAL)
    d.arrow([(404, 335), (461, 335)])
    d.arrow([(814, 335), (871, 335)])
    d.arrow([(1050, 420), (1050, 462), (230, 462), (230, 500)], TEAL)
    d.text(478, 450, "工具诊断作为模型上下文与后续核查依据", 18, TEAL)
    d.node(56, 505, "04", "调用模型", ["结构化候选与格式校验", "有限重问、时间与用量预算", "JSON 已验证，引用质量未达标"])
    d.node(466, 505, "05", "核查候选", ["快照、路径、行号和片段", "引用存在性、白名单与去重", "不把定位核查当成逻辑证明"])
    d.node(876, 505, "06", "交付报告", ["发现、待核实项、被拒候选", "完成／部分完成／失败", "覆盖清单与执行证据"])
    d.arrow([(404, 590), (461, 590)])
    d.arrow([(814, 590), (871, 590)])
    d.rect(56, 727, 1168, 113, "white", LINE)
    d.text(80, 765, "每次运行都能追溯", 24)
    d.text(80, 806, "受审源码副本  →  切分单元  →  工具记录  →  模型调用记录  →  JSON／Markdown 报告", 21)
    d.text(56, 895, "证据边界", 25, BLUE)
    d.text(56, 933, "源码引用 ≠ 推理已证实    ·    静态告警 ≠ 运行复现    ·    流程完成 ≠ 代码无缺陷", 21)
    d.text(56, 986, "本轮不含：Git／SVN 命令入口、Testcase 交接、自动修复、FVP／实板执行。", 18, MUTED)
    d.save(root, "review-flow")

    d = Diagram(font, 990, "审查工具链与现有测试构建的边界")
    d.title_block("工具如何进入自动化流程", "工作流负责调度与判定，工具负责执行；模型不直接决定系统命令。")
    d.rect(56, 157, 1168, 70, "#e9f2f5")
    d.text(80, 201, "输入与配置 → 固定调用 → 结构化结果 → 证据归档 → 下一步或终止", 25, BLUE)
    d.node(56, 278, "A", "模型服务", ["复用 OpenAI 兼容接口", "显式模型配置与输出格式", "小模型通路通过，审查质量未达标"], AMBER)
    d.node(466, 278, "B", "审查工作流", ["已实现独立 review 入口", "固定步骤与有限重试", "不允许候选输出选择命令"])
    d.node(876, 278, "C", "静态检查容器", ["已构建并验证 Cppcheck", "输入只读、无网络、限资源", "输出诊断、日志与镜像标识"], TEAL)
    d.arrow([(466, 344), (409, 344)])
    d.arrow([(404, 388), (461, 388)], AMBER)
    d.arrow([(814, 344), (871, 344)])
    d.arrow([(876, 388), (819, 388)], TEAL)
    d.text(56, 506, "已存在的构建入口", 26)
    d.node(56, 540, "D", "Testcase 构建", ["保留原有 build-case", "C 用例链接已安装 SDK", "输出固件、日志与校验值"], MUTED)
    d.node(466, 540, "E", "测试需求与源码", ["后续与协作者约定契约", "从发现提取触发条件与判据", "本轮未接入自动生成"], MUTED)
    d.node(876, 540, "F", "运行验证", ["后续封装 FVP／实板入口", "超时、日志和断言判定", "本轮没有运行复现结论"], MUTED)
    d.arrow([(640, 448), (640, 532)], MUTED, True)
    d.arrow([(466, 625), (409, 625)], MUTED, True)
    d.arrow([(230, 710), (230, 754), (1050, 754), (1050, 716)], MUTED, True)
    d.text(624, 790, "虚线：后续联动，当前未接通", 18, MUTED)
    d.rect(56, 835, 1168, 106, "#fff3df")
    d.text(80, 873, "目标版本必须一致", 24, AMBER)
    d.text(80, 913, "验证 SDK 修改时，需使用修改后的 SDK 构建；仅链接旧库无法证明修改效果。", 21)
    d.save(root, "toolchain-boundary")
    print(root)


if __name__ == "__main__":
    main()
