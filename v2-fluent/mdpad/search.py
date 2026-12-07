"""查找与替换窗口：非模态浮动工具窗口，查找与替换共用。

- 查找：下一个 / 上一个（循环）、大小写敏感单选框、匹配计数
- 替换：替换当前、全部替换（反向位置替换，免疫替换文本自引用）
- 直接操作 QTextEdit 文档（QTextDocument.find），不依赖正则
- 勾「搜划线笔记」后改在预览的划线笔记里找（笔记内容 + 被划的原文），
  命中只把划线区域滚进视野并高亮那一块（笔记正文不在页面里）
- 视觉与帮助/保存确认对话框一致：复用 MessageBoxBase 的卡片样式
  （FluentStyleSheet.DIALOG + #centerWidget + 投影），仅去掉模态遮罩
"""
from PyQt5.QtCore import Qt, QEvent, pyqtSignal, QPoint, QRect
from PyQt5.QtGui import QColor, QFont, QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QDialog, QFrame, QWidget, QVBoxLayout, QHBoxLayout,
    QShortcut, QGraphicsDropShadowEffect,
)
from qfluentwidgets import (
    LineEdit, PushButton, ToolButton, RadioButton, CheckBox, BodyLabel, SubtitleLabel,
    FluentStyleSheet,
)

from .dialogs import _font_scale, _dialog_size

__all__ = ["FindReplaceDialog"]


def _find_flags(case_sensitive, backward=False):
    """构造 QTextDocument.FindFlags 值。"""
    from PyQt5.QtGui import QTextDocument
    flags = QTextDocument.FindCaseSensitively if case_sensitive else QTextDocument.FindFlags()
    if backward:
        flags |= QTextDocument.FindBackward
    return flags


def count_matches(document, query, case_sensitive):
    """统计全文档中查找词的不重叠匹配数。"""
    if not query:
        return 0
    flags = _find_flags(case_sensitive)
    count = 0
    cursor = document.find(query, 0, flags)
    while not cursor.isNull():
        count += 1
        cursor = document.find(query, cursor.selectionEnd(), flags)
    return count


class _FindLineEdit(LineEdit):
    """查找框：回车=下一个，Shift+回车=上一个。"""

    next_requested = pyqtSignal()
    prev_requested = pyqtSignal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                self.prev_requested.emit()
            else:
                self.next_requested.emit()
            return
        super().keyPressEvent(event)


