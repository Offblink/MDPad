"""主窗口：Fluent 组件 + 文件操作编排。"""
import os

from PyQt5.QtCore import Qt, QSettings, QTimer
from PyQt5.QtGui import QColor, QFont, QIcon, QTextCursor, QDragEnterEvent, QDropEvent, QKeySequence
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter,
    QStatusBar, QFileDialog, QShortcut,
)
from qfluentwidgets import (
    Action, ColorDialog, DropDownToolButton, FluentIcon, RoundMenu,
    ToolButton, SegmentedWidget, InfoBar, InfoBarPosition,
    MessageBox, MessageBoxBase, BodyLabel, SubtitleLabel,
    PrimaryPushButton, PushButton, setTheme, Theme,
)

from .preview import MarkdownPreview
from .editor import CodeEditor
from .dialogs import HelpDialog, _font_scale, _apply_font_scale
from .search import FindReplaceDialog
from . import annotations as annotation_io, colors as color_utils, io, recovery, __app_name__, __org_name__


class SaveChangesDialog(MessageBoxBase):
    """三路选择框（默认 保存/不保存/取消；恢复草稿时换成 恢复/丢弃/稍后）。

    choice 按按钮位置取值：save=第一个、discard=第二个、cancel=第三个。
    """

    def __init__(self, parent=None, title="保存更改", content="文件已修改，是否保存更改？",
                 labels=("保存", "不保存", "取消")):
        super().__init__(parent)
        self.choice = "cancel"
        self.titleLabel = SubtitleLabel(title)
        self.contentLabel = BodyLabel(content)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.contentLabel)
        self.saveBtn = PrimaryPushButton(labels[0])
        self.discardBtn = PushButton(labels[1])
        self.cancelBtn = PushButton(labels[2])
        self.saveBtn.clicked.connect(self._choose_save)
        self.discardBtn.clicked.connect(self._choose_discard)
        self.cancelBtn.clicked.connect(self._choose_cancel)
        self.buttonLayout.addWidget(self.saveBtn)
        self.buttonLayout.addWidget(self.discardBtn)
        self.buttonLayout.addWidget(self.cancelBtn)

        # MessageBoxBase 自带 OK/Cancel 默认按钮，隐藏掉，只保留三路选择
        self.buttonLayout.removeWidget(self.yesButton)
        self.buttonLayout.removeWidget(self.cancelButton)
        self.yesButton.hide()
        self.cancelButton.hide()

        # 字体随主窗口尺寸缩放；窗口尺寸由内容自适应（内容少时避免大面积空白）
        _apply_font_scale(self, _font_scale(parent))
        self.widget.setMinimumSize(360, 180)  # 小保底，内容多时自然撑大

    def _choose_save(self):
        self.choice = "save"
        self.accept()

    def _choose_discard(self):
        self.choice = "discard"
        self.accept()

    def _choose_cancel(self):
        self.choice = "cancel"
        self.reject()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.current_file = None
        self.split_mode = True
        self.editing_mode = True
        self.settings = QSettings(__org_name__, __app_name__)
        # 查找与替换窗口：懒加载，关闭即隐藏（保留状态）
        self._find_dialog = None
        # 帮助窗口：已打开时不再新建（F1 / 帮助按钮 幂等）
        self._help_dialog = None
        # 上次分屏的两栏尺寸（离开分屏前记录，见 _remember_split_sizes）
        self._split_sizes = None
        # 已打开的文件的锁（打开期间禁止外部移动/删除/重命名）
        self._file_guard = io.FileGuard()
        # 主窗口快捷键（遮罩对话框期间统一禁用，见 _run_modal）
        self._shortcuts = []
        # 预览更新防抖：连续输入（含按住退格/删除键的自动重复）合并为一次渲染。
        # 原实现每个 textChanged 都同步做整篇 Markdown 渲染 + WebEngine JS 更新，
        # 大段退格时每删除一个字符就阻塞一次 GUI 线程，导致编辑卡顿。
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(150)
        self._preview_timer.timeout.connect(self._flush_preview)
        # 预览跟随光标：光标移动的节流（连续移动合并成一次 JS 调用）
        self._follow_timer = QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.setInterval(80)
        self._follow_timer.timeout.connect(self._follow_cursor_now)
        # 自动恢复日志：编辑停顿 500ms 后写草稿（未保存的修改不怕强杀/断电）
        self._recovery_timer = QTimer(self)
        self._recovery_timer.setSingleShot(True)
        self._recovery_timer.setInterval(500)
        self._recovery_timer.timeout.connect(self._write_recovery)
        # 划线笔记：笔记输入可能每键一次，sidecar 写盘合并到 200ms
        self._annotation_timer = QTimer(self)
        self._annotation_timer.setSingleShot(True)
        self._annotation_timer.setInterval(200)
        self._annotation_timer.timeout.connect(self._flush_annotations)
        # 启用拖放功能（编辑/预览组件自身不拦截）
        self.setAcceptDrops(True)
        self.init_ui()
        self.load_settings()

    # ---------- UI ----------

    def init_ui(self):
        self.setWindowTitle('MDPad - Markdown 编辑器')
        self.setGeometry(100, 100, 1200, 800)

        icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icon.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.build_toolbar_area()
        main_layout.addWidget(self.toolbar_area)

        self.build_editor_area()
        main_layout.addWidget(self.editor_splitter, 1)

        self.build_status_bar()

        self.apply_theme()
        self.set_split_mode(True)

    def build_toolbar_area(self):
        """顶部工具栏：文件操作 + 视图模式切换（格式按钮、帮助按钮由后续切片加入）。"""
        self.toolbar_area = QWidget(self)
        bar = QHBoxLayout(self.toolbar_area)
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(6)

        # 文件操作
        self.new_btn = self._tool_button(FluentIcon.ADD, "新建 (Ctrl+N)", self.new_file)
        self.open_btn = self._tool_button(FluentIcon.FOLDER, "打开 (Ctrl+O)", self.open_file)
        self.save_btn = self._tool_button(FluentIcon.SAVE, "保存 (Ctrl+S)", self.save_file)
        self.save_as_btn = self._tool_button(FluentIcon.SAVE_AS, "另存为 (Ctrl+Shift+S)", self.save_file_as)
        self.export_btn = self._tool_button(FluentIcon.SHARE, "导出为 HTML", self.export_html)
        for btn in (self.new_btn, self.open_btn, self.save_btn, self.save_as_btn, self.export_btn):
            bar.addWidget(btn)

        bar.addSpacing(12)

        # 格式操作
        self.bold_btn = self._text_button("B", "加粗 (Ctrl+B)", lambda: self.insert_formatting("**", "**"))
        self.italic_btn = self._text_button("I", "斜体 (Ctrl+I)", lambda: self.insert_formatting("*", "*"))
        self.header_btn = self._text_button("H", "插入标题", self.insert_header)
        self.link_btn = self._tool_button(FluentIcon.LINK, "插入链接 (Ctrl+L)", self.insert_link)
        self.code_btn = self._tool_button(FluentIcon.CODE, "插入代码块 (Ctrl+K)", self.insert_code_block)
        self.image_btn = self._tool_button(FluentIcon.PHOTO, "插入图片 (Ctrl+Shift+L)", self.insert_image)
        self.color_btn = self._build_color_button()
        for btn in (self.bold_btn, self.italic_btn, self.header_btn, self.link_btn,
                    self.code_btn, self.image_btn, self.color_btn):
            bar.addWidget(btn)

        bar.addSpacing(12)

        # 行号显示开关（Alt+L）
        self.line_number_btn = self._tool_button(FluentIcon.FONT_SIZE, "显示行号 (Alt+L)", self.toggle_line_numbers)
        bar.addWidget(self.line_number_btn)

        bar.addSpacing(12)

        # 查找与替换
        self.find_btn = self._tool_button(FluentIcon.SEARCH, "查找与替换 (Ctrl+F)", self.open_find)
        bar.addWidget(self.find_btn)

        bar.addStretch(1)

        # 视图模式切换
        self.mode_seg = SegmentedWidget(self.toolbar_area)
        self.mode_seg.addItem("edit", "编辑", onClick=lambda: self.set_editing_mode(True))
        self.mode_seg.addItem("preview", "预览", onClick=lambda: self.set_editing_mode(False))
        self.mode_seg.addItem("split", "分屏", onClick=lambda: self.set_split_mode(True))
        self.mode_seg.setCurrentItem("split")
        bar.addWidget(self.mode_seg)

        bar.addSpacing(12)

        # 帮助
        self.help_btn = self._tool_button(FluentIcon.HELP, "帮助 (F1)", self.show_help)
        bar.addWidget(self.help_btn)

        # 快捷键（遮罩对话框打开期间会被 _run_modal 统一禁用）
        for sequence, slot in (
            ("Ctrl+N", self.new_file),
            ("Ctrl+O", self.open_file),
            ("Ctrl+S", self.save_file),
            ("Ctrl+Shift+S", self.save_file_as),
            ("Ctrl+B", lambda: self.insert_formatting("**", "**")),
            ("Ctrl+I", lambda: self.insert_formatting("*", "*")),
            ("Ctrl+K", self.insert_code_block),
            ("Ctrl+L", self.insert_link),
            ("Ctrl+Shift+L", self.insert_image),
            ("Ctrl+R", self.reload_file),
            ("Alt+L", self.toggle_line_numbers),
            ("F2", lambda: self.set_editing_mode(True)),
            ("F3", lambda: self.set_editing_mode(False)),
            ("F4", self.toggle_split_view),
            ("F1", self.show_help),
            ("Ctrl+F", self.open_find),
            ("Ctrl+G", self.find_next),
            ("Ctrl+Shift+G", self.find_previous),
            ("Ctrl+T", self.replace_current),
            ("Ctrl+Shift+T", self.replace_all),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self, slot)
            if sequence in ("Ctrl+G", "Ctrl+Shift+G", "Ctrl+T", "Ctrl+Shift+T"):
                # 这四个键在查找窗获得焦点时也要生效；查找窗内不再注册同名副本，
                # 否则同一序列两处可匹配，Qt 判为歧义、两边都不触发。
                shortcut.setContext(Qt.ApplicationShortcut)
            self._shortcuts.append(shortcut)

    def _build_color_button(self):
        """字体颜色下拉：预设色（单字标记名）+ 自定义选色面板 + 移除颜色。"""
        menu = RoundMenu(parent=self)
        for name, hex_color in color_utils.PRESET_COLORS:
            action = Action(color_utils.swatch_icon(hex_color), name, parent=menu)
            action.triggered.connect(lambda _checked=False, c=hex_color: self.apply_font_color(c))
            menu.addAction(action)
        menu.addSeparator()
        custom = Action(FluentIcon.PALETTE, "自定义颜色…", parent=menu)
        custom.triggered.connect(lambda _checked=False: self.choose_font_color())
        menu.addAction(custom)
        remove = Action(FluentIcon.DELETE, "移除颜色", parent=menu)
        remove.triggered.connect(lambda _checked=False: self.remove_font_color())
        menu.addAction(remove)

        button = DropDownToolButton(FluentIcon.PALETTE, self.toolbar_area)
        button.setToolTip("字体颜色（先选中文字）")
        button.setMenu(menu)
        button.setFixedSize(34, 34)
        return button

    def _text_button(self, text, tip, slot):
        btn = ToolButton(self.toolbar_area)
        btn.setText(text)
        btn.setToolTip(tip)
        btn.setFixedSize(34, 34)
        btn.clicked.connect(slot)
        return btn

    def _tool_button(self, icon, tip, slot):
        btn = ToolButton(self.toolbar_area)
        btn.setIcon(icon)
        btn.setToolTip(tip)
        btn.setFixedSize(34, 34)
        btn.clicked.connect(slot)
        return btn

    def build_editor_area(self):
        self.editor_splitter = QSplitter(Qt.Horizontal)

        self.text_edit = CodeEditor()
        self.text_edit.setFont(QFont("Consolas", 11))
        self.text_edit.textChanged.connect(self.update_preview)
        self.text_edit.textChanged.connect(self._schedule_recovery)
        self.text_edit.cursorPositionChanged.connect(self.update_cursor_position)
        # 选区变化（含"折叠选区但光标位置没动"）也要刷新字数显示
        self.text_edit.selectionChanged.connect(self.update_cursor_position)
        self.text_edit.cursorPositionChanged.connect(self.schedule_follow)
        # 编辑框自身不拦截拖放，交给父窗口处理
        self.text_edit.setAcceptDrops(False)

        self.preview = MarkdownPreview()
        self.preview._parent = self
        self.preview.setAcceptDrops(False)
        # 划线笔记：增删改 → 合并写 sidecar；笔记框焦点 → 禁用窗口快捷键
        self.preview.annotationsChanged.connect(self._on_annotations_changed)
        self.preview.noteEditingChanged.connect(self._set_note_editing)
        self.preview.annotationsApplied.connect(self._on_annotations_applied)

        self.editor_splitter.addWidget(self.text_edit)
        self.editor_splitter.addWidget(self.preview)
        self.editor_splitter.setAcceptDrops(False)

    def build_status_bar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.cursor_position_label = BodyLabel("行: 1, 列: 1")
        # 选中文段时显示字数（含标点与空格；折行不算）
        self.selection_label = BodyLabel("")
        self.status_bar.addPermanentWidget(self.selection_label)
        self.status_bar.addPermanentWidget(self.cursor_position_label)

    def apply_theme(self):
        """跟随系统明暗主题。"""
        setTheme(Theme.AUTO)

    def _run_modal(self, dialog):
        """以模态方式运行一个遮罩对话框，期间禁用主窗口快捷键。

        HelpDialog / SaveChangesDialog / MessageBox 都继承 MaskDialogBase：无边框、
        半透明、铺满父窗，但显示时**不会成为活动窗口**（实测 activeWindow 仍是主窗口）。
        于是主窗口的 QShortcut 会漏进模态流程：F1 叠出多个帮助框，Ctrl+O/Ctrl+N
        叠出多个保存确认框。遮罩本身挡住了鼠标，这里把键盘这条路也堵上。
        """
        states = [(shortcut, shortcut.isEnabled()) for shortcut in self._shortcuts]
        for shortcut, _ in states:
            shortcut.setEnabled(False)
        try:
            return dialog.exec()
        finally:
            for shortcut, enabled in states:
                shortcut.setEnabled(enabled)

    def show_help(self):
        """弹出帮助窗口（F1 / 帮助按钮）。

        幂等：已打开时只把现有窗口提到前面，不再新建。
        """
        if self._help_dialog is not None:
            self._help_dialog.raise_()
            self._help_dialog.activateWindow()
            return
        dialog = HelpDialog(self)
        self._help_dialog = dialog
        try:
            self._run_modal(dialog)
        finally:
            self._help_dialog = None

    # ---------- 查找与替换 ----------

    def _ensure_find_dialog(self):
        if self._find_dialog is None:
            self._find_dialog = FindReplaceDialog(self)
        return self._find_dialog

    def open_find(self):
        """打开（或聚焦）查找与替换窗口（Ctrl+F / 工具栏按钮）。"""
        self._ensure_find_dialog().show_find()

    def find_next(self):
        """查找下一个（Ctrl+G）。"""
        self._ensure_find_dialog().find_next()

    def find_previous(self):
        """查找上一个（Ctrl+Shift+G）。"""
        self._ensure_find_dialog().find_previous()

    def replace_current(self):
        """替换当前（Ctrl+T）：不弹查找窗，沿用其中保留的查找/替换词。"""
        self._ensure_find_dialog().replace_current()

    def replace_all(self):
        """全部替换（Ctrl+Shift+T）：不弹查找窗，沿用其中保留的查找/替换词。"""
        self._ensure_find_dialog().replace_all()

    # ---------- 设置持久化与命令行 ----------

    def load_settings(self):
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        # 分栏尺寸只在两栏都有效时采用：旧版本在单栏模式下退出会把 [宽, 0] 写进设置，
        # 那样的值会让分屏变成"一栏占满、另一栏宽度 0"，看着像继承了上次的单栏模式
        sizes = self._two_pane_sizes(self.settings.value("split_sizes"))
        if sizes:
            self._split_sizes = sizes
            self.editor_splitter.setSizes(sizes)
        mode = self.settings.value("view_mode")
        if mode == "edit":
            self.set_editing_mode(True)
        elif mode == "preview":
            self.set_editing_mode(False)
        else:
            self.set_split_mode(True)
        visible = self.settings.value("line_numbers")
        if visible is not None:
            self.text_edit.set_line_numbers_visible(str(visible).lower() in ("true", "1"))

    def save_settings(self):
        self.settings.setValue("geometry", self.saveGeometry())
        self._remember_split_sizes()
        if self._split_sizes:
            self.settings.setValue("split_sizes", self._split_sizes)
        self.settings.setValue("view_mode", self._mode_key())
        self.settings.setValue("line_numbers", self.text_edit.line_numbers_visible())

    def open_path(self, file_path):
        """打开命令行/文件关联传入的路径（含非 Markdown 扩展名确认）。"""
        file_path = os.path.abspath(file_path)  # 关联/相对路径兜底
        if not self.check_save_changes():
            return
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in ('.md', '.markdown', '.txt'):
            box = MessageBox("打开文件", f'文件 "{os.path.basename(file_path)}" 不是标准的Markdown文件 (扩展名: {ext})。\n\n仍然要打开吗？', self)
            box.yesButton.setText("仍然打开")
            box.cancelButton.setText("取消")
            proceed = []
            box.yesSignal.connect(lambda: proceed.append(True))
            box.cancelSignal.connect(lambda: proceed.append(False))
            self._run_modal(box)
            if not proceed or not proceed[0]:
                return
        self.load_file(file_path)

    def closeEvent(self, event):
        self._flush_annotations()
        if self.check_save_changes():
            self.save_settings()
            self._file_guard.release()
            event.accept()
        else:
            event.ignore()

    def raise_window(self):
        """被第二个实例唤醒：把窗口抬到前台（最小化则先还原）。"""
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def notify(self, level, title, content, duration=3000):
        """Fluent InfoBar 提示。level: success / info / warning / error"""
        getattr(InfoBar, level)(
            title, content,
            isClosable=True, duration=duration,
            position=InfoBarPosition.TOP_RIGHT, parent=self,
        )

    # ---------- 视图模式 ----------

    def _mode_key(self):
        """当前视图模式（持久化用）：edit / preview / split。"""
        if self.split_mode:
            return "split"
        return "edit" if self.editing_mode else "preview"

    @staticmethod
    def _two_pane_sizes(raw):
        """把分栏尺寸解析成合法的两栏尺寸；缺失或不合法返回 None。"""
        if not raw:
            return None
        try:
            sizes = [int(size) for size in raw]
        except (TypeError, ValueError):
            return None
        if len(sizes) != 2 or min(sizes) <= 0:
            return None
        return sizes

    def _remember_split_sizes(self):
        """两栏都可见且都有宽度时记下当前栏宽（离开分屏前调用）。

        QSplitter 隐藏一侧后 sizes() 会给出 [宽, 0]，直接存下来就会把"上次是
        单栏模式"编码进设置；这里只在两栏都有效时才更新。
        """
        sizes = self._two_pane_sizes(self.editor_splitter.sizes())
        if sizes:
            self._split_sizes = sizes

    def _split_target_sizes(self):
        """分屏时两栏的目标尺寸：沿用上次的栏宽比例，没有则等分。"""
        total = self.editor_splitter.width() - self.editor_splitter.handleWidth()
        if total <= 0:
            return None
        if self._split_sizes:
            first = int(total * self._split_sizes[0] / sum(self._split_sizes))
            return [first, total - first]
        half = total // 2
        return [half, total - half]

    def set_split_mode(self, enabled):
        self._remember_split_sizes()
        self.split_mode = enabled
        self.mode_seg.setCurrentItem("split" if enabled else ("edit" if self.editing_mode else "preview"))
        self.update_view_mode()

    def toggle_split_view(self):
        self._remember_split_sizes()
        self.split_mode = not self.split_mode
        self.mode_seg.setCurrentItem("split" if self.split_mode else ("edit" if self.editing_mode else "preview"))
        self.update_view_mode()

    def set_editing_mode(self, editing):
        self._remember_split_sizes()
        self.editing_mode = editing
        self.split_mode = False
        self.mode_seg.setCurrentItem("edit" if editing else "preview")
        self.update_view_mode()

    def update_view_mode(self):
        if self.split_mode:
            self.text_edit.show()
            self.preview.show()
            sizes = self._split_target_sizes()
            if sizes:
                self.editor_splitter.setSizes(sizes)
        else:
            if self.editing_mode:
                self.text_edit.show()
                self.preview.hide()
            else:
                self.text_edit.hide()
                self.preview.show()
                self.update_preview()

    def update_cursor_position(self):
        cursor = self.text_edit.textCursor()
        line = cursor.blockNumber() + 1
        column = cursor.columnNumber() + 1
        self.cursor_position_label.setText(f"行: {line}, 列: {column}")
        selected = cursor.selection().toPlainText() if cursor.hasSelection() else ""
        self.selection_label.setText(f"选中 {len(selected)} 字" if selected else "")

    def schedule_follow(self):
        """光标移动后调度一次预览跟随（节流：落到定时器里合并连续移动）。"""
        if self.split_mode and self.preview.isVisible() and self.text_edit.isVisible():
            self._follow_timer.start()

    def _follow_cursor_now(self):
        if not (self.split_mode and self.preview.isVisible() and self.text_edit.isVisible()):
            return
        self.preview.follow_cursor(self.text_edit.textCursor().blockNumber() + 1)

    def update_preview(self):
        """调度预览更新（防抖：150ms 内的连续输入只渲染一次）。"""
        if self.preview.isVisible():
            self._preview_timer.start()

    def _flush_preview(self):
        """防抖定时器到点后真正渲染一次预览。"""
        if self.preview.isVisible():
            self.preview.update_preview(self.text_edit.toPlainText())
            # 内容重建后标记也重建了，再跟一次光标（否则新写入的块不会滚进视野）
            self.schedule_follow()

    # ---------- 格式插入 ----------

    def insert_formatting(self, prefix, suffix):
        """插入格式标记（加粗/斜体）。"""
        cursor = self.text_edit.textCursor()
        if cursor.hasSelection():
            selected_text = cursor.selectedText()
            cursor.insertText(f"{prefix}{selected_text}{suffix}")
        else:
            cursor.insertText(f"{prefix}{suffix}")
            cursor.movePosition(QTextCursor.Left, QTextCursor.MoveAnchor, len(suffix))
            self.text_edit.setTextCursor(cursor)

    def insert_header(self):
        cursor = self.text_edit.textCursor()
        cursor.insertText("# ")

    def insert_link(self):
        cursor = self.text_edit.textCursor()
        if cursor.hasSelection():
            selected_text = cursor.selectedText()
            cursor.insertText(f"[{selected_text}](url)")
            cursor.movePosition(QTextCursor.Left, QTextCursor.MoveAnchor, 5)
        else:
            cursor.insertText("[链接文本](url)")
            cursor.movePosition(QTextCursor.Left, QTextCursor.MoveAnchor, 9)
        self.text_edit.setTextCursor(cursor)

    def insert_code_block(self):
        cursor = self.text_edit.textCursor()
        if cursor.hasSelection():
            selected_text = cursor.selectedText()
            cursor.insertText(f"```\n{selected_text}\n```\n")
        else:
            cursor.insertText("```\n\n```")
            cursor.movePosition(QTextCursor.Up, QTextCursor.MoveAnchor, 1)
        self.text_edit.setTextCursor(cursor)

    def insert_image(self):
        """插入图片语法（Ctrl+Shift+L）。"""
        cursor = self.text_edit.textCursor()
        if cursor.hasSelection():
            selected_text = cursor.selectedText()
            cursor.insertText(f"![{selected_text}](path)")
        else:
            cursor.insertText("![图片说明](path)")
        cursor.movePosition(QTextCursor.Left, QTextCursor.MoveAnchor, 5)  # 落在括号内、path 前
        self.text_edit.setTextCursor(cursor)

    # ---------- 字体颜色 ----------

    def _selection_context(self):
        """单段选区上下文 (block, 块文本, 选区起点, 选区终点)；无选区或多段返回 None。"""
        cursor = self.text_edit.textCursor()
        if not cursor.hasSelection():
            return None
        document = self.text_edit.document()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        block = document.findBlock(start)
        if block != document.findBlock(end - 1):
            return None  # 跨段：不做外层标记识别，直接包裹
        return block, block.text(), start - block.position(), end - block.position()

    def _replace_block_range(self, block, start, end, new_text):
        """替换块内 [start, end) 区间，光标落到替换后文本末尾。"""
        cursor = QTextCursor(self.text_edit.document())
        cursor.setPosition(block.position() + start)
        cursor.setPosition(block.position() + end, QTextCursor.KeepAnchor)
        cursor.insertText(new_text)
        self.text_edit.setTextCursor(cursor)

    def apply_font_color(self, color_hex):
        """给选区上色：外层已有颜色标记则改色，否则包一层短标记。

        写入 ``[红]文字[/]``（预设色）或 ``[#e81123]文字[/]``（自定义色）；
        预览与导出由 color_ext 换成内联 HTML，编辑器里由 highlight 直接着色。
        """
        cursor = self.text_edit.textCursor()
        if not cursor.hasSelection():
            self.notify("info", "字体颜色", "请先选中要上色的文字", duration=2500)
            return
        context = self._selection_context()
        if context is not None:
            block, text, start, end = context
            span = color_utils.surrounding_span(text, start, end)
            if span is not None:
                span_start, span_end, _ = span
                wrapped = color_utils.wrap_colored(text[span_start:span_end], color_hex)
                self._replace_block_range(block, span_start, span_end, wrapped)
                return
        selected = cursor.selectedText().replace("\u2029", "\n")
        cursor.insertText(color_utils.wrap_colored(selected, color_hex))
        self.text_edit.setTextCursor(cursor)

    def remove_font_color(self):
        """剥掉包住选区的颜色标记；选区本身没有标记时只提示、不改文档。"""
        cursor = self.text_edit.textCursor()
        if not cursor.hasSelection():
            self.notify("info", "字体颜色", "请先选中要处理的文字", duration=2500)
            return
        context = self._selection_context()
        if context is not None:
            block, text, start, end = context
            span = color_utils.surrounding_span(text, start, end)
            if span is not None:
                span_start, span_end, _ = span
                inner = color_utils.unwrap_colored(text[span_start:span_end])
                if inner is not None:
                    self._replace_block_range(block, span_start, span_end, inner)
                    return
        selected = cursor.selectedText().replace("\u2029", "\n")
        inner = color_utils.unwrap_colored(selected)
        if inner is None:
            self.notify("info", "字体颜色", "选区没有颜色标记", duration=2500)
            return
        cursor.insertText(inner)
        self.text_edit.setTextCursor(cursor)

    def choose_font_color(self):
        """展开选色面板；确认后应用并把自定义色记进设置。"""
        initial = QColor(self.settings.value("font_color", color_utils.PRESET_COLORS[0][1]))
        dialog = ColorDialog(initial, "选择字体颜色", self)
        if self._run_modal(dialog):
            color_hex = dialog.color.name()
            self.settings.setValue("font_color", color_hex)
            self.apply_font_color(color_hex)

    # ---------- 视图开关 ----------

    def toggle_line_numbers(self):
        """显示/隐藏编辑区行号（Alt+L），并记住选择。"""
        editor = self.text_edit
        if editor.set_line_numbers_visible(not editor.line_numbers_visible()):
            self.settings.setValue("line_numbers", editor.line_numbers_visible())

    # ---------- 自动恢复日志 ----------

    def _recovery_key(self):
        """当前文档在草稿表里的键（未命名文档自成一类）。"""
        return recovery.file_key(self.current_file)

    def _schedule_recovery(self):
        self._recovery_timer.start()

    def _write_recovery(self):
        """编辑停顿后落一次草稿：有未保存修改就写；改回与磁盘一致才清掉自己那条。"""
        key = self._recovery_key()
        text = self.text_edit.toPlainText()
        if self.text_edit.document().isModified():
            recovery.put_text(key, text)
        elif recovery.get_text(key) == text:
            # 已一致：草稿没用了（别的文件的草稿不动）
            recovery.drop(key)

    def _offer_recovery(self, key, disk_text, subject):
        """有草稿且与磁盘内容不一致时问要不要恢复（恢复 / 丢弃 / 稍后）。"""
        draft = recovery.get_text(key)
        if draft is None:
            return
        if draft == disk_text:
            recovery.drop(key)
            return
        dialog = SaveChangesDialog(
            self, "恢复草稿",
            f"{subject}有未保存的修改（{len(draft)} 字），上次没能正常保存。要恢复吗？",
            labels=("恢复", "丢弃", "稍后"),
        )
        self._run_modal(dialog)
        if dialog.choice == "save":
            cursor = self.text_edit.textCursor()
            self.text_edit.setPlainText(draft)
            self.text_edit.setTextCursor(cursor)
            self.text_edit.document().setModified(True)
            self.notify("info", "已恢复草稿", "内容还没有写回磁盘，记得保存 (Ctrl+S)")
        elif dialog.choice == "discard":
            recovery.drop(key)
        # 「稍后」：草稿留在表里，下次打开这个文件时再问

    def offer_untitled_recovery(self):
        """启动时若有未命名草稿就问一次（未命名文档没有别的入口）。

        **必须等窗口 show() 之后再调用**：这里弹的是遮罩模态框，窗口还没显示时
        它自己也不会可见，exec() 就会把启动流程永远卡住（进程活着、一个窗口都没有）。
        """
        self._offer_recovery(recovery.UNTITLED_KEY, self.text_edit.toPlainText(), "未命名文档")

    # ---------- 划线笔记 ----------

    def _set_note_editing(self, editing):
        """笔记框打开时禁用窗口级快捷键（QShortcut 会穿透 QWebEngine 的输入框）。"""
        for shortcut in self._shortcuts:
            shortcut.setEnabled(not editing)

    def _on_annotations_changed(self, _records):
        if self.current_file:
            self._annotation_timer.start()

    def _flush_annotations(self):
        """把预览里的标注写进文档旁的 sidecar（没有标注时删掉旧文件）。"""
        self._annotation_timer.stop()
        if not self.current_file:
            return
        try:
            annotation_io.save_sidecar(self.current_file, self.preview.annotations())
        except OSError as exc:
            self.notify("error", "标注保存失败", str(exc))

    def _load_annotations(self, file_path):
        try:
            return annotation_io.load_sidecar(file_path)
        except (OSError, ValueError):
            self.notify(
                "warning", "标注读取失败",
                f'"{os.path.basename(file_path)}" 的标注文件无法解析，本次先忽略。',
            )
            return []

    def _on_annotations_applied(self, applied, total):
        if total and applied < total:
            self.status_bar.showMessage(
                f"标注 {applied}/{total} 条已定位（被划的原文可能已修改）", 5000
            )

    # ---------- 文件操作 ----------

    def _lock_current_file(self):
        """锁住当前文件，使外部无法移动/删除/重命名它（已锁则不动）。"""
        if self.current_file and self._file_guard.path != self.current_file:
            self._file_guard.acquire(self.current_file)

    def new_file(self):
        if self.check_save_changes():
            self._flush_annotations()
            self.text_edit.clear()
            self.current_file = None
            self._file_guard.release()
            self.preview.set_annotations([])
            self.setWindowTitle('MDPad - Markdown 编辑器')
            self.notify("info", "已新建文件", "", duration=2000)

    def open_file(self):
        if not self.check_save_changes():
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self, "打开文件", "",
            "所有文件 (*.*);;Markdown文件 (*.md *.markdown *.txt)"
        )
        if file_path:
            self.load_file(file_path)

    def load_file(self, file_path):
        # 切文档前先把上一份的标注刷盘（笔记输入有 200ms 合并窗口）
        self._flush_annotations()
        try:
            content = io.read_text_file(file_path)
        except Exception as e:
            self.notify("error", "打开失败", str(e))
            return
        self.text_edit.setPlainText(content)
        self.current_file = file_path
        self._lock_current_file()
        self.setWindowTitle(f'MDPad - {os.path.basename(file_path)}')
        self.preview.set_annotations(self._load_annotations(file_path))
        # 强制更新预览，无论其当前是否可见；取消 setPlainText 触发的待定防抖渲染，避免重复
        self._preview_timer.stop()
        self.preview.update_preview(content)
        # 上次异常退出留下的草稿：与磁盘内容不一致时问要不要恢复
        self._offer_recovery(
            recovery.file_key(file_path), content, f'"{os.path.basename(file_path)}" 上次关闭前'
        )

    def save_file(self):
        if self.current_file:
            self.save_to_file(self.current_file)
        else:
            self.save_file_as()

    def save_file_as(self):
        """另存为：弹出保存对话框（默认名取当前文件名）。"""
        initial_file = os.path.basename(self.current_file) if self.current_file else "无标题.md"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "保存Markdown文件", initial_file,
            "Markdown文件 (*.md *.markdown);;文本文件 (*.txt);;所有文件 (*.*)"
        )
        if file_path:
            if not any(file_path.endswith(ext) for ext in ['.md', '.markdown', '.txt']):
                file_path += '.md'
            self.save_to_file(file_path)

    def save_to_file(self, file_path):
        try:
            io.write_text_file(file_path, self.text_edit.toPlainText())
            # 落盘成功：旧身份（未命名/旧路径）与新路径的草稿都清掉
            recovery.drop(self._recovery_key())
            recovery.drop(recovery.file_key(file_path))
            self.current_file = file_path
            self._lock_current_file()
            self.setWindowTitle(f'MDPad - {os.path.basename(file_path)}')
            self.text_edit.document().setModified(False)
            # 另存为：标注跟着到新路径（原路径的 sidecar 原样留着）
            self._flush_annotations()
            self.notify("success", "已保存", file_path)
        except Exception as e:
            self.notify("error", "保存失败", str(e))

    def export_html(self):
        """导出为 HTML：弹出保存对话框（默认名取当前文件名）。"""
        base = os.path.splitext(os.path.basename(self.current_file))[0] if self.current_file else "导出文档"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "导出为HTML", base + ".html",
            "HTML文件 (*.html *.htm);;所有文件 (*.*)"
        )
        if not file_path:
            return
        try:
            html_content = io.render_export_html(self.text_edit.toPlainText())
            io.write_text_file(file_path, html_content)
            self.notify("success", "已导出", file_path)
        except Exception as e:
            self.notify("error", "导出失败", str(e))

    def reload_file(self):
        """按磁盘内容重建缓冲区（Ctrl+R）。有未保存改动时先问怎么处理。"""
        if not self.current_file:
            self.notify("warning", "无法重新加载", "当前文档还没有对应的磁盘文件。")
            return
        if self.text_edit.document().isModified():
            dialog = SaveChangesDialog(
                self, "重新加载", "文件已修改，重新加载会丢弃这些改动。是否先保存？"
            )
            self._run_modal(dialog)
            if dialog.choice == "cancel":
                return
            if dialog.choice == "save":
                self.save_to_file(self.current_file)
                if self.text_edit.document().isModified():
                    return  # 保存失败/未写盘，就不动缓冲区
        self.load_file(self.current_file)

    def check_save_changes(self):
        """返回 True 表示可以继续（放弃或已保存），False 表示用户取消。

        选「保存」时以是否真的写盘为准：保存未落盘（另存为被取消、写盘失败）就
        中止后续动作，否则会把没保存的内容丢掉（VIMD 的同一口径）。
        """
        if not self.text_edit.document().isModified():
            return True
        dialog = SaveChangesDialog(self)
        self._run_modal(dialog)
        if dialog.choice == "save":
            self.save_file()
            return not self.text_edit.document().isModified()
        if dialog.choice == "discard":
            # 用户明确丢弃：草稿也别留着（否则下次打开又问一遍）
            recovery.drop(self._recovery_key())
            return True
        return False

    # ---------- 拖放 ----------

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.toLocalFile():
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent):
        if not event.mimeData().hasUrls():
            event.ignore()
            return
        file_path = event.mimeData().urls()[0].toLocalFile()
        if not file_path:
            self.notify("warning", "拖放错误", "无法获取有效的文件路径。")
            return
        if not os.path.exists(file_path):
            self.notify("warning", "文件不存在", file_path)
            return
        if not os.path.isfile(file_path):
            self.notify("warning", "不是文件", file_path)
            return
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in ('.md', '.markdown', '.txt'):
            box = MessageBox("打开文件", f'文件 "{os.path.basename(file_path)}" 不是标准的Markdown文件 (扩展名: {ext})。\n\n仍然要打开吗？', self)
            box.yesButton.setText("仍然打开")
            box.cancelButton.setText("取消")
            proceed = []
            box.yesSignal.connect(lambda: proceed.append(True))
            box.cancelSignal.connect(lambda: proceed.append(False))
            self._run_modal(box)
            if not proceed or not proceed[0]:
                event.acceptProposedAction()
                return
        if self.check_save_changes():
            self.load_file(file_path)
        event.acceptProposedAction()
