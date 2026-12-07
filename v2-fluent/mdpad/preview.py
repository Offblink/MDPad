"""Markdown 预览组件：QWebEngineView + 链接拦截 + 图片基准目录。"""
import json
import os
import time
import webbrowser
import html as html_module

from PyQt5.QtCore import Qt, QUrl, QObject, pyqtSignal, pyqtSlot, QPoint, QRect
from PyQt5.QtWebEngineWidgets import (
    QWebEngineView, QWebEnginePage, QWebEngineSettings,
)
from PyQt5.QtWebChannel import QWebChannel

import markdown

from .links import classify_navigation_url, local_path_from_navigation, _fix_local_paths
from .math_ext import KATEX_CSS, KATEX_DIR, KATEX_JS, MathExtension, render_function_js
from .mermaid_ext import MERMAID_JS, MermaidExtension, render_function_js as mermaid_render_function_js
from .srcmap import tag_top_blocks
from . import annotations


# 预览页基础 HTML：样式 + JS→Python 桥 + 外部协议链接拦截
BASE_HTML = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <!--mdpad-katex-head-->
    <style>
        /* GitHub风格的Markdown样式 */
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
            font-size: 16px;
            line-height: 1.6;
            color: #24292e;
            background-color: #fff;
            padding: 20px;
            max-width: 800px;
            margin: 0 auto;
        }

        /* 标题 */
        h1, h2, h3, h4, h5, h6 {
            margin-top: 24px;
            margin-bottom: 16px;
            font-weight: 600;
            line-height: 1.25;
            padding-bottom: 0.3em;
            border-bottom: 1px solid #eaecef;
        }

        h1 { font-size: 2em; }
        h2 { font-size: 1.5em; }
        h3 { font-size: 1.25em; }
        h4 { font-size: 1em; }
        h5 { font-size: 0.875em; }
        h6 { font-size: 0.85em; color: #6a737d; }

        /* 段落和文本 */
        p {
            margin-top: 0;
            margin-bottom: 16px;
        }

        /* 列表 */
        ul, ol {
            padding-left: 2em;
            margin-top: 0;
            margin-bottom: 16px;
        }

        li + li {
            margin-top: 0.25em;
        }

        /* 代码 */
        code {
            font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, Courier, monospace;
            font-size: 85%;
            padding: 0.2em 0.4em;
            margin: 0;
            background-color: rgba(27,31,35,0.05);
            border-radius: 3px;
        }

        pre {
            background-color: #f6f8fa;
            border-radius: 3px;
            padding: 16px;
            overflow: auto;
            line-height: 1.45;
        }

        pre code {
            background-color: transparent;
            padding: 0;
            border-radius: 0;
        }

        /* 引用 */
        blockquote {
            padding: 0 1em;
            color: #6a737d;
            border-left: 0.25em solid #dfe2e5;
            margin: 0 0 16px 0;
        }

        blockquote > :first-child {
            margin-top: 0;
        }

        blockquote > :last-child {
            margin-bottom: 0;
        }

        /* 表格 */
        table {
            border-spacing: 0;
            border-collapse: collapse;
            margin-bottom: 16px;
            width: 100%;
        }

        th, td {
            padding: 6px 13px;
            border: 1px solid #dfe2e5;
        }

        th {
            font-weight: 600;
            background-color: #f6f8fa;
        }

        tr:nth-child(2n) {
            background-color: #f6f8fa;
        }

        /* 链接 */
        a {
            color: #0366d6;
            text-decoration: none;
        }

        a:hover {
            text-decoration: underline;
        }

        /* 图片 */
        img {
            max-width: 100%;
            box-sizing: initial;
            background-color: #fff;
            border-style: none;
        }

        /* 水平线 */
        hr {
            height: 0.25em;
            padding: 0;
            margin: 24px 0;
            background-color: #e1e4e8;
            border: 0;
        }

        /* 任务列表 */
        .task-list-item {
            list-style-type: none;
        }

        .task-list-item-checkbox {
            margin: 0 0.2em 0.25em -1.6em;
            vertical-align: middle;
        }

        /* 换行标签样式 */
        br {
            display: block;
            content: "";
            margin-top: 0.5em;
        }

        /* 代码高亮 */
        .codehilite .hll { background-color: #ffffcc }
        .codehilite  { background: #f8f8f8; }
        .codehilite .c { color: #408080; font-style: italic } /* Comment */
        .codehilite .err { border: 1px solid #FF0000 } /* Error */
        .codehilite .k { color: #008000; font-weight: bold } /* Keyword */
        .codehilite .o { color: #666666 } /* Operator */
        .codehilite .ch { color: #408080; font-style: italic } /* Comment.Hashbang */
        .codehilite .cm { color: #408080; font-style: italic } /* Comment.Multiline */
        .codehilite .cp { color: #BC7A00 } /* Comment.Preproc */
        .codehilite .cpf { color: #408080; font-style: italic } /* Comment.PreprocFile */
        .codehilite .c1 { color: #408080; font-style: italic } /* Comment.Single */
        .codehilite .cs { color: #408080; font-style: italic } /* Comment.Single */
        .codehilite .gd { color: #A00000 } /* Generic.Deleted */
        .codehilite .ge { font-style: italic } /* Generic.Emph */
        .codehilite .gr { color: #FF0000 } /* Generic.Error */
        .codehilite .gh { color: #000080; font-weight: bold } /* Generic.Heading */
        .codehilite .gi { color: #00A000 } /* Generic.Inserted */
        .codehilite .go { color: #888888 } /* Generic.Output */
        .codehilite .gp { color: #000080; font-weight: bold } /* Generic.Prompt */
        .codehilite .gs { font-weight: bold } /* Generic.Strong */
        .codehilite .gu { color: #800080; font-weight: bold } /* Generic.Subheading */
        .codehilite .gt { color: #0044DD } /* Generic.Traceback */
        .codehilite .kc { color: #008000; font-weight: bold } /* Keyword.Constant */
        .codehilite .kd { color: #008000; font-weight: bold } /* Keyword.Declaration */
        .codehilite .kn { color: #008000; font-weight: bold } /* Keyword.Namespace */
        .codehilite .kp { color: #008000 } /* Keyword.Pseudo */
        .codehilite .kr { color: #008000; font-weight: bold } /* Keyword.Reserved */
        .codehilite .kt { color: #B00040 } /* Keyword.Type */
        .codehilite .m { color: #666666 } /* Literal.Number */
        .codehilite .s { color: #BA2121 } /* Literal.String */
        .codehilite .na { color: #7D9029 } /* Name.Attribute */
        .codehilite .nb { color: #008000 } /* Name.Builtin */
        .codehilite .nc { color: #0000FF; font-weight: bold } /* Name.Class */
        .codehilite .no { color: #880000 } /* Name.Constant */
        .codehilite .nd { color: #AA22FF } /* Name.Decorator */
        .codehilite .ni { color: #999999; font-weight: bold } /* Name.Entity */
        .codehilite .ne { color: #D2413A; font-weight: bold } /* Name.Exception */
        .codehilite .nf { color: #0000FF } /* Name.Function */
        .codehilite .nl { color: #A0A000 } /* Name.Label */
        .codehilite .nn { color: #0000FF; font-weight: bold } /* Name.Namespace */
        .codehilite .nt { color: #008000; font-weight: bold } /* Name.Tag */
        .codehilite .nv { color: #19177C } /* Name.Variable */
        .codehilite .ow { color: #AA22FF; font-weight: bold } /* Operator.Word */
        .codehilite .w { color: #bbbbbb } /* Text.Whitespace */
        .codehilite .mb { color: #666666 } /* Literal.Number.Bin */
        .codehilite .mf { color: #666666 } /* Literal.Number.Float */
        .codehilite .mh { color: #666666 } /* Literal.Number.Hex */
        .codehilite .mi { color: #666666 } /* Literal.Number.Integer */
        .codehilite .mo { color: #666666 } /* Literal.Number.Oct */
        .codehilite .sa { color: #BA2121 } /* Literal.String.Affix */
        .codehilite .sb { color: #BA2121 } /* Literal.String.Backtick */
        .codehilite .sc { color: #BA2121 } /* Literal.String.Char */
        .codehilite .dl { color: #BA2121 } /* Literal.String.Delimiter */
        .codehilite .sd { color: #BA2121; font-style: italic } /* Literal.String.Doc */
        .codehilite .s2 { color: #BA2121 } /* Literal.String.Double */
        .codehilite .se { color: #BB6622; font-weight: bold } /* Literal.String.Escape */
        .codehilite .sh { color: #BA2121 } /* Literal.String.Heredoc */
        .codehilite .si { color: #BB6688; font-weight: bold } /* Literal.String.Interpol */
        .codehilite .sx { color: #008000 } /* Literal.String.Other */
        .codehilite .sr { color: #BB6688 } /* Literal.String.Regex */
        .codehilite .s1 { color: #BA2121 } /* Literal.String.Single */
        .codehilite .ss { color: #19177C } /* Literal.String.Symbol */
        .codehilite .bp { color: #008000 } /* Name.Builtin.Pseudo */
        .codehilite .fm { color: #0000FF } /* Name.Function.Magic */
        .codehilite .vc { color: #19177C } /* Name.Variable.Class */
        .codehilite .vg { color: #19177C } /* Name.Variable.Global */
        .codehilite .vi { color: #19177C } /* Name.Variable.Instance */
        .codehilite .vm { color: #19177C } /* Name.Variable.Magic */
        .codehilite .il { color: #666666 } /* Literal.Number.Integer.Long */

        /* 数学公式（KaTeX 渲染前的占位元素） */
        .mdpad-math {
            white-space: nowrap;
        }

        .mdpad-math-display {
            display: block;
            text-align: center;
            margin: 1em 0;
            overflow-x: auto;
            overflow-y: hidden;
        }

        .mdpad-math-display .katex-display {
            margin: 0;
        }

        /* 流程图（mermaid 渲染前的占位元素）：没画出来时按代码块样式显示源码 */
        .mdpad-mermaid {
            font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, Courier, monospace;
            font-size: 85%;
            background-color: #f6f8fa;
            border-radius: 3px;
            padding: 16px;
            overflow: auto;
            white-space: pre-wrap;
        }

        /* 画出来了：SVG 居中、可缩放，占位的代码样式退掉 */
        .mdpad-mermaid.mdpad-mermaid-done {
            font-family: inherit;
            font-size: inherit;
            background-color: transparent;
            padding: 0;
            margin: 1em 0;
            overflow: visible;
            white-space: normal;
            text-align: center;
        }

        .mdpad-mermaid.mdpad-mermaid-done svg {
            max-width: 100%;
            height: auto;
        }

        /* 查找命中（分屏/预览模式下的预览侧高亮） */
        mark.mdpad-find {
            background: #fff3b0;
            color: inherit;
            padding: 0;
        }

        mark.mdpad-find.mdpad-find-active {
            background: #9ecbff;
        }

        /* 划线笔记：颜色只改底色，文字颜色继承正文 */
        mark.mdpad-annot {
            color: inherit;
            padding: 0;
            border-radius: 2px;
            cursor: pointer;
            box-shadow: inset 0 -0.15em 0 rgba(0, 0, 0, 0.08);
        }

        mark.mdpad-annot-yellow { background: rgba(255, 214, 10, 0.38); }
        mark.mdpad-annot-green { background: rgba(52, 168, 83, 0.26); }
        mark.mdpad-annot-blue { background: rgba(64, 150, 255, 0.26); }

        mark.mdpad-annot:hover { filter: brightness(0.96); }

        /* 查找定位到某条划线笔记：焦点只画在被划住的那一小块区域上（笔记正文不在页面里） */
        mark.mdpad-annot.mdpad-annot-focus {
            background: #9ecbff;
            box-shadow: inset 0 -0.25em 0 rgba(0, 102, 214, 0.45),
                        0 0 0 2px rgba(0, 102, 214, 0.55);
        }

        #mdpad-annot-toolbar {
            position: fixed;
            display: none;
            align-items: center;
            gap: 6px;
            padding: 5px 7px;
            background: #fff;
            border: 1px solid #d0d7de;
            border-radius: 8px;
            box-shadow: 0 4px 14px rgba(27, 31, 35, 0.18);
            z-index: 2147483000;
        }

        .mdpad-annot-swatch {
            width: 18px;
            height: 18px;
            padding: 0;
            border: 1px solid rgba(27, 31, 35, 0.18);
            border-radius: 50%;
            cursor: pointer;
        }

        .mdpad-annot-swatch-yellow { background: #ffe680; }
        .mdpad-annot-swatch-green { background: #bfe6c9; }
        .mdpad-annot-swatch-blue { background: #bcdcff; }

        /* 点选颜色后不要留下焦点方框（mousedown 已 preventDefault，这里再兜底） */
        .mdpad-annot-swatch:focus,
        .mdpad-annot-note-btn:focus,
        #mdpad-annot-popover .mdpad-annot-popover-actions button:focus,
        #mdpad-annot-popover .mdpad-annot-confirm button:focus {
            outline: none;
        }

        .mdpad-annot-note-btn,
        #mdpad-annot-popover .mdpad-annot-popover-actions button,
        #mdpad-annot-popover .mdpad-annot-confirm button {
            font: inherit;
            font-size: 13px;
            padding: 2px 8px;
            border: 1px solid #d0d7de;
            border-radius: 6px;
            background: #f6f8fa;
            color: #24292e;
            cursor: pointer;
        }

        #mdpad-annot-popover {
            position: fixed;
            display: none;
            width: 280px;
            padding: 10px;
            background: #fff;
            border: 1px solid #d0d7de;
            border-radius: 10px;
            box-shadow: 0 8px 24px rgba(27, 31, 35, 0.22);
            z-index: 2147483001;
        }

        .mdpad-annot-popover-colors {
            display: flex;
            gap: 6px;
            margin-bottom: 8px;
        }

        .mdpad-annot-text {
            box-sizing: border-box;
            width: 100%;
            height: 88px;
            min-height: 88px;
            max-height: 40vh;
            padding: 6px 8px;
            font: inherit;
            font-size: 14px;
            color: #24292e;
            background: #fff;
            border: 1px solid #d0d7de;
            border-radius: 6px;
            resize: none;              /* 原生缩放柄和滚动条都不要 */
            overflow-y: auto;
            overscroll-behavior: contain;  /* 滚到底也不把滚动链给预览页 */
            scrollbar-width: thin;     /* 新内核；Chromium 83 主要走下面的 webkit 规则 */
        }

        .mdpad-annot-text:focus {
            outline: none;
            border-color: #0078d4;
        }

        /* 细滚动条：透明轨道 + 半透明圆角滑块，不要 Windows 原生带箭头的粗条 */
        .mdpad-annot-text::-webkit-scrollbar {
            width: 6px;
        }

        .mdpad-annot-text::-webkit-scrollbar-track {
            background: transparent;
        }

        .mdpad-annot-text::-webkit-scrollbar-thumb {
            background: rgba(27, 31, 35, 0.18);
            border-radius: 3px;
        }

        .mdpad-annot-text::-webkit-scrollbar-thumb:hover {
            background: rgba(27, 31, 35, 0.34);
        }

        .mdpad-annot-text::-webkit-scrollbar-button,
        .mdpad-annot-text::-webkit-scrollbar-corner {
            display: none;
        }

        .mdpad-annot-popover-actions {
            display: flex;
            justify-content: flex-end;
            gap: 8px;
            margin-top: 8px;
        }

        /* 删除确认：点「删除」后在同一弹窗里换成这一行，不走原生 confirm */
        .mdpad-annot-confirm {
            display: none;
            align-items: center;
            justify-content: flex-end;
            gap: 8px;
            margin-top: 8px;
        }

        .mdpad-annot-confirm-label {
            margin-right: auto;
            font-size: 13px;
            color: #6a737d;
        }

        #mdpad-annot-popover .mdpad-annot-danger { color: #d13438; }
        #mdpad-annot-popover .mdpad-annot-primary {
            color: #fff;
            background: #0078d4;
            border-color: #0078d4;
        }
    </style>
    <script src="qrc:///qtwebchannel/qwebchannel.js"></script>
    <script>
        // 连接 JS→Python 桥
        new QWebChannel(qt.webChannelTransport, function (channel) {
            window.mdpadBridge = channel.objects.bridge;
        });
        // 拦截 mailto: 等外部协议链接：Chromium 会在导航管线前吞掉它们，
        // acceptNavigationRequest 收不到，这里阻止页面内导航并交给 Python 打开。
        document.addEventListener('click', function (e) {
            var el = e.target;
            while (el && el.tagName !== 'A') { el = el.parentElement; }
            if (!el) return;
            var href = el.getAttribute('href') || '';
            var m = href.match(/^([a-zA-Z][a-zA-Z0-9+.\\-]*):/);
            if (!m) return;  // 相对路径/锚点：正常走导航拦截
            var scheme = m[1].toLowerCase();
            if (scheme === 'http' || scheme === 'https' || scheme === 'file' ||
                scheme === 'data' || scheme === 'about') return;  // 交给 acceptNavigationRequest
            e.preventDefault();
            if (window.mdpadBridge) { window.mdpadBridge.openExternal(href); }
        });
        /*mdpad-render-math*/
        /*mdpad-render-mermaid*/

        // 查找命中高亮：把预览里所有命中包成 <mark>（当前命中蓝底），
        // 可选把当前命中滚进视野（默认居中，避开 floating 查找窗占的区域）。
        // 公式渲染结果（.katex）、流程图
        // （.mdpad-mermaid，源码即将被 SVG 换掉）与脚本/样式跳过，
        // 免得把 KaTeX/mermaid 的排版结构拆坏。
        var mdpadHighlightState = null;

        // 把命中块滚进视野：默认居中；给了 avoid（视口内的遮挡矩形
        // [left, top, width, height]，例如居中的查找窗）且命中与它水平重叠时，
        // 改为落在遮挡上方或下方的空档里，优先贴近命中当前所在的半区。
        function mdpadScrollBoxIntoView(box, avoid) {
            var vh = window.innerHeight || 0;
            var top = 0;
            var bottom = vh;
            var minFree = 72;  // 空档至少约三行正文，太窄就当没有
            if (avoid && avoid[2] > 0 && avoid[3] > 0) {
                var aTop = Math.max(0, Math.min(vh, avoid[1]));
                var aBottom = Math.max(0, Math.min(vh, avoid[1] + avoid[3]));
                var overlapsX = box.right > avoid[0] && box.left < avoid[0] + avoid[2];
                if (overlapsX && aBottom > aTop) {
                    var hitY = box.top + box.height / 2;
                    var topFree = aTop;
                    var bottomFree = vh - aBottom;
                    var useTop;
                    if (hitY <= aTop) {
                        useTop = true;
                    } else if (hitY >= aBottom) {
                        useTop = false;
                    } else {
                        // 正被挡住：选中心离命中更近的那一半
                        useTop = (hitY - aTop / 2) <= ((aBottom + vh) / 2 - hitY);
                    }
                    // 选中的空档太窄就换另一侧（两侧都窄则退回居中）
                    if (useTop && topFree < minFree && bottomFree > topFree) {
                        useTop = false;
                    } else if (!useTop && bottomFree < minFree && topFree > bottomFree) {
                        useTop = true;
                    }
                    top = useTop ? 0 : aBottom;
                    bottom = useTop ? aTop : vh;
                }
            }
            var target;
            if (bottom - top >= minFree) {
                target = window.scrollY + box.top + box.height / 2 - (top + bottom) / 2;
                if (box.height > bottom - top) {
                    // 命中块比空档还高：至少让它的上沿落在空档里
                    target = window.scrollY + box.top - top;
                }
            } else {
                target = window.scrollY + box.top - vh / 2 + box.height / 2;
            }
            mdpadScrollTo(Math.max(0, target));
        }

        function mdpadClearHighlight(root) {
            var marks = (root || document).querySelectorAll('mark.mdpad-find');
            for (var i = 0; i < marks.length; i++) {
                var mark = marks[i];
                var parent = mark.parentNode;
                if (!parent) { continue; }
                parent.replaceChild(document.createTextNode(mark.textContent), mark);
                parent.normalize();
            }
        }

        function mdpadHighlight(term, index, caseSensitive, scroll, avoid) {
            var root = document.getElementById('content');
            if (!root) { return; }
            mdpadClearHighlight(root);
            mdpadHighlightState = [term, index, caseSensitive, scroll];
            if (!term) { return; }
            var needle = caseSensitive ? term : term.toLowerCase();
            var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
                acceptNode: function (node) {
                    if (!node.data) { return NodeFilter.FILTER_REJECT; }
                    var p = node.parentNode;
                    while (p && p !== root) {
                        var name = p.nodeName.toLowerCase();
                        if (name === 'script' || name === 'style' || name === 'mark') {
                            return NodeFilter.FILTER_REJECT;
                        }
                        if (p.classList &&
                            (p.classList.contains('katex') ||
                             p.classList.contains('mdpad-mermaid'))) {
                            return NodeFilter.FILTER_REJECT;
                        }
                        p = p.parentNode;
                    }
                    return NodeFilter.FILTER_ACCEPT;
                }
            });
            var nodes = [];
            var node;
            while ((node = walker.nextNode())) { nodes.push(node); }
            var marks = [];
            for (var i = 0; i < nodes.length; i++) {
                var text = nodes[i].data;
                var hay = caseSensitive ? text : text.toLowerCase();
                var at = hay.indexOf(needle);
                if (at < 0) { continue; }
                var frag = document.createDocumentFragment();
                var cursor = 0;
                while (at >= 0) {
                    if (at > cursor) { frag.appendChild(document.createTextNode(text.slice(cursor, at))); }
                    var mark = document.createElement('mark');
                    mark.className = 'mdpad-find';
                    mark.textContent = text.slice(at, at + term.length);
                    frag.appendChild(mark);
                    marks.push(mark);
                    cursor = at + term.length;
                    at = hay.indexOf(needle, cursor);
                }
                if (cursor < text.length) { frag.appendChild(document.createTextNode(text.slice(cursor))); }
                nodes[i].parentNode.replaceChild(frag, nodes[i]);
            }
            if (!marks.length) { return; }
            var active = marks[Math.min(Math.max(index, 0), marks.length - 1)];
            active.className = 'mdpad-find mdpad-find-active';
            if (scroll) {
                mdpadScrollBoxIntoView(active.getBoundingClientRect(), avoid);
            }
        }

        // 内容重建（每次更新都是整块 innerHTML 替换）后重新包一遍，但不抢滚动位置
        function mdpadReapplyHighlight() {
            if (!mdpadHighlightState) { return; }
            mdpadHighlight(mdpadHighlightState[0], mdpadHighlightState[1],
                           mdpadHighlightState[2], false);
        }

        // 跟随光标滚动：把光标所在源码行对应的块钉在可见区底边。
        // 语义与 VIMD 一致——预览被推到最底下时才跟随；用户自己滚开（不在底部）即停跟，
        // 滚回底部（滚轮/End）自动恢复。标记（<!--mdpad-src:N-->）在内容里是注释节点，
        // 注释没有布局盒，位置靠它的兄弟节点量（见 mdpadMarkerY）。
        var mdpadFollowArmed = true;
        var mdpadSelfScroll = false;

        // 程序自己滚（跟随 / 更新内容后恢复位置）要先打标记，否则会被下面
        // 的 scroll 监听当成"用户滚开"而误停跟；标记用定时器清，避免没有滚动
        // 事件时把下一次真实滚动吞掉。
        function mdpadScrollTo(y) {
            mdpadSelfScroll = true;
            window.scrollTo(0, y);
            setTimeout(function () { mdpadSelfScroll = false; }, 120);
        }

        window.addEventListener('scroll', function () {
            if (mdpadSelfScroll) { return; }
            mdpadFollowArmed =
                (window.scrollY + window.innerHeight) >= (document.body.scrollHeight - 4);
        });

        function mdpadFollowCursor(line) {
            var root = document.getElementById('content');
            if (!root) { return; }
            if (!mdpadFollowArmed) { return; }
            var PREFIX = 'mdpad-src:';
            var walker = document.createTreeWalker(root, NodeFilter.SHOW_COMMENT, null);
            var y = null;
            var node;
            while ((node = walker.nextNode())) {
                var data = node.data || '';
                if (data.indexOf(PREFIX) !== 0) { continue; }
                var n = parseInt(data.slice(PREFIX.length), 10);
                if (isNaN(n) || n > line) { continue; }
                var marker = mdpadMarkerY(node);
                if (marker !== null) { y = marker; }
            }
            if (y === null) { return; }
            var viewH = window.innerHeight;
            if (y > window.scrollY + viewH - 40) {
                mdpadScrollTo(Math.max(0, y - viewH + 60));
            }
        }

        // 注释节点没有布局盒（Range 也量不到位置），靠它的下一个兄弟节点定位；
        // 没有下一个兄弟（块在文档末尾）时退到上一个兄弟的底边。
        function mdpadMarkerY(node) {
            var sib = node.nextSibling;
            while (sib && sib.nodeType === 3 && !sib.data.trim()) { sib = sib.nextSibling; }
            if (sib) {
                var range = document.createRange();
                range.setStartBefore(sib);
                range.setEndAfter(sib);
                var box = range.getBoundingClientRect();
                if (box.height || box.width) { return window.scrollY + box.top; }
                if (sib.nodeType === 1) {
                    var rect = sib.getBoundingClientRect();
                    if (rect.height || rect.width) { return window.scrollY + rect.top; }
                }
            }
            var prev = node.previousSibling;
            while (prev && prev.nodeType === 3 && !prev.data.trim()) { prev = prev.previousSibling; }
            if (prev && prev.nodeType === 1) {
                var prevRect = prev.getBoundingClientRect();
                if (prevRect.height || prevRect.width) { return window.scrollY + prevRect.bottom; }
            }
            return null;
        }

        // ---------- 划线笔记 ----------
        // 状态由 Python 侧持有；这里只负责：选区 → 锚点、DOM 重建后重放、页面内浮条/笔记框。
        // 页面里不要长期保存节点引用：每次内容更新都是整块 innerHTML 替换。
        var mdpadAnnotationState = [];
        var mdpadAnnotationToolbar = null;
        var mdpadAnnotationPopover = null;
        var mdpadPendingAnchors = null;
        var mdpadPendingRect = null;
        var mdpadPopoverId = null;

        function mdpadAnnotIsSkipped(node) {
            var p = node && (node.nodeType === 1 ? node : node.parentNode);
            while (p && p.id !== 'content') {
                var name = p.nodeName ? p.nodeName.toLowerCase() : '';
                // 公式/流程图内部不能划线；已划线的 mark 不再跳过——允许重叠，
                // 后划的会嵌套在旧 mark 里，点击时取最内层（较新的）那条。
                if (name === 'script' || name === 'style') { return true; }
                if (p.classList && (p.classList.contains('katex') ||
                                    p.classList.contains('mdpad-mermaid'))) { return true; }
                p = p.parentNode;
            }
            return false;
        }

        // 块表：顶层兄弟里的 <!--mdpad-src:N--> 开新块，块内所有文本节点按文档顺序拼成 text。
        // 文本里的 katex/mermaid 也计入（保证与 Range.toString 对齐），只标记 skip 不包裹。
        function mdpadAnnotBuildMap() {
            var content = document.getElementById('content');
            var map = {content: content, text: '', nodes: [], blocks: []};
            if (!content) { return map; }
            var pos = 0;
            var current = null;
            var children = content.childNodes;
            for (var i = 0; i < children.length; i++) {
                var child = children[i];
                if (child.nodeType === 8) {
                    var data = child.data || '';
                    if (data.indexOf('mdpad-src:') === 0) {
                        var line = parseInt(data.slice('mdpad-src:'.length), 10);
                        current = {line: isNaN(line) ? 0 : line, start: pos, end: pos};
                        map.blocks.push(current);
                        continue;
                    }
                }
                if (child.nodeType === 3) {
                    pos = mdpadAnnotAddText(map, child, pos);
                } else if (child.nodeType === 1) {
                    var walker = document.createTreeWalker(child, NodeFilter.SHOW_TEXT, null);
                    var node;
                    while ((node = walker.nextNode())) {
                        pos = mdpadAnnotAddText(map, node, pos);
                    }
                }
                if (current) { current.end = pos; }
            }
            return map;
        }

        function mdpadAnnotAddText(map, node, pos) {
            var text = node.data || '';
            if (text) {
                map.nodes.push({node: node, start: pos, end: pos + text.length,
                                skip: mdpadAnnotIsSkipped(node)});
                node.__mdpadStart = pos;
            }
            map.text += text;
            return pos + text.length;
        }

        function mdpadAnnotOffsetAt(map, container, offset) {
            if (container.nodeType === 3) {
                if (typeof container.__mdpadStart === 'number') {
                    return container.__mdpadStart + offset;
                }
                return null;
            }
            var range = document.createRange();
            try {
                range.setStart(map.content, 0);
                range.setEnd(container, offset);
            } catch (e) {
                return null;
            }
            return range.toString().length;
        }

        function mdpadAnnotIsSpaceCode(code) {
            return code === 32 || code === 9 || code === 10 || code === 13;
        }

        function mdpadAnnotAnchorKey(anchor) {
            return anchor.block_line + ':' + anchor.offset + ':' + (anchor.quote || '').length;
        }

        // 起终点完全相同的划线不允许再建一条（同 id 多块的选区按整个锚点集合比对）。
        function mdpadAnnotDuplicate(anchors) {
            if (!anchors || !anchors.length) { return false; }
            var wanted = {};
            var i;
            for (i = 0; i < anchors.length; i++) {
                var key = mdpadAnnotAnchorKey(anchors[i]);
                wanted[key] = (wanted[key] || 0) + 1;
            }
            var groups = {};
            for (i = 0; i < mdpadAnnotationState.length; i++) {
                var rec = mdpadAnnotationState[i];
                if (!groups[rec.id]) { groups[rec.id] = []; }
                groups[rec.id].push(rec);
            }
            for (var id in groups) {
                var records = groups[id];
                if (records.length !== anchors.length) { continue; }
                var have = {};
                var j;
                for (j = 0; j < records.length; j++) {
                    var haveKey = mdpadAnnotAnchorKey(records[j]);
                    have[haveKey] = (have[haveKey] || 0) + 1;
                }
                var same = true;
                var k;
                for (k in wanted) {
                    if ((have[k] || 0) !== wanted[k]) { same = false; break; }
                }
                if (same) {
                    for (k in have) {
                        if ((wanted[k] || 0) !== have[k]) { same = false; break; }
                    }
                }
                if (same) { return true; }
            }
            return false;
        }

        function mdpadAnnotCapture() {
            var sel = window.getSelection();
            if (!sel || sel.rangeCount === 0 || sel.isCollapsed) { return null; }
            var range = sel.getRangeAt(0);
            var map = mdpadAnnotBuildMap();
            var content = map.content;
            if (!content || !content.contains(range.startContainer) ||
                !content.contains(range.endContainer)) { return null; }
            if (mdpadAnnotIsSkipped(range.startContainer) ||
                mdpadAnnotIsSkipped(range.endContainer)) { return null; }
            var globalStart = mdpadAnnotOffsetAt(map, range.startContainer, range.startOffset);
            var globalEnd = mdpadAnnotOffsetAt(map, range.endContainer, range.endOffset);
            if (globalStart === null || globalEnd === null || globalEnd <= globalStart) { return null; }
            // 去掉选区两端的空白：跨块选择常把块间换行也带进来，标到空行上没有意义
            while (globalStart < globalEnd &&
                   mdpadAnnotIsSpaceCode(map.text.charCodeAt(globalStart))) {
                globalStart++;
            }
            while (globalEnd > globalStart &&
                   mdpadAnnotIsSpaceCode(map.text.charCodeAt(globalEnd - 1))) {
                globalEnd--;
            }
            if (globalEnd <= globalStart) { return null; }
            var anchors = [];
            for (var i = 0; i < map.blocks.length; i++) {
                var block = map.blocks[i];
                var start = Math.max(globalStart, block.start);
                var end = Math.min(globalEnd, block.end);
                while (start < end && mdpadAnnotIsSpaceCode(map.text.charCodeAt(start))) { start++; }
                while (end > start && mdpadAnnotIsSpaceCode(map.text.charCodeAt(end - 1))) { end--; }
                if (end <= start) { continue; }
                var quote = map.text.slice(start, end);
                if (!quote.trim()) { continue; }
                anchors.push({
                    block_line: block.line,
                    offset: start - block.start,
                    quote: quote,
                    prefix: map.text.slice(Math.max(block.start, start - 24), start),
                    suffix: map.text.slice(end, Math.min(block.end, end + 24))
                });
            }
            if (!anchors.length) { return null; }
            if (mdpadAnnotDuplicate(anchors)) { return null; }
            return {anchors: anchors, rect: range.getBoundingClientRect()};
        }

        function mdpadAnnotPick(text, ann) {
            var quote = ann.quote || '';
            if (!quote) { return -1; }
            var expected = typeof ann.offset === 'number' ? ann.offset : 0;
            var prefix = ann.prefix || '';
            var suffix = ann.suffix || '';
            var best = -1;
            var bestScore = -1e9;
            var at = text.indexOf(quote);
            while (at >= 0) {
                var score = 0;
                if (prefix && text.slice(Math.max(0, at - prefix.length), at) === prefix) { score += 2; }
                if (suffix && text.slice(at + quote.length, at + quote.length + suffix.length) === suffix) { score += 2; }
                score -= Math.min(1, Math.abs(at - expected) / Math.max(1, text.length));
                if (score > bestScore) { bestScore = score; best = at; }
                at = text.indexOf(quote, at + 1);
            }
            return best;
        }

        function mdpadAnnotLocate(map, ann) {
            var ordered = [];
            var i;
            for (i = 0; i < map.blocks.length; i++) {
                if (map.blocks[i].line === ann.block_line) { ordered.push(map.blocks[i]); }
            }
            for (i = 0; i < map.blocks.length; i++) {
                if (map.blocks[i].line !== ann.block_line) { ordered.push(map.blocks[i]); }
            }
            for (i = 0; i < ordered.length; i++) {
                var block = ordered[i];
                var at = mdpadAnnotPick(map.text.slice(block.start, block.end), ann);
                if (at >= 0) {
                    var start = block.start + at;
                    return {start: start, end: start + ann.quote.length};
                }
            }
            return null;
        }

        function mdpadAnnotWrap(map, start, end, ann) {
            var segments = [];
            var i;
            for (i = 0; i < map.nodes.length; i++) {
                var info = map.nodes[i];
                var from = Math.max(start, info.start);
                var to = Math.min(end, info.end);
                if (to <= from || info.skip) { continue; }
                segments.push({node: info.node, start: from - info.start, end: to - info.start});
            }
            for (i = segments.length - 1; i >= 0; i--) {
                var seg = segments[i];
                if (!seg.node.parentNode) { continue; }
                var range = document.createRange();
                range.setStart(seg.node, seg.start);
                range.setEnd(seg.node, seg.end);
                var mark = document.createElement('mark');
                mark.className = 'mdpad-annot mdpad-annot-' + (ann.color || 'yellow');
                mark.setAttribute('data-annot-id', ann.id || '');
                if (ann.note) { mark.title = ann.note; }
                try {
                    range.surroundContents(mark);
                } catch (e) {
                    // 跨元素/节点已被别的标注切开：跳过这一段
                }
            }
            return segments.length > 0;
        }

        function mdpadAnnotClear() {
            var marks = document.querySelectorAll('mark.mdpad-annot');
            for (var i = marks.length - 1; i >= 0; i--) {
                var mark = marks[i];
                var parent = mark.parentNode;
                if (!parent) { continue; }
                while (mark.firstChild) { parent.insertBefore(mark.firstChild, mark); }
                parent.removeChild(mark);
                parent.normalize();
            }
        }

        // 每条标注都对着重建的 map 定位：上一条包裹后文本节点会变，旧 map 不能再用。
        function mdpadRenderAnnotations(list) {
            mdpadAnnotationState = list || [];
            mdpadAnnotClear();
            var applied = 0;
            for (var i = 0; i < mdpadAnnotationState.length; i++) {
                var ann = mdpadAnnotationState[i];
                if (!ann || !ann.quote) { continue; }
                var map = mdpadAnnotBuildMap();
                var loc = mdpadAnnotLocate(map, ann);
                if (loc && mdpadAnnotWrap(map, loc.start, loc.end, ann)) { applied++; }
            }
            return applied;
        }

        function mdpadAnnotNewId() {
            return 'a' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
        }

        // 查找定位到某条划线笔记：只给被划住的那一小块加焦点样式（笔记正文不在页面里），
        // 可选把它滚进视野中间。同一 id 跨块的多段一起进焦点态。
        function mdpadFocusAnnotation(id, scroll, avoid) {
            mdpadClearAnnotationFocus();
            var marks = document.querySelectorAll('mark.mdpad-annot');
            var hit = [];
            var i;
            for (i = 0; i < marks.length; i++) {
                if (marks[i].getAttribute('data-annot-id') === id) { hit.push(marks[i]); }
            }
            if (!hit.length) { return JSON.stringify({applied: 0}); }
            for (i = 0; i < hit.length; i++) { hit[i].classList.add('mdpad-annot-focus'); }
            if (scroll) {
                mdpadScrollBoxIntoView(hit[0].getBoundingClientRect(), avoid);
            }
            return JSON.stringify({applied: hit.length, text: hit[0].textContent});
        }

        function mdpadClearAnnotationFocus() {
            var old = document.querySelectorAll('mark.mdpad-annot-focus');
            for (var i = 0; i < old.length; i++) { old[i].classList.remove('mdpad-annot-focus'); }
        }


        function mdpadEnsureToolbar() {
            if (mdpadAnnotationToolbar) { return mdpadAnnotationToolbar; }
            var bar = document.createElement('div');
            bar.id = 'mdpad-annot-toolbar';
            var colors = ['yellow', 'green', 'blue'];
            for (var i = 0; i < colors.length; i++) {
                var swatch = document.createElement('button');
                swatch.type = 'button';
                swatch.className = 'mdpad-annot-swatch mdpad-annot-swatch-' + colors[i];
                swatch.title = '划线';
                swatch.setAttribute('data-color', colors[i]);
                bar.appendChild(swatch);
            }
            var note = document.createElement('button');
            note.type = 'button';
            note.className = 'mdpad-annot-note-btn';
            note.textContent = '笔记';
            note.setAttribute('data-action', 'note');
            bar.appendChild(note);
            bar.addEventListener('mousedown', function (e) {
                e.preventDefault();
                e.stopPropagation();
            });
            bar.addEventListener('click', function (e) {
                e.preventDefault();
                e.stopPropagation();
                var color = e.target.getAttribute('data-color');
                if (color) { mdpadAnnotCommit(color, false); return; }
                if (e.target.getAttribute('data-action') === 'note') {
                    mdpadAnnotCommit('yellow', true);
                }
            });
            bar.style.display = 'none';
            document.body.appendChild(bar);
            mdpadAnnotationToolbar = bar;
            return bar;
        }

        function mdpadShowToolbar(rect) {
            var bar = mdpadEnsureToolbar();
            bar.style.display = 'flex';
            var width = bar.offsetWidth || 120;
            var height = bar.offsetHeight || 32;
            var left = rect.left + rect.width / 2 - width / 2;
            left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
            var top = rect.bottom + 8;
            if (top + height > window.innerHeight - 8) {
                top = Math.max(8, rect.top - height - 8);
            }
            bar.style.left = left + 'px';
            bar.style.top = top + 'px';
        }

        function mdpadHideToolbar() {
            if (mdpadAnnotationToolbar) { mdpadAnnotationToolbar.style.display = 'none'; }
            mdpadPendingAnchors = null;
            mdpadPendingRect = null;
        }

        function mdpadAnnotCommit(color, withNote) {
            if (!mdpadPendingAnchors || !mdpadPendingAnchors.length) { return; }
            var anchors = mdpadPendingAnchors;
            var rect = mdpadPendingRect;
            var id = mdpadAnnotNewId();
            if (window.mdpadBridge && window.mdpadBridge.addAnnotations) {
                window.mdpadBridge.addAnnotations(JSON.stringify({
                    id: id, color: color, note: '', annotations: anchors
                }));
            }
            for (var i = 0; i < anchors.length; i++) {
                mdpadAnnotationState.push({
                    id: id,
                    block_line: anchors[i].block_line,
                    offset: anchors[i].offset,
                    quote: anchors[i].quote,
                    prefix: anchors[i].prefix,
                    suffix: anchors[i].suffix,
                    color: color,
                    note: ''
                });
            }
            mdpadRenderAnnotations(mdpadAnnotationState);
            var sel = window.getSelection();
            if (sel) { sel.removeAllRanges(); }
            mdpadHideToolbar();
            if (withNote) { mdpadAnnotOpenPopover(id, rect); }
        }

        function mdpadEnsurePopover() {
            if (mdpadAnnotationPopover) { return mdpadAnnotationPopover; }
            var box = document.createElement('div');
            box.id = 'mdpad-annot-popover';
            var colors = document.createElement('div');
            colors.className = 'mdpad-annot-popover-colors';
            var names = ['yellow', 'green', 'blue'];
            for (var i = 0; i < names.length; i++) {
                var dot = document.createElement('button');
                dot.type = 'button';
                dot.className = 'mdpad-annot-swatch mdpad-annot-swatch-' + names[i];
                dot.setAttribute('data-color', names[i]);
                colors.appendChild(dot);
            }
            var input = document.createElement('textarea');
            input.className = 'mdpad-annot-text';
            input.placeholder = '写点笔记…';
            var actions = document.createElement('div');
            actions.className = 'mdpad-annot-popover-actions';
            var del = document.createElement('button');
            del.type = 'button';
            del.className = 'mdpad-annot-danger';
            del.textContent = '删除';
            del.setAttribute('data-action', 'delete');
            var done = document.createElement('button');
            done.type = 'button';
            done.className = 'mdpad-annot-primary';
            done.textContent = '完成';
            done.setAttribute('data-action', 'close');
            actions.appendChild(del);
            actions.appendChild(done);
            var confirm = document.createElement('div');
            confirm.className = 'mdpad-annot-confirm';
            var ask = document.createElement('span');
            ask.className = 'mdpad-annot-confirm-label';
            ask.textContent = '删除这条划线笔记？';
            var confirmDel = document.createElement('button');
            confirmDel.type = 'button';
            confirmDel.className = 'mdpad-annot-danger';
            confirmDel.textContent = '删除';
            confirmDel.setAttribute('data-action', 'confirm-delete');
            var confirmCancel = document.createElement('button');
            confirmCancel.type = 'button';
            confirmCancel.textContent = '取消';
            confirmCancel.setAttribute('data-action', 'cancel-delete');
            confirm.appendChild(ask);
            confirm.appendChild(confirmDel);
            confirm.appendChild(confirmCancel);
            box.appendChild(colors);
            box.appendChild(input);
            box.appendChild(actions);
            box.appendChild(confirm);
            box.addEventListener('mousedown', function (e) {
                // 色点/按钮不要抢焦点：QtWebEngine 会给聚焦的按钮画一圈橙色方框
                if (e.target && e.target.tagName === 'BUTTON') { e.preventDefault(); }
                e.stopPropagation();
            });
            box.addEventListener('click', function (e) {
                var color = e.target.getAttribute && e.target.getAttribute('data-color');
                if (color && mdpadPopoverId) {
                    mdpadAnnotCancelDelete();
                    mdpadAnnotSetColor(mdpadPopoverId, color);
                    return;
                }
                var action = e.target.getAttribute && e.target.getAttribute('data-action');
                if (action === 'delete') { mdpadAnnotAskDelete(); return; }
                if (action === 'confirm-delete') { mdpadAnnotDelete(mdpadPopoverId); return; }
                if (action === 'cancel-delete') { mdpadAnnotCancelDelete(); return; }
                if (action === 'close') { mdpadAnnotClosePopover(); }
            });
            input.addEventListener('focus', function () {
                if (window.mdpadBridge && window.mdpadBridge.setNoteEditing) {
                    window.mdpadBridge.setNoteEditing(true);
                }
            });
            input.addEventListener('input', function () {
                mdpadAnnotFitNote(input);
                mdpadAnnotKeepPopoverInView(box);
                if (mdpadPopoverId) { mdpadAnnotSetNote(mdpadPopoverId, input.value); }
            });
            box.addEventListener('keydown', function (e) {
                if (e.key !== 'Escape') { return; }
                e.preventDefault();
                e.stopPropagation();
                // Esc 先取消删除确认，再按一次才关弹窗
                if (mdpadAnnotConfirmVisible()) { mdpadAnnotCancelDelete(); }
                else { mdpadAnnotClosePopover(); }
            });
            box.style.display = 'none';
            document.body.appendChild(box);
            mdpadAnnotationPopover = box;
            return box;
        }

        function mdpadAnnotRecord(id) {
            for (var i = 0; i < mdpadAnnotationState.length; i++) {
                if (mdpadAnnotationState[i].id === id) { return mdpadAnnotationState[i]; }
            }
            return null;
        }

        function mdpadAnnotFirstMark(id) {
            var marks = document.querySelectorAll('mark.mdpad-annot');
            for (var i = 0; i < marks.length; i++) {
                if (marks[i].getAttribute('data-annot-id') === id) { return marks[i]; }
            }
            return null;
        }

        // 笔记框高度跟着内容长，最多到窗口的四成；超出后才出现细滚动条
        function mdpadAnnotFitNote(input) {
            if (!input) { return; }
            input.style.height = 'auto';
            var limit = Math.max(88, Math.min(window.innerHeight * 0.4, window.innerHeight - 180));
            var wanted = Math.min(Math.max(input.scrollHeight + 2, 88), limit);
            input.style.height = wanted + 'px';
        }

        function mdpadAnnotKeepPopoverInView(box) {
            var rect = box.getBoundingClientRect();
            if (rect.bottom > window.innerHeight - 8) {
                box.style.top = Math.max(8, window.innerHeight - rect.height - 8) + 'px';
            }
        }

        function mdpadAnnotConfirmVisible() {
            if (!mdpadAnnotationPopover) { return false; }
            var confirm = mdpadAnnotationPopover.querySelector('.mdpad-annot-confirm');
            return !!confirm && getComputedStyle(confirm).display !== 'none';
        }

        function mdpadAnnotAskDelete() {
            if (!mdpadAnnotationPopover || !mdpadPopoverId) { return; }
            var actions = mdpadAnnotationPopover.querySelector('.mdpad-annot-popover-actions');
            var confirm = mdpadAnnotationPopover.querySelector('.mdpad-annot-confirm');
            if (actions) { actions.style.display = 'none'; }
            if (confirm) { confirm.style.display = 'flex'; }
        }

        function mdpadAnnotCancelDelete() {
            if (!mdpadAnnotationPopover) { return; }
            var actions = mdpadAnnotationPopover.querySelector('.mdpad-annot-popover-actions');
            var confirm = mdpadAnnotationPopover.querySelector('.mdpad-annot-confirm');
            if (actions) { actions.style.display = 'flex'; }
            if (confirm) { confirm.style.display = 'none'; }
        }

        function mdpadAnnotOpenPopover(id, fallbackRect) {
            var record = mdpadAnnotRecord(id);
            if (!record) { return; }
            var box = mdpadEnsurePopover();
            var input = box.querySelector('.mdpad-annot-text');
            mdpadPopoverId = id;
            input.value = record.note || '';
            mdpadAnnotMarkColors(id, record.color || 'yellow');
            box.style.display = 'block';
            mdpadAnnotCancelDelete();
            mdpadAnnotFitNote(input);
            var rect = fallbackRect;
            var mark = mdpadAnnotFirstMark(id);
            if (mark) { rect = mark.getBoundingClientRect(); }
            if (!rect) { rect = {left: 20, right: 20, top: 20, bottom: 20, width: 0, height: 0}; }
            var width = box.offsetWidth || 280;
            var height = box.offsetHeight || 180;
            var left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
            var top = rect.bottom + 8;
            if (top + height > window.innerHeight - 8) {
                top = Math.max(8, rect.top - height - 8);
            }
            box.style.left = left + 'px';
            box.style.top = top + 'px';
            input.focus();
            // 页面/窗口失焦时 focus 事件不一定到，这里显式通知一次：笔记框开着就禁用主窗口快捷键
            if (window.mdpadBridge && window.mdpadBridge.setNoteEditing) {
                window.mdpadBridge.setNoteEditing(true);
            }
        }

        function mdpadAnnotClosePopover() {
            if (!mdpadAnnotationPopover) { return; }
            mdpadAnnotCancelDelete();
            mdpadAnnotationPopover.style.display = 'none';
            mdpadPopoverId = null;
            if (window.mdpadBridge && window.mdpadBridge.setNoteEditing) {
                window.mdpadBridge.setNoteEditing(false);
            }
        }

        function mdpadAnnotSetNote(id, note) {
            var changed = false;
            for (var i = 0; i < mdpadAnnotationState.length; i++) {
                if (mdpadAnnotationState[i].id === id) {
                    mdpadAnnotationState[i].note = note;
                    changed = true;
                }
            }
            var marks = document.querySelectorAll('mark.mdpad-annot');
            for (var j = 0; j < marks.length; j++) {
                if (marks[j].getAttribute('data-annot-id') === id) {
                    if (note) { marks[j].title = note; }
                    else { marks[j].removeAttribute('title'); }
                }
            }
            if (changed && window.mdpadBridge && window.mdpadBridge.updateAnnotation) {
                window.mdpadBridge.updateAnnotation(id, note);
            }
        }

        function mdpadAnnotMarkColors(id, color) {
            var marks = document.querySelectorAll('mark.mdpad-annot');
            for (var i = 0; i < marks.length; i++) {
                if (marks[i].getAttribute('data-annot-id') === id) {
                    // 改色时保留查找给的焦点态（className 整体赋值会把它抹掉）
                    var focused = marks[i].classList.contains('mdpad-annot-focus');
                    marks[i].className = 'mdpad-annot mdpad-annot-' + color;
                    if (focused) { marks[i].classList.add('mdpad-annot-focus'); }
                }
            }
        }

        function mdpadAnnotSetColor(id, color) {
            for (var i = 0; i < mdpadAnnotationState.length; i++) {
                if (mdpadAnnotationState[i].id === id) { mdpadAnnotationState[i].color = color; }
            }
            mdpadAnnotMarkColors(id, color);
            if (window.mdpadBridge && window.mdpadBridge.setAnnotationColor) {
                window.mdpadBridge.setAnnotationColor(id, color);
            }
        }

        function mdpadAnnotDelete(id) {
            if (!id) { return; }
            var kept = [];
            for (var i = 0; i < mdpadAnnotationState.length; i++) {
                if (mdpadAnnotationState[i].id !== id) { kept.push(mdpadAnnotationState[i]); }
            }
            mdpadAnnotationState = kept;
            mdpadAnnotClosePopover();
            mdpadRenderAnnotations(mdpadAnnotationState);
            if (window.mdpadBridge && window.mdpadBridge.deleteAnnotation) {
                window.mdpadBridge.deleteAnnotation(id);
            }
        }

        document.addEventListener('mouseup', function (e) {
            if (mdpadAnnotationPopover && mdpadAnnotationPopover.contains(e.target)) { return; }
            if (mdpadAnnotationToolbar && mdpadAnnotationToolbar.contains(e.target)) { return; }
            if (e.button !== 0) { return; }
            setTimeout(function () {
                var captured = mdpadAnnotCapture();
                if (!captured) { mdpadHideToolbar(); return; }
                // 拖选可能从已有笔记框上开始：先收起旧框，别让它盖住选色浮条
                mdpadAnnotClosePopover();
                mdpadPendingAnchors = captured.anchors;
                mdpadPendingRect = captured.rect;
                mdpadShowToolbar(captured.rect);
            }, 0);
        });

        document.addEventListener('click', function (e) {
            var sel = window.getSelection();
            var hasSelection = !!(sel && sel.rangeCount > 0 && !sel.isCollapsed);
            var node = e.target;
            while (node && node !== document) {
                if (node.nodeType === 1 && node.tagName &&
                    node.tagName.toLowerCase() === 'mark' && node.classList &&
                    node.classList.contains('mdpad-annot')) {
                    // 拖选结束时浏览器还会在同一个 mark 上补一个 click；
                    // 有非折叠选区就说明用户是在选新范围，不能当成“点开旧笔记”。
                    if (hasSelection) { return; }
                    e.preventDefault();
                    e.stopPropagation();
                    mdpadAnnotOpenPopover(node.getAttribute('data-annot-id'), null);
                    return;
                }
                node = node.parentNode;
            }
            if (mdpadAnnotationPopover && mdpadAnnotationPopover.style.display !== 'none' &&
                !mdpadAnnotationPopover.contains(e.target)) {
                mdpadAnnotClosePopover();
            }
        });

        // 只跟页面自身的滚动：不能捕获笔记框/输入框内部的 scroll（会把笔记框关掉）
        window.addEventListener('scroll', function () {
            mdpadHideToolbar();
            mdpadAnnotClosePopover();
        });

        // 点到预览外面（工具栏/编辑器）时页面会失焦：收起浮层并恢复快捷键
        window.addEventListener('blur', function () {
            mdpadHideToolbar();
            mdpadAnnotClosePopover();
        });

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { mdpadHideToolbar(); }
        });
    </script>
</head>
<body>
    <div id="content"></div>
</body>
</html>
"""

# KaTeX 资产：以 file:// URI 直接引用（预览页的 base_url 是本地目录，
# LocalContentCanAccessFileUrls 已开）。资产缺失时公式退回原文显示。
if KATEX_CSS.is_file() and KATEX_JS.is_file():
    _KATEX_HEAD_HTML = (
        f'    <link rel="stylesheet" href="{KATEX_CSS.as_uri()}">\n'
        f'    <script src="{KATEX_JS.as_uri()}"></script>\n'
    )
else:  # pragma: no cover - 随仓库分发，缺失只可能是打包漏了资产
    _KATEX_HEAD_HTML = '    <!-- KaTeX 资产缺失：公式按原文显示 -->\n'

BASE_HTML = BASE_HTML.replace('    <!--mdpad-katex-head-->', _KATEX_HEAD_HTML)
BASE_HTML = BASE_HTML.replace('        /*mdpad-render-math*/', render_function_js())
# 流程图脚本走懒加载：只有真的画图时才去拉 2.8MB 的 mermaid.min.js
BASE_HTML = BASE_HTML.replace(
    '        /*mdpad-render-mermaid*/',
    mermaid_render_function_js(MERMAID_JS.as_uri() if MERMAID_JS.is_file() else None),
)


class _ExternalLinkBridge(QObject):
    """JS→Python 桥：外部协议链接 + 划线笔记的增删改。

    页面里的名字固定是 ``bridge``（``window.mdpadBridge``）；槽名必须与 JS 调用一致。
    """

    def __init__(self, preview, parent=None):
        super().__init__(parent)
        self._preview = preview

    @pyqtSlot(str)
    def openExternal(self, url):
        webbrowser.open(url)

    @pyqtSlot(str)
    def addAnnotations(self, payload):
        self._preview.add_annotations_from_preview(payload)

    @pyqtSlot(str, str)
    def updateAnnotation(self, annotation_id, note):
        self._preview.update_annotation_note(annotation_id, note)

    @pyqtSlot(str, str)
    def setAnnotationColor(self, annotation_id, color):
        self._preview.set_annotation_color(annotation_id, color)

    @pyqtSlot(str)
    def deleteAnnotation(self, annotation_id):
        self._preview.delete_annotation(annotation_id)

    @pyqtSlot(bool)
    def setNoteEditing(self, editing):
        self._preview.noteEditingChanged.emit(bool(editing))


class PreviewWebEnginePage(QWebEnginePage):
    """自定义 WebEnginePage：拦截预览中的链接跳转。

    本地文件链接 → 系统默认程序打开；
    网址链接 → 默认浏览器打开（不会在预览框内导航）；
    锚点与预览自身内容 → 页面内放行。
    """

    def acceptNavigationRequest(self, url, _type, is_main_frame):
        url_str = url.toString()
        action = classify_navigation_url(url_str, self.url().toString())
        if action in ("preview", "anchor"):
            return True
        if action == "file":
            path = local_path_from_navigation(url_str)
            if path:
                try:
                    os.startfile(path)
                except OSError as e:
                    preview = self.parent()
                    editor = getattr(preview, '_parent', None)
                    if editor is not None and hasattr(editor, 'status_bar'):
                        editor.status_bar.showMessage(f"无法打开文件: {path} — {e}", 5000)
            return False
        # 网址及其他链接：交给系统默认浏览器
        webbrowser.open(url_str)
        return False


class MarkdownPreview(QWebEngineView):
    """Markdown 预览组件"""

    # 标注增删改后通知主窗口落盘（侧车 JSON）；笔记输入可能每键一次，由主窗口合并。
    annotationsChanged = pyqtSignal(list)
    # 页面里的笔记框获得/失去焦点：主窗口据此禁用 QShortcut（窗口级快捷键会穿透）。
    noteEditingChanged = pyqtSignal(bool)
    # 内容重建后实际重放成功的条数（总数），用于提示失效标注。
    annotationsApplied = pyqtSignal(int, int)
    # 查找定位某条划线笔记的结果（id, 页面里命中的 mark 段数）；0 = 原文已改、定位不到。
    annotationFocused = pyqtSignal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        # 设置自定义页面来拦截外部链接
        self.setPage(PreviewWebEnginePage(self))
        # JS→Python 桥：处理 mailto: 等外部协议链接（Chromium 在导航前拦截，acceptNavigationRequest 收不到）
        self._bridge = _ExternalLinkBridge(self, self)
        self._channel = QWebChannel(self.page())
        self._channel.registerObject("bridge", self._bridge)
        self.page().setWebChannel(self._channel)
        # 允许预览页加载本地图片（file:///...）和远程图片（http/https）
        settings = self.page().settings()
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        # 初始化时加载一个基本的HTML框架，包含样式
        self._is_initialized = False
        self._pending_update = None
        self._current_markdown = ""
        self._base_dir = None  # 当前预览的相对路径基准目录（当前 Markdown 文件所在目录）
        self._base_html = BASE_HTML
        # 查找命中高亮状态：内容重建后据此重包（term, index, case_sensitive）
        self._highlight_state = None
        # 划线笔记：锚点列表由主窗口从 sidecar 载入，之后每次内容重建都重放
        self._annotations = []
        # 查找定位到的划线笔记 id：内容重建后要重新加回焦点样式（不抢滚动）
        self._focus_annotation_id = ""

        # 连接加载完成信号
        self.loadFinished.connect(self._on_load_finished)
        self._scroll_position = 0

    def _on_load_finished(self, ok):
        """页面加载完成后，恢复滚动位置并处理待更新"""
        if ok:
            # 标记为已初始化
            self._is_initialized = True

            # 恢复滚动位置
            if self._scroll_position > 0:
                self.page().runJavaScript(f"mdpadScrollTo(0, {self._scroll_position});")

            # 如果有待更新的内容，现在更新（内部会重放标注）
            if self._pending_update is not None:
                self._update_content_with_js(self._pending_update)
                self._pending_update = None
            else:
                self._apply_annotations()
            if self._highlight_state:
                self.page().runJavaScript("mdpadReapplyHighlight();")

    def _save_scroll_position(self, position):
        """JavaScript回调函数，用于保存滚动位置"""
        if position is not None:
            self._scroll_position = position

    # ---------- 划线笔记 ----------

    def annotations(self):
        """当前标注（含笔记/颜色），供主窗口写 sidecar。"""
        return [dict(item) for item in self._annotations]

    def set_annotations(self, records):
        """载入一份标注；页面就绪时立即重放，未就绪则等 loadFinished。"""
        self._annotations = [dict(item) for item in (records or [])]
        self._apply_annotations()

    def _apply_annotations(self):
        """把 Python 侧标注交给页面重放；返回实际定位成功的条数。"""
        if not self._is_initialized:
            return
        payload = json.dumps(self._annotations, ensure_ascii=False)
        self.page().runJavaScript(
            f"mdpadRenderAnnotations({payload});", self._on_annotations_applied
        )

    def _on_annotations_applied(self, applied):
        if applied is None:
            return
        self.annotationsApplied.emit(int(applied), len(self._annotations))
        # 查找定位的那条要跟着重建后的 DOM 重新加焦点（不抢滚动）
        if self._focus_annotation_id:
            self._run_annotation_focus(False, False)

    # ---------- 查找定位到划线笔记 ----------

    def focus_annotation(self, annotation_id, scroll=True, avoid=None):
        """把某条划线笔记的划线区域滚进视野并加焦点样式（笔记正文不在页面里）。

        只记 id：内容重建后（_on_annotations_applied）会自动重新加回来。
        avoid 传挡住预览的浮动窗口（如查找与替换窗）：滚动时避开它占的区域。
        """
        self._focus_annotation_id = annotation_id or ""
        self._run_annotation_focus(bool(scroll), True, avoid)

    def clear_annotation_focus(self):
        """去掉焦点样式（关闭查找窗、切换查找范围时调用）。"""
        self._focus_annotation_id = ""
        if self._is_initialized:
            self.page().runJavaScript("mdpadClearAnnotationFocus();")

    def _run_annotation_focus(self, scroll, report, avoid=None):
        if not self._is_initialized or not self._focus_annotation_id:
            return
        avoid_rect = self._occlusion_rect(avoid) if scroll else None
        payload = json.dumps([self._focus_annotation_id, bool(scroll), avoid_rect])
        annotation_id = self._focus_annotation_id

        def done(result):
            applied = 0
            try:
                applied = int(json.loads(result or "{}").get("applied") or 0)
            except (TypeError, ValueError, AttributeError):
                applied = 0
            if report:
                self.annotationFocused.emit(annotation_id, applied)

        self.page().runJavaScript(f"mdpadFocusAnnotation.apply(null, {payload});", done)

    def add_annotations_from_preview(self, payload):
        """页面里新建划线：一个 id 可含多个锚点（选区跨块时每块一条记录）。"""
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        ident = str(data.get("id") or "")
        anchors = data.get("annotations")
        if not ident or not isinstance(anchors, list):
            return
        color = data.get("color")
        if color not in annotations.COLORS:
            color = annotations.DEFAULT_COLOR
        note = data.get("note") if isinstance(data.get("note"), str) else ""
        created = time.time()
        records = annotations.normalize([
            dict(anchor, id=ident, color=color, note=note, created=created)
            for anchor in anchors if isinstance(anchor, dict)
        ])
        if not records:
            return
        self._annotations.extend(records)
        self.annotationsChanged.emit(self.annotations())

    def update_annotation_note(self, annotation_id, note):
        changed = False
        for record in self._annotations:
            if record.get("id") == annotation_id:
                record["note"] = note
                changed = True
        if changed:
            self.annotationsChanged.emit(self.annotations())

    def set_annotation_color(self, annotation_id, color):
        if color not in annotations.COLORS:
            return
        changed = False
        for record in self._annotations:
            if record.get("id") == annotation_id:
                record["color"] = color
                changed = True
        if changed:
            self.annotationsChanged.emit(self.annotations())

    def delete_annotation(self, annotation_id):
        kept = [r for r in self._annotations if r.get("id") != annotation_id]
        if len(kept) == len(self._annotations):
            return
        self._annotations = kept
        self.annotationsChanged.emit(self.annotations())

    def _update_content_with_js(self, html_content):
        """通过JavaScript更新内容，而不是重新加载整个页面"""
        # 先保存当前滚动位置
        self.page().runJavaScript("window.scrollY;", self._save_scroll_position)

        # 安全地转义HTML内容中的特殊字符
        escaped_content = json.dumps(html_content)

        # 通过JavaScript更新内容
        js_code = f"""
        (function() {{
            try {{
                // 内容整块换掉前先收起笔记框：它按旧 DOM 定位，已经没有意义
                mdpadAnnotClosePopover();
                var contentDiv = document.getElementById('content');
                if (contentDiv) {{
                    // 先获取当前的滚动位置
                    var scrollTop = window.scrollY;

                    // 更新内容
                    contentDiv.innerHTML = {escaped_content};

                    // 渲染数学公式（KaTeX）
                    if (window.mdpadRenderMath) {{ window.mdpadRenderMath(contentDiv); }}

                    // 恢复滚动位置（走 mdpadScrollTo：自己滚的，不该被当成用户滚开）
                    mdpadScrollTo(scrollTop);

                    // 渲染流程图（mermaid 是异步的）：SVG 高度出来后再把滚动位置钉回原处
                    var mdpadMermaidDone = window.mdpadRenderMermaid
                        ? window.mdpadRenderMermaid(contentDiv) : null;
                    if (mdpadMermaidDone && mdpadMermaidDone.then) {{
                        mdpadMermaidDone.then(
                            function () {{ mdpadScrollTo(scrollTop); }},
                            function () {{ mdpadScrollTo(scrollTop); }});
                    }}
                }}
            }} catch (e) {{
                console.error('更新内容时出错:', e);
            }}
        }})();
        """

        self.page().runJavaScript(js_code)
        if self._highlight_state:
            # 内容整块重建后 <mark> 也没了，重包一遍（不抢滚动位置）
            self.page().runJavaScript("mdpadReapplyHighlight();")
        # 划线同理：DOM 是新的一批，按锚点重新定位并包裹
        self._apply_annotations()

    def _occlusion_rect(self, widget):
        """把挡住预览的浮动窗口换算成视口内的 CSS 像素矩形。

        QtWebEngine 未设 zoomFactor，Qt 逻辑像素与页面 CSS 像素 1:1，直接相减即可。
        返回 [left, top, width, height]；窗口不可见或与预览不重叠返回 None。
        """
        if widget is None or not widget.isVisible():
            return None
        view = QRect(self.mapToGlobal(QPoint(0, 0)), self.size())
        rect = widget.frameGeometry().intersected(view)
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        return [rect.x() - view.x(), rect.y() - view.y(), rect.width(), rect.height()]

    def highlight(self, term, index=0, case_sensitive=False, scroll=True, avoid=None):
        """在预览里高亮所有命中，当前命中（index，0 起）蓝底，可选滚进视野。

        term 为空即清除高亮。高亮会在预览内容重建后自动重包（见 _update_content_with_js）。
        avoid 传挡住预览的浮动窗口（如查找与替换窗）：滚动时避开它占的区域。
        """
        self._highlight_state = (term or "", int(index), bool(case_sensitive)) if term else None
        if not self._is_initialized:
            return
        avoid_rect = self._occlusion_rect(avoid) if scroll else None
        payload = json.dumps([term or "", int(index), bool(case_sensitive), bool(scroll), avoid_rect])
        self.page().runJavaScript(f"mdpadHighlight.apply(null, {payload});")

    def follow_cursor(self, source_line):
        """把光标所在源码行对应的块推到预览可见区（只向下推进，绝不回滚）。

        语义与 VIMD 一致：光标行的块掉到视野下方才滚；用户自己往上翻即停止跟随，
        重新写到底部又会自然跟上。
        """
        if not self._is_initialized:
            return
        self.page().runJavaScript(f"mdpadFollowCursor({int(source_line)});")

    def update_preview(self, markdown_text):
        """更新预览内容"""
        self._current_markdown = markdown_text
        try:
            # 使用多个扩展
            extensions = [
                'markdown.extensions.extra',
                'markdown.extensions.codehilite',
                'markdown.extensions.toc',
                'markdown.extensions.tables',
                'markdown.extensions.fenced_code',
                'markdown.extensions.nl2br',
                MathExtension(),
                MermaidExtension(),
            ]

            # 顶层块先打上源码行号标记（跟随光标用；标记是 HTML 注释，不影响显示）
            html_content = markdown.markdown(tag_top_blocks(markdown_text), extensions=extensions)
            # 修正本地路径引用（Windows 盘符、反斜杠）
            html_content = _fix_local_paths(html_content)

            # 以当前 Markdown 文件所在目录作为相对路径（图片/链接）的基准
            editor = getattr(self, '_parent', None)
            base_dir = os.path.dirname(editor.current_file) if editor and editor.current_file else None

            # 基准目录变化或页面未初始化时，重新加载页面框架
            if not self._is_initialized or base_dir != self._base_dir:
                self._base_dir = base_dir
                self._is_initialized = False
                self._pending_update = html_content
                self._scroll_position = 0  # 打开新文档从顶部开始
                base_url = QUrl.fromLocalFile(
                    base_dir + os.sep if base_dir else str(KATEX_DIR) + os.sep
                )
                # 加载基本HTML页面，并指定基准目录
                self.setHtml(self._base_html, base_url)
            else:
                # 直接通过JavaScript更新内容
                self._update_content_with_js(html_content)

        except Exception as e:
            # 如果发生错误，回退到完整HTML显示错误
            error_html = f"<h1>预览错误</h1><p>{html_module.escape(str(e))}</p>"
            if not self._is_initialized:
                self.setHtml(f"<html><body>{error_html}</body></html>")
            else:
                self._update_content_with_js(error_html)