class FindReplaceDialog(QDialog):
    """查找与替换窗口（无边框卡片，Qt.Tool 不占任务栏，随主窗口关闭）。

    持有主窗口引用以调用 notify（InfoBar 提示）与访问编辑器。
    卡片样式与帮助/保存确认对话框一致（同 QSS、同投影、同标题字体）。
    """

    def __init__(self, main_window):
        super().__init__(main_window)
        self._main = main_window
        self._editor = main_window.text_edit
        # 划线笔记模式下当前定位到的那条（id）；结果集变化时清空重新开始
        self._annot_cursor = ""

        self.setWindowTitle("查找与替换")
        self.setWindowFlag(Qt.Tool, True)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        # 跟随主窗口：移动/缩放时始终居中（同 MessageBoxBase 的几何同步思路）
        self._main.installEventFilter(self)

        self._build_ui()
        # 字体随主窗口尺寸缩放：先快照基准字体，之后按目标系数整体重算（防 int 截断漂移）
        self._capture_base_fonts()
        self._apply_font_target(_font_scale(main_window))

        # 状态联动
        self.find_box.textChanged.connect(self._refresh_count)
        self.case_sensitive_radio.toggled.connect(self._refresh_count)
        self.annot_check.toggled.connect(self._on_mode_changed)
        self._editor.document().contentsChanged.connect(self._refresh_count)
        # 笔记增删改后结果集可能变化；定位结果用来提示失效划线
        self._main.preview.annotationsChanged.connect(lambda _records: self._refresh_count())
        self._main.preview.annotationFocused.connect(self._on_annotation_focused)

        # 快捷键：查找/替换四键由主窗口以 ApplicationShortcut 注册（查找窗有焦点时
        # 也生效）；这里再注册同名序列会与主窗口互判歧义，导致两边都不触发。
        QShortcut(QKeySequence(Qt.Key_Escape), self, self.hide)

        self._refresh_count()

    # ---------- UI ----------

    def _build_ui(self):
        # 外框：无边框透明窗口 + 四周余量容纳投影（与 MessageBoxBase 的卡片一致）
        outer = QVBoxLayout(self)
        outer.setContentsMargins(50, 50, 50, 50)

        self.card = QFrame(self, objectName="centerWidget")
        FluentStyleSheet.DIALOG.apply(self.card)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(60)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 50))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        # 宽度随主窗口缩放，与帮助对话框同比例（0.6）同保底（620）
        w, _ = _dialog_size(self._main, 0.6, 0.2, 620, 160)
        self.card.setMinimumWidth(w)

        self.titleLabel = SubtitleLabel("查找与替换")
        layout.addWidget(self.titleLabel)

        # 查找行
        find_row = QHBoxLayout()
        find_row.setSpacing(6)
        self.find_label = BodyLabel("查找")
        self.find_box = _FindLineEdit(self.card)
        self.find_box.setPlaceholderText("输入要查找的内容")
        self.find_box.next_requested.connect(self.find_next)
        self.find_box.prev_requested.connect(self.find_previous)
        self.prev_btn = ToolButton(self.card)
        self.prev_btn.setText("上一个")
        self.prev_btn.setToolTip("查找上一个 (Ctrl+Shift+G)")
        self.prev_btn.clicked.connect(self.find_previous)
        self.next_btn = ToolButton(self.card)
        self.next_btn.setText("下一个")
        self.next_btn.setToolTip("查找下一个 (Ctrl+G)")
        self.next_btn.clicked.connect(self.find_next)
        self.count_label = BodyLabel(self.card)
        find_row.addWidget(self.find_label)
        find_row.addWidget(self.find_box, 1)
        find_row.addWidget(self.prev_btn)
        find_row.addWidget(self.next_btn)
        find_row.addWidget(self.count_label)
        layout.addLayout(find_row)

        # 替换行
        replace_row = QHBoxLayout()
        replace_row.setSpacing(6)
        self.replace_label = BodyLabel("替换")
        self.replace_box = LineEdit(self.card)
        self.replace_box.setPlaceholderText("替换为")
        self.replace_btn = PushButton("替换")
        self.replace_btn.setToolTip("替换当前匹配并跳转到下一个 (Ctrl+T)")
        self.replace_btn.clicked.connect(self.replace_current)
        self.replace_all_btn = PushButton("全部替换")
        self.replace_all_btn.setToolTip("替换全部匹配 (Ctrl+Shift+T)")
        self.replace_all_btn.clicked.connect(self.replace_all)
        replace_row.addWidget(self.replace_label)
        replace_row.addWidget(self.replace_box, 1)
        replace_row.addWidget(self.replace_btn)
        replace_row.addWidget(self.replace_all_btn)
        layout.addLayout(replace_row)

        # 选项行：区分大小写 + 搜划线笔记（在预览的划线笔记里找，命中高亮划线区域）
        option_row = QHBoxLayout()
        self.case_sensitive_radio = RadioButton("区分大小写", self.card)
        self.annot_check = CheckBox("搜划线笔记", self.card)
        self.annot_check.setToolTip(
            "在预览的划线笔记里查找：匹配笔记内容与被划的原文，\n"
            "命中后把划线区域滚进视野并高亮那一块"
        )
        option_row.addWidget(self.case_sensitive_radio)
        option_row.addSpacing(16)
        option_row.addWidget(self.annot_check)
        option_row.addStretch(1)
        layout.addLayout(option_row)

        # 底部按钮行：关闭（与帮助对话框一致）
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.close_btn = PushButton("关闭")
        self.close_btn.clicked.connect(self.hide)
        button_row.addWidget(self.close_btn)
        layout.addLayout(button_row)

    # ---------- 状态 ----------

    def eventFilter(self, obj, event):
        # 主窗口缩放 → 尺寸与字体实时跟随（非模态窗口始终打开，须随主窗变化）
        if obj is self._main and event.type() == QEvent.Resize:
            self._sync_size_and_font()
        # 主窗口移动/缩放 → 保持居中
        if obj is self._main and event.type() in (QEvent.Move, QEvent.Resize) and self.isVisible():
            self._center_over_parent()
        return super().eventFilter(obj, event)

    def _capture_base_fonts(self):
        """快照所有控件的基准字体（未缩放前），供目标系数整体重算。"""
        self._base_fonts = {
            w: QFont(w.font()) for w in [self] + self.findChildren(QWidget)
        }

    def _apply_font_target(self, target):
        """按目标系数从基准字体重算全部字体（幂等，无累积漂移）。"""
        for w, base in self._base_fonts.items():
            f = QFont(base)
            if f.pointSizeF() > 0:
                f.setPointSizeF(f.pointSizeF() * target)
            elif f.pixelSize() > 0:
                f.setPixelSize(max(int(f.pixelSize() * target), 1))
            else:
                continue
            w.setFont(f)
        self._font_scale = target

    def _sync_size_and_font(self):
        """按主窗口当前尺寸重算卡片宽度与字体缩放。"""
        parent = self._main
        w, _ = _dialog_size(parent, 0.6, 0.2, 620, 160)
        self.card.setMinimumWidth(w)
        self._apply_font_target(_font_scale(parent))
        self.adjustSize()  # 双向跟随：缩小主窗时窗口随之收缩

    def _center_over_parent(self):
        parent = self.parentWidget()
        if parent is None:
            return
        # 用 sizeHint 计算，不依赖当前几何（首次 show 时布局已就绪）
        size = self.sizeHint()
        x = parent.x() + (parent.width() - size.width()) // 2
        y = parent.y() + (parent.height() - size.height()) // 2
        self.move(max(x, 0), max(y, 0))

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_size_and_font()  # 覆盖隐藏期间主窗已缩放的情况
        self._center_over_parent()

    def closeEvent(self, event):
        # 关闭 = 隐藏，保留查找词与选项
        event.ignore()
        self.hide()

    def _query(self):
        return self.find_box.text()

    def _case_sensitive(self):
        return self.case_sensitive_radio.isChecked()

    def show_find(self):
        """打开窗口：有选中文本则预填查找框并全选。"""
        cursor = self._editor.textCursor()
        if cursor.hasSelection() and cursor.selectedText():
            self.find_box.setText(cursor.selectedText())
            self.find_box.selectAll()
        self.show()
        self.raise_()
        self.activateWindow()
        self.find_box.setFocus()
        self.find_box.selectAll()

    # ---------- 计数 ----------

    def _annotation_mode(self):
        """是否在划线笔记里查找。"""
        return self.annot_check.isChecked()

    def _on_mode_changed(self, checked):
        """切换查找范围：笔记模式清掉正文高亮、正文模式清掉笔记焦点。"""
        self.replace_box.setEnabled(not checked)
        preview = self._main.preview
        if checked:
            preview.highlight("")
        else:
            preview.clear_annotation_focus()
        self._annot_cursor = ""
        self._refresh_count()

    def _refresh_count(self):
        if self._annotation_mode():
            self._refresh_annotation_count()
            return
        query = self._query()
        self.replace_btn.setEnabled(bool(query))
        self.replace_all_btn.setEnabled(bool(query))
        if not query:
            self.count_label.setText("输入查找内容")
            return
        count = count_matches(self._editor.document(), query, self._case_sensitive())
        self.count_label.setText(f"共 {count} 处" if count else "无匹配")
        # 查找词变化时同步预览高亮（不抢滚动；分屏/预览模式才可见）
        self._highlight_preview(scroll=False)

    def _refresh_annotation_count(self):
        """笔记模式的计数：按「一条笔记」（id）算，不按记录条数算。"""
        self.replace_btn.setEnabled(False)
        self.replace_all_btn.setEnabled(False)
        self._annot_cursor = ""
        groups = self._matched_annotations()
        if not groups:
            self.count_label.setText("无划线笔记" if not self._query() else "无匹配")
        elif self._query():
            self.count_label.setText(f"共 {len(groups)} 条")
        else:
            self.count_label.setText(f"共 {len(groups)} 条划线笔记")

    # ---------- 预览侧高亮（分屏/预览模式下，编辑区照旧正常选中） ----------

    def _preview(self):
        preview = getattr(self._main, "preview", None)
        if preview is None or not preview.isVisible():
            return None
        return preview

    def _highlight_preview(self, scroll):
        preview = self._preview()
        if preview is None:
            return
        query = self._query()
        if not query:
            preview.highlight("")
            return
        preview.highlight(query, self._preview_ordinal(query), self._case_sensitive(), scroll,
                          avoid=self)

    def _preview_ordinal(self, query):
        """当前命中在全文命中里的序号（0 起），用来对齐预览里"当前"那一处。"""
        cursor = self._editor.textCursor()
        limit = cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        flags = _find_flags(self._case_sensitive())
        document = self._editor.document()
        index = 0
        found = document.find(query, 0, flags)
        while not found.isNull() and found.selectionStart() < limit:
            index += 1
            found = document.find(query, found.selectionEnd(), flags)
        return index

    def hideEvent(self, event):
        """关闭查找窗时把预览高亮清掉（免得留下一地黄底 / 一个焦点框）。"""
        preview = self._preview()
        if preview is not None:
            preview.highlight("")
        self._main.preview.clear_annotation_focus()
        super().hideEvent(event)

    # ---------- 划线笔记检索 ----------

    def _annotation_groups(self):
        """按 id 归并标注记录（跨块的一条笔记有多条记录），按正文先后排序。"""
        groups = {}
        for record in self._main.preview.annotations():
            ident = str(record.get("id") or "")
            if not ident:
                continue
            groups.setdefault(ident, []).append(record)

        def order_key(item):
            records = item[1]
            return (
                min(int(r.get("block_line") or 0) for r in records),
                min(int(r.get("offset") or 0) for r in records),
            )

        return [records for _ident, records in sorted(groups.items(), key=order_key)]

    def _matched_annotations(self):
        """命中写法：笔记内容或被划的原文包含查找词；空查找词 = 列出全部笔记。"""
        needle = self._query()
        if not self._case_sensitive():
            needle = needle.lower()
        matched = []
        for group in self._annotation_groups():
            note = " ".join(r.get("note") or "" for r in group)
            quote = " ".join(r.get("quote") or "" for r in group)
            haystack = note + "\n" + quote
            if not self._case_sensitive():
                haystack = haystack.lower()
            if not needle or needle in haystack:
                matched.append(group)
        return matched

    def _find_annotation(self, backward):
        """在笔记之间前后跳：定位到划线区域（预览）+ 对应源码位置（编辑器）。"""
        groups = self._matched_annotations()
        if not groups:
            self._main.notify("info", "查找", "没有匹配的划线笔记", duration=2000)
            return False
        ids = [str(group[0].get("id") or "") for group in groups]
        wrapped = False
        if self._annot_cursor in ids:
            index = ids.index(self._annot_cursor) + (-1 if backward else 1)
            if index < 0:
                index, wrapped = len(groups) - 1, True
            elif index >= len(groups):
                index, wrapped = 0, True
        else:
            index = len(groups) - 1 if backward else 0
        group = groups[index]
        self._annot_cursor = ids[index]
        self._jump_annotation(group)
        self.count_label.setText(f"第 {index + 1}/{len(groups)} 条")
        if wrapped:
            self._main.notify(
                "info", "查找",
                "已到最后一条，循环到开头" if not backward else "已到第一条，循环到末尾",
                duration=2000,
            )
        return True

    def _jump_annotation(self, group):
        """预览滚到划线并高亮那一块；编辑器选中对应的原文。"""
        record = group[0]
        self._main.preview.focus_annotation(str(record.get("id") or ""), scroll=True, avoid=self)
        self._jump_editor(record)

    def _jump_editor(self, record):
        """在编辑区定位这条笔记：优先按原文（带上下文）找，找不到再按行号 + 偏移落点。

        sidecar 的 block_line 是渲染块的起始行、offset 是从块文本算起的，正文里
        夹着 Markdown 标记或换行时两者对不上，所以先按 prefix+quote / quote 搜。
        """
        document = self._editor.document()
        line = max(1, int(record.get("block_line") or 1))
        block = document.findBlockByNumber(line - 1)
        start = block.position() if block.isValid() else 0
        quote = record.get("quote") or ""
        prefix = record.get("prefix") or ""
        cursor = None
        for needle in (prefix + quote if prefix and quote else "", quote):
            if not needle:
                continue
            found = document.find(needle, start)
            if found.isNull() and start:
                found = document.find(needle, 0)
            if not found.isNull():
                cursor = found
                if quote and needle != quote:
                    # prefix+quote 命中：把选区收窄到原文本身
                    end = found.selectionEnd()
                    cursor.setPosition(end - len(quote))
                    cursor.setPosition(end, QTextCursor.KeepAnchor)
                break
        if cursor is None:
            cursor = QTextCursor(block)
            room = max(0, block.length() - 1)
            offset = min(max(0, int(record.get("offset") or 0)), room)
            cursor.movePosition(QTextCursor.Right, QTextCursor.MoveAnchor, offset)
            length = min(len(quote), room - offset)
            if length > 0:
                cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, length)
        self._editor.setTextCursor(cursor)
        self._scroll_editor_cursor(cursor)

    def _on_annotation_focused(self, _annotation_id, applied):
        """页面里没找到这条划线的 mark：原文多半已经改掉，给一次提示。"""
        if applied:
            return
        self._main.notify(
            "info", "划线笔记",
            "这条笔划在当前正文里定位不到（被划的原文可能已修改），已在编辑区跳到对应位置。",
            duration=3000,
        )

    # ---------- 查找 ----------

    def find_next(self):
        """查找下一个（从当前光标向后，到末尾循环）；返回是否命中。"""
        return self._find(backward=False)

    def find_previous(self):
        """查找上一个（从当前光标向前，到开头循环）；返回是否命中。"""
        return self._find(backward=True)

    def _find(self, backward):
        if self._annotation_mode():
            return self._find_annotation(backward)
        query = self._query()
        if not query:
            self.show_find()
            return False
        document = self._editor.document()
        find_flags = _find_flags(self._case_sensitive(), backward)

        start = self._search_start(backward)
        found = document.find(query, start, find_flags)
        wrapped = found.isNull()
        if wrapped:
            # 循环：从头 / 从尾再搜一次
            if backward:
                found = document.find(query, document.characterCount(), find_flags)
            else:
                found = document.find(query, 0, find_flags)
        if found.isNull():
            return False
        self._editor.setTextCursor(found)
        self._scroll_editor_cursor(found)
        self._highlight_preview(scroll=True)
        if wrapped:
            self._main.notify(
                "info", "查找",
                "已到文件末尾，循环到开头" if not backward else "已到文件开头，循环到末尾",
                duration=2000,
            )
        return True

    # ---------- 编辑区滚动（与预览同一套：默认居中，避开浮动查找窗） ----------

    def _editor_occlusion(self):
        """查找窗在编辑区视口里的遮挡范围 (left, top, right, bottom)；不遮挡返回 None。"""
        if not self.isVisible():
            return None
        viewport = self._editor.viewport()
        view = QRect(viewport.mapToGlobal(QPoint(0, 0)), viewport.size())
        rect = self.frameGeometry().intersected(view)
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        left = rect.x() - view.x()
        top = rect.y() - view.y()
        return (left, top, left + rect.width(), top + rect.height())

    @staticmethod
    def _cursor_span_rect(editor, cursor):
        """选区在视口里占的矩形（起点与终点两个 caret 矩形的并集）。"""
        first = QTextCursor(cursor)
        first.setPosition(max(cursor.selectionStart(), 0))
        last = QTextCursor(cursor)
        last.setPosition(max(cursor.selectionEnd(), 0))
        return editor.cursorRect(first).united(editor.cursorRect(last))

    def _scroll_editor_cursor(self, cursor):
        """把编辑区命中滚进视野：默认居中，被查找窗挡住时改落到它的上方/下方空档。"""
        editor = self._editor
        editor.setTextCursor(cursor)
        editor.centerCursor()
        band = self._editor_occlusion()
        if band is None:
            return
        span = self._cursor_span_rect(editor, cursor)
        if span.right() <= band[0] or span.left() >= band[2]:
            return  # 横向不重叠，没被挡
        height = editor.viewport().height()
        band_top = max(0, min(height, band[1]))
        band_bottom = max(0, min(height, band[3]))
        if band_bottom <= band_top:
            return
        if span.bottom() <= band_top or span.top() >= band_bottom:
            return  # 居中后没被挡住，保持居中
        hit_y = (span.top() + span.bottom()) / 2
        if hit_y <= band_top:
            use_top = True
        elif hit_y >= band_bottom:
            use_top = False
        else:
            # 正被挡住：选中心离命中更近的那一半
            use_top = abs(hit_y - band_top / 2) <= abs(hit_y - (band_bottom + height) / 2)
        top_free = band_top
        bottom_free = height - band_bottom
        min_free = 72  # 空档至少约三行正文，太窄就当没有
        if use_top and top_free < min_free and bottom_free > top_free:
            use_top = False
        elif not use_top and bottom_free < min_free and top_free > bottom_free:
            use_top = True
        free_top, free_bottom = (0, band_top) if use_top else (band_bottom, height)
        if free_bottom - free_top < min_free:
            return  # 两侧都太窄，退回居中
        target_y = (free_top + free_bottom) / 2
        self._shift_editor_view(cursor, target_y)

    def _shift_editor_view(self, cursor, target_y):
        """把命中中心移到视口 target_y：先滚一格量出像素步长，再补剩余行程。

        QPlainTextEdit 的滚动条按块计，块高不等（长段落换行后跨多行），
        所以最多重测两轮，逐步收敛。
        """
        editor = self._editor
        bar = editor.verticalScrollBar()
        for _ in range(3):
            span = self._cursor_span_rect(editor, cursor)
            center = (span.top() + span.bottom()) / 2
            if abs(center - target_y) < 0.5:
                return
            direction = 1 if center > target_y else -1
            before = bar.value()
            bar.setValue(before + direction)
            if bar.value() == before:
                return  # 已到文档头/尾
            moved_span = self._cursor_span_rect(editor, cursor)
            moved = (moved_span.top() + moved_span.bottom()) / 2
            step = abs(moved - center)
            if step < 0.5:
                return
            units = int(round(abs(moved - target_y) / step))
            if units:
                bar.setValue(bar.value() + direction * units)
            after = self._cursor_span_rect(editor, cursor)
            after_center = (after.top() + after.bottom()) / 2
            if abs(after_center - target_y) <= step / 2 + 0.5:
                return

    def _search_start(self, backward):
        """搜索起点：当前选中即查找词时跳过它，避免原地打转。"""
        cursor = self._editor.textCursor()
        if not cursor.hasSelection():
            return cursor.position()
        if self._selection_matches():
            return cursor.selectionStart() if backward else cursor.selectionEnd()
        return cursor.selectionStart() if backward else cursor.position()

    # ---------- 替换 ----------

    def _selection_matches(self):
        """当前选区是否正好是查找词（大小写按选项）。"""
        cursor = self._editor.textCursor()
        if not cursor.hasSelection():
            return False
        query = self._query()
        selected = cursor.selectedText()
        if self._case_sensitive():
            return selected == query
        return selected.lower() == query.lower()

    def replace_current(self):
        """替换当前匹配并跳到下一个；还没定位到匹配时先自动找下一个再替换。"""
        if self._annotation_mode():
            self._main.notify("info", "替换", "「搜划线笔记」模式下不支持替换", duration=2500)
            return
        query = self._query()
        if not query:
            self._main.notify("info", "替换", "请先用 Ctrl+F 输入查找内容", duration=2500)
            return
        if not self._selection_matches():
            if not self.find_next():
                self._main.notify("info", "替换", "未找到匹配项", duration=2000)
                return
        if self._selection_matches():
            cursor = self._editor.textCursor()
            cursor.insertText(self.replace_box.text())
        self.find_next()

    def replace_all(self):
        """从文档开头替换全部匹配（反向位置替换，免疫自引用），报告数量。"""
        if self._annotation_mode():
            self._main.notify("info", "替换", "「搜划线笔记」模式下不支持替换", duration=2500)
            return
        query = self._query()
        if not query:
            self._main.notify("info", "替换", "请先用 Ctrl+F 输入查找内容", duration=2500)
            return
        document = self._editor.document()
        find_flags = _find_flags(self._case_sensitive())
        replacement = self.replace_box.text()

        spans = []
        cursor = document.find(query, 0, find_flags)
        while not cursor.isNull():
            spans.append((cursor.selectionStart(), cursor.selectionEnd()))
            cursor = document.find(query, cursor.selectionEnd(), find_flags)
        if not spans:
            self._main.notify("info", "替换", "未找到匹配项", duration=2000)
            return
        for start, end in reversed(spans):
            c = QTextCursor(document)
            c.setPosition(start)
            c.setPosition(end, QTextCursor.KeepAnchor)
            c.insertText(replacement)
        self._editor.setTextCursor(QTextCursor(document))
        self._highlight_preview(scroll=False)
        self._main.notify("success", "替换", f"已替换 {len(spans)} 处", duration=2500)
