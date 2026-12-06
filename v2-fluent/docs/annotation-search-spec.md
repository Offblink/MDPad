# 设计 & 规格：搜划线笔记（v1.13.0）

## Problem

划线笔记的数据在文档旁的 `.mdpad.json`，笔记正文只挂成 `<mark title>`，
预览页 DOM 里没有这段文字；同时正文查找的 TreeWalker 会跳过任何 `mark` 内部的文本
（为了不把标注结构拆坏）。结果是：

- 搜笔记内容 → 找不到（页面里根本没有这段字）
- 搜被划住的原文 → 编辑区能选中，但预览不亮（`mark.mdpad-find` 数量为 0）

需求：能在划线笔记里搜，命中后**只高亮被划住的那一块区域**，不要试图高亮笔记正文。

## 方案

查找窗加一个与「区分大小写」同行的勾选项「搜划线笔记」：

- 勾上后，查找范围从正文切到预览里的标注（`MarkdownPreview.annotations()`）
- 命中口径：`note`（笔记内容）**或** `quote`（被划的原文）包含查找词；空查找词 = 列出全部笔记
- 计数按「一条笔记」算：sidecar 里跨块的一条笔记有多条记录（同 id），合并成一条
- 上一个 / 下一个（Ctrl+G / Ctrl+Shift+G）在命中里循环，顺序按 `block_line` + `offset`
- 跳转 = 两件事同时做：
  - 预览：给该 id 的所有 `mark` 加 `mdpad-annot-focus`（蓝底 + 描边），并把它滚进视野中间
  - 编辑区：选中对应源码位置，把选区滚到中间
- 替换在笔记模式下禁用（`replace_*` 也会拦一道并提示），替换框置灰

## 为什么高亮「划线区域」而不是命中的笔记文字

笔记文字不在页面里，没法高亮；而红线本身已经精确对应到被划的那一段 DOM。
焦点样式只加在 `mark` 上，视觉上就是「这条笔记说的就是这几个字」。
焦点态跟标注颜色无关（一律查找到的蓝），这样黄/绿/蓝划线都能一眼认出来。

## 实现落点

| 文件 | 改动 |
|---|---|
| `preview.py` | CSS `mark.mdpad-annot.mdpad-annot-focus`；JS `mdpadFocusAnnotation(id, scroll)` / `mdpadClearAnnotationFocus()`；`MarkdownPreview.focus_annotation()` / `clear_annotation_focus()` / 信号 `annotationFocused(id, applied)` |
| `search.py` | `CheckBox("搜划线笔记")`；`_annotation_groups()`（按 id 归并 + 排序）、`_matched_annotations()`、`_find_annotation()`、`_jump_annotation()`、`_jump_editor()` |
| `dialogs.py` / `README.md` / `__init__.py` | 帮助页说明、更新记录、版本号 1.13.0 |

### 关键细节

- 焦点 id 记在 Python 侧（`_focus_annotation_id`），内容重建后由
  `_on_annotations_applied` 重新加焦点（`scroll=False`，不抢滚动）。
- 编辑区定位**不能**直接用 `block_line + offset`：`block_line` 是渲染块的起始行、
  `offset` 按块渲染文本计，正文里夹 Markdown 标记或段落换成多行时对不上。
  先按 `prefix+quote`、再按 `quote` 在文档里找（从该块起，找不到再从头），
  都不中才退回行号 + 偏移。
- 页面里定位不到（被划原文已改）时 JS 返回 `applied: 0`，走 InfoBar 提示，
  编辑区照样跳到大致位置。
- `mdpadAnnotMarkColors` 改色时整体重写 `className`，要显式保留
  `mdpad-annot-focus`，否则改色会把查找焦点抹掉。

## 验收（smoke9_annot_search.py，24 项全绿）

- 笔记模式勾选后替换按钮禁用；空查找词 = 全部笔记计数
- 按笔记内容 / 按被划原文都能计数并跳转
- 焦点只落在该条 mark 上（跨块一条 = 多段同时焦点），底色 `rgb(158,203,255)`
- 编辑区选中被划的原文
- 顺序按正文先后，上一个 / 下一个循环并给出「第 k/N 条」
- 失效笔记：无焦点 mark、编辑区仍跳
- 大小写开关对笔记内容生效
- 内容重建后焦点自动加回且滚动位置不变
- 切回正文模式 / 关闭查找窗都清掉焦点；正文计数恢复
