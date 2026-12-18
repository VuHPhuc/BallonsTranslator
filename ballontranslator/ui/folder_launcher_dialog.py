from __future__ import annotations

import datetime
import math
import os
import os.path as osp
import sys
import time
from typing import Dict, List, Optional

from qtpy.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    Signal,
    QUrl,
)
from qtpy.QtGui import (
    QColor,
    QContextMenuEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QImageReader,
    QKeyEvent,
    QMovie,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShowEvent,
)
from qtpy.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ballontranslator.ui.framelesswindow import (
    DialogCloseButton,
    OutsideClickFramelessMixin,
)
from ballontranslator.utils import shared
from ballontranslator.utils.config import pcfg
from ballontranslator.utils.folder_history import (
    FolderHistoryItem,
    FolderHistoryManager,
    TranslationProgress,
    read_translation_progress,
)
from ballontranslator.utils.version import APP_VERSION

COVER_SIZE = 40
COVER_RADIUS = 8

# Rounded cover thumbnails keyed by (path, mtime). The launcher is rebuilt on
# every open (startup and Ctrl+O), so reusing decoded covers avoids re-reading
# full-size manga pages; a changed mtime naturally invalidates an entry.
_COVER_CACHE: dict = {}

# One neutral palette per theme, shared by the stylesheet and painted buttons.
_PALETTES: Dict[bool, Dict[str, str]] = {
    False: {
        'bg': '#FFFFFF',
        'sidebar': '#FAFAF9',
        'border': '#E7E5E4',
        'text': '#1C1917',
        'sub': '#78716C',
        'faint': '#A8A29E',
        'hover': '#F5F5F4',
        'pressed': '#E7E5E4',
        'primary_bg': '#1C1917',
        'primary_fg': '#FAFAF9',
        'primary_hover': '#44403C',
        'danger': '#DC2626',
        'star': '#D97706',
        'success': '#16A34A',
        'logo_bg': '#FFFFFF',
    },
    True: {
        'bg': '#1C1B1A',
        'sidebar': '#181716',
        'border': '#2E2C2A',
        'text': '#EDEDEC',
        'sub': '#A19D98',
        'faint': '#6F6B66',
        'hover': '#262524',
        'pressed': '#302E2C',
        'primary_bg': '#EDEDEC',
        'primary_fg': '#1C1B1A',
        'primary_hover': '#D6D3D1',
        'danger': '#F87171',
        'star': '#F59E0B',
        'success': '#4ADE80',
        'logo_bg': '#FFFFFF',
    },
}


def launcher_palette() -> Dict[str, str]:
    """Return the launcher colours for the current theme.

    >>> sorted(launcher_palette())[:3]
    ['bg', 'border', 'danger']
    """
    return _PALETTES[bool(pcfg.darkmode)]


def load_cover_pixmap(image_path: Optional[str]) -> Optional[QPixmap]:
    """Decode a small rounded cover thumbnail, or return None when unavailable.

    The reader decodes straight to thumbnail size instead of loading the full
    page into a QPixmap first, which is what made long histories slow to show.

    >>> load_cover_pixmap(None) is None
    True
    """
    if not image_path:
        return None
    try:
        key = (image_path, os.stat(image_path).st_mtime_ns)
    except OSError:
        return None
    cached = _COVER_CACHE.get(key)
    if cached is not None:
        return cached

    reader = QImageReader(image_path)
    reader.setAutoTransform(True)
    src_size = reader.size()
    if src_size.isValid() and src_size.width() > 0 and src_size.height() > 0:
        # Fill the square (aspect-expanding) so the centre crop has no gaps.
        scale = COVER_SIZE / min(src_size.width(), src_size.height())
        reader.setScaledSize(QSize(
            max(COVER_SIZE, round(src_size.width() * scale)),
            max(COVER_SIZE, round(src_size.height() * scale)),
        ))
    image = reader.read()
    if image.isNull():
        return None

    scaled = QPixmap.fromImage(image)
    rounded = QPixmap(COVER_SIZE, COVER_SIZE)
    rounded.fill(QColor(0, 0, 0, 0))
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, COVER_SIZE, COVER_SIZE), COVER_RADIUS, COVER_RADIUS)
    painter.setClipPath(clip)
    sx = max(0, (scaled.width() - COVER_SIZE) // 2)
    sy = max(0, (scaled.height() - COVER_SIZE) // 2)
    painter.drawPixmap(0, 0, scaled, sx, sy, COVER_SIZE, COVER_SIZE)
    painter.end()
    _COVER_CACHE[key] = rounded
    return rounded


def format_relative_time(timestamp: float) -> str:
    """Return a human-friendly relative time string in Vietnamese.

    >>> format_relative_time(0)
    'Chưa mở'
    """
    if timestamp <= 0:
        return 'Chưa mở'
    diff = time.time() - timestamp
    if diff < 60:
        return 'Vừa xong'
    if diff < 3600:
        return f'{int(diff // 60)} phút trước'
    if diff < 86400:
        return f'{int(diff // 3600)} giờ trước'
    if diff < 86400 * 2:
        return 'Hôm qua'
    if diff < 86400 * 7:
        return f'{int(diff // 86400)} ngày trước'
    dt = datetime.datetime.fromtimestamp(timestamp)
    return dt.strftime('%d/%m/%Y')


class AppBrandLogo(QWidget):
    """Flat fallback logo used when the animated logo is unavailable."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(72, 72)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:
        palette = launcher_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(palette['sub']), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        book = QPainterPath()
        book.moveTo(14, 22)
        book.cubicTo(24, 17, 31, 18, 36, 23)
        book.lineTo(36, 52)
        book.cubicTo(31, 47, 24, 46, 14, 51)
        book.closeSubpath()
        book.moveTo(36, 23)
        book.cubicTo(41, 18, 48, 17, 58, 22)
        book.lineTo(58, 51)
        book.cubicTo(48, 46, 41, 47, 36, 52)
        painter.drawPath(book)


class VectorStarButton(QAbstractButton):
    """Small flat star toggle: filled when starred, outlined otherwise."""

    toggled_star = Signal(bool)

    def __init__(self, starred: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(starred)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_tooltip()

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self.update_tooltip()
        self.update()

    def update_tooltip(self) -> None:
        if self.isChecked():
            self.setToolTip(self.tr('Đã gắn sao — được giữ lại khi dọn dẹp lịch sử.\nBấm để bỏ gắn sao.'))
        else:
            self.setToolTip(self.tr('Gắn sao để giữ thư mục này khi dọn dẹp lịch sử.'))

    def enterEvent(self, event: QEvent) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            new_val = not self.isChecked()
            self.setChecked(new_val)
            self.toggled_star.emit(new_val)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        palette = launcher_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self.underMouse():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette['hover']))
            painter.drawRoundedRect(QRectF(self.rect()), 6, 6)

        cx = self.width() / 2.0
        cy = self.height() / 2.0 + 0.5
        outer_r = 7.5
        inner_r = outer_r * 0.45
        path = QPainterPath()
        for i in range(10):
            angle = i * math.pi / 5 - math.pi / 2.0
            r = outer_r if i % 2 == 0 else inner_r
            point = QPointF(cx + r * math.cos(angle), cy + r * math.sin(angle))
            if i == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        path.closeSubpath()

        star = QColor(palette['star'])
        if self.isChecked():
            painter.setPen(QPen(star, 1.2))
            painter.setBrush(star)
        else:
            color = star if self.underMouse() else QColor(palette['faint'])
            painter.setPen(QPen(color, 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class VectorDeleteButton(QAbstractButton):
    """Small muted remove button that turns red on hover."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self.tr('Xóa thư mục này khỏi lịch sử'))

    def paintEvent(self, event) -> None:
        palette = launcher_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self.underMouse():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette['hover']))
            painter.drawRoundedRect(QRectF(self.rect()), 6, 6)
            pen_color = QColor(palette['danger'])
        else:
            pen_color = QColor(palette['faint'])

        pen = QPen(pen_color, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        inset = 9.5
        end = self.width() - inset
        painter.drawLine(QPointF(inset, inset), QPointF(end, end))
        painter.drawLine(QPointF(end, inset), QPointF(inset, end))


class TranslationProgressIndicator(QWidget):
    """Compact "translated/total" count above a thin bar, green once done."""

    def __init__(self, progress: TranslationProgress, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.progress = progress
        self.setFixedSize(56, 30)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:
        palette = launcher_palette()
        translated, total = self.progress
        complete = self.progress.complete
        accent = QColor(palette['success'] if complete else palette['sub'])

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(accent)
        painter.drawText(
            QRectF(0, 0, self.width(), 18),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            f'{translated}/{total}',
        )

        bar = QRectF(0, 22, self.width(), 3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(palette['border']))
        painter.drawRoundedRect(bar, 1.5, 1.5)
        ratio = min(1.0, translated / total) if total > 0 else 0.0
        if ratio > 0:
            painter.setBrush(QColor(palette['success']) if complete else QColor(palette['text']))
            painter.drawRoundedRect(QRectF(bar.x(), bar.y(), max(3.0, bar.width() * ratio), bar.height()), 1.5, 1.5)


class FolderCardItemWidget(QFrame):
    """One history row: cover, name, page count/time/path, translation
    progress, star and remove, plus a right-click menu with the same actions
    and a way to re-link a moved folder."""

    folder_clicked = Signal(str)
    star_toggled = Signal(str, bool)
    item_deleted = Signal(str)
    relocate_requested = Signal(str)

    def __init__(self, item: FolderHistoryItem, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.item = item
        self.setObjectName('FolderCardItemWidget')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(60)
        missing = not item.exists
        self.setProperty('missing', missing)

        wa_transparent = Qt.WidgetAttribute.WA_TransparentForMouseEvents

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 6, 8)
        row.setSpacing(12)

        self.cover_label = QLabel(self)
        self.cover_label.setObjectName('CardCoverLabel')
        self.cover_label.setFixedSize(COVER_SIZE, COVER_SIZE)
        self.cover_label.setAttribute(wa_transparent, True)
        self._load_cover()
        row.addWidget(self.cover_label)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.title_lbl = QLabel(item.name, self)
        self.title_lbl.setObjectName('CardFolderTitle')
        self.title_lbl.setAttribute(wa_transparent, True)
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_col.addWidget(self.title_lbl)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(0)
        if missing:
            meta_text = self.tr('Không tìm thấy thư mục')
        else:
            parts = []
            if item.page_count > 0:
                parts.append(self.tr('{0} trang').format(item.page_count))
            parts.append(format_relative_time(item.last_opened))
            meta_text = '  ·  '.join(parts)
        self.meta_lbl = QLabel(meta_text + '  ·  ', self)
        self.meta_lbl.setObjectName('CardMetaLabel')
        self.meta_lbl.setAttribute(wa_transparent, True)
        meta_row.addWidget(self.meta_lbl)

        self.path_lbl = QLabel(item.path, self)
        self.path_lbl.setObjectName('CardFolderPath')
        self.path_lbl.setAttribute(wa_transparent, True)
        self.path_lbl.setToolTip(item.path)
        self.path_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        meta_row.addWidget(self.path_lbl, 1)
        text_col.addLayout(meta_row)

        row.addLayout(text_col, 1)

        # Folders never opened in the app have no project yet, so no progress.
        self.progress = None if missing else read_translation_progress(item.path)
        if self.progress is not None and self.progress.total > 0:
            indicator = TranslationProgressIndicator(self.progress, self)
            indicator.setToolTip(
                self.tr('{0}/{1} trang đã dịch').format(*self.progress)
            )
            row.addWidget(indicator)
            row.addSpacing(4)

        self.star_btn = VectorStarButton(starred=item.starred, parent=self)
        self.star_btn.toggled_star.connect(self._on_star_toggled)
        row.addWidget(self.star_btn)

        self.del_btn = VectorDeleteButton(self)
        self.del_btn.clicked.connect(self._on_delete_clicked)
        row.addWidget(self.del_btn)

    def _load_cover(self) -> None:
        pixmap = load_cover_pixmap(self.item.cover_image)
        if pixmap is not None:
            self.cover_label.setPixmap(pixmap)
            return

        # Flat folder placeholder for folders without a readable first page.
        palette = launcher_palette()
        placeholder = QPixmap(COVER_SIZE, COVER_SIZE)
        placeholder.fill(QColor(0, 0, 0, 0))
        painter = QPainter(placeholder)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(palette['hover']))
        painter.drawRoundedRect(QRectF(0, 0, COVER_SIZE, COVER_SIZE), COVER_RADIUS, COVER_RADIUS)
        folder = QPainterPath()
        folder.moveTo(11, 14)
        folder.lineTo(17, 14)
        folder.lineTo(20, 17)
        folder.lineTo(29, 17)
        folder.lineTo(29, 27)
        folder.lineTo(11, 27)
        folder.closeSubpath()
        painter.setPen(QPen(QColor(palette['faint']), 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(folder)
        painter.end()
        self.cover_label.setPixmap(placeholder)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Labels use an Ignored width policy, so elide to whatever they got.
        for label, text, mode in (
            (self.title_lbl, self.item.name, Qt.TextElideMode.ElideRight),
            (self.path_lbl, self.item.path, Qt.TextElideMode.ElideMiddle),
        ):
            width = label.width()
            if width > 0:
                label.setText(label.fontMetrics().elidedText(text, mode, width))

    def _set_style_state(self, name: str, value: bool) -> None:
        """Toggle a dynamic property consumed by the launcher stylesheet.

        Rows share the dialog's single stylesheet (selectors such as
        ``#FolderCardItemWidget[pressed="true"]``), so a state change only
        re-polishes this row instead of parsing a per-row stylesheet.
        Called from input handlers only, never from paint/polish events.
        """
        if bool(self.property(name)) == value:
            return
        self.setProperty(name, value)
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self.update()

    def _hit_action_button(self, pos: QPoint) -> bool:
        return self.star_btn.geometry().contains(pos) or self.del_btn.geometry().contains(pos)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._hit_action_button(event.pos()):
            self._set_style_state('pressed', True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and bool(self.property('pressed')):
            self._set_style_state('pressed', False)
            if not self._hit_action_button(event.pos()) and self.rect().contains(event.pos()):
                self.activate()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def activate(self) -> None:
        """Open the chapter, or ask where it went if the folder is missing."""
        if self.item.exists:
            self.folder_clicked.emit(self.item.path)
        else:
            self.relocate_requested.emit(self.item.path)

    def leaveEvent(self, event: QEvent) -> None:
        self._set_style_state('pressed', False)
        super().leaveEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self._set_style_state('pressed', False)
        exists = self.item.exists
        # Parented to the row so the launcher's scoped stylesheet reaches it;
        # an open popup also stops the launcher's outside-click dismissal.
        menu = QMenu(self)
        menu.setObjectName('LauncherRowMenu')
        # Transparent popup corners let the stylesheet's rounded border show.
        # At startup the main window's shared menu filter is not installed
        # yet, so the launcher cannot rely on it for this.
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        menu.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        try:
            open_action = menu.addAction(self.tr('Mở chapter'))
            open_action.setEnabled(exists)
            reveal_action = menu.addAction(
                self.tr('Mở trong Explorer') if sys.platform == 'win32'
                else self.tr('Mở trong trình quản lý tệp')
            )
            reveal_action.setEnabled(exists)
            copy_action = menu.addAction(self.tr('Sao chép đường dẫn'))
            relocate_action = menu.addAction(self.tr('Tìm lại thư mục…'))
            relocate_action.setVisible(not exists)
            menu.addSeparator()
            star_action = menu.addAction(
                self.tr('Bỏ gắn sao') if self.item.starred else self.tr('Gắn sao')
            )
            delete_action = menu.addAction(self.tr('Xóa khỏi lịch sử'))

            chosen = menu.exec(event.globalPos())
        finally:
            menu.deleteLater()

        # Emitting may rebuild the list; rows are removed with deleteLater, so
        # this row stays valid until the handler returns.
        if chosen is None:
            return
        if chosen is open_action:
            self.folder_clicked.emit(self.item.path)
        elif chosen is reveal_action:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.item.path))
        elif chosen is copy_action:
            QApplication.clipboard().setText(osp.normpath(self.item.path))
        elif chosen is relocate_action:
            self.relocate_requested.emit(self.item.path)
        elif chosen is star_action:
            starred = not self.item.starred
            self.star_btn.setChecked(starred)
            self._on_star_toggled(starred)
        elif chosen is delete_action:
            self._on_delete_clicked()

    def _on_star_toggled(self, starred: bool) -> None:
        self.item.starred = starred
        self.star_toggled.emit(self.item.path, starred)

    def _on_delete_clicked(self) -> None:
        self.item_deleted.emit(self.item.path)


class FolderLauncherDialog(OutsideClickFramelessMixin, QDialog):
    """Startup / Ctrl+O library: pick a recent chapter folder or browse for one."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.manager = FolderHistoryManager.get_instance()
        self.selected_folder: Optional[str] = None
        self.filter_starred_only: bool = False
        self.search_query: str = ''
        self.fox_movie: Optional[QMovie] = None
        self._cards: List[FolderCardItemWidget] = []
        self._group_labels: List[QLabel] = []
        # Row that Enter opens; moved with Up/Down from the search box. Kept
        # by path so it survives list rebuilds after star/remove.
        self._current_path: Optional[str] = None

        self.setFixedWidth(940)
        self.setFixedHeight(610)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # A folder (or an image inside it) dropped anywhere opens it.
        self.setAcceptDrops(True)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        self.surface = QFrame(self)
        self.surface.setObjectName('LauncherSurface')
        outer_layout.addWidget(self.surface)

        split_layout = QHBoxLayout(self.surface)
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(0)

        split_layout.addWidget(self._build_sidebar())
        split_layout.addWidget(self._build_main_panel(), 1)

        self.apply_theme_stylesheet()
        self.refresh_list()

    # ------------------------------------------------------------------ layout

    def _build_sidebar(self) -> QFrame:
        self.left_sidebar = QFrame(self.surface)
        self.left_sidebar.setObjectName('LauncherLeftSidebar')
        self.left_sidebar.setFixedWidth(250)
        layout = QVBoxLayout(self.left_sidebar)
        layout.setContentsMargins(24, 32, 24, 22)
        layout.setSpacing(0)

        logo_box = QFrame(self.left_sidebar)
        logo_box.setObjectName('LauncherAnimBox')
        logo_box.setFixedSize(112, 112)
        logo_layout = QVBoxLayout(logo_box)
        logo_layout.setContentsMargins(0, 0, 0, 0)
        logo_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        gif_path = osp.join(shared.PROGRAM_PATH, 'resources', 'spinning_fox.gif')
        movie = QMovie(gif_path) if osp.exists(gif_path) else None
        if movie is not None and movie.isValid():
            self.fox_movie = movie
            movie.setScaledSize(QSize(104, 104))
            self.anim_label = QLabel(logo_box)
            self.anim_label.setMovie(movie)
            self.anim_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            movie.start()
        else:
            self.anim_label = AppBrandLogo(logo_box)
        logo_layout.addWidget(self.anim_label)
        layout.addWidget(logo_box, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(18)

        app_title = QLabel('BalloonsTranslator', self.left_sidebar)
        app_title.setObjectName('LauncherAppTitle')
        app_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(app_title)
        layout.addSpacing(4)

        app_subtitle = QLabel(f'v{APP_VERSION}', self.left_sidebar)
        app_subtitle.setObjectName('LauncherAppSubtitle')
        app_subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(app_subtitle)
        layout.addSpacing(28)

        self.browse_btn = QPushButton(self.tr('Mở thư mục mới…'), self.left_sidebar)
        self.browse_btn.setObjectName('LauncherPrimaryBtn')
        self.browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_btn.setFixedHeight(36)
        self.browse_btn.clicked.connect(self.on_browse_folder)
        layout.addWidget(self.browse_btn)
        layout.addSpacing(8)

        self.clear_btn = QPushButton(self.tr('Dọn dẹp lịch sử'), self.left_sidebar)
        self.clear_btn.setObjectName('LauncherClearBtn')
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setFixedHeight(34)
        self.clear_btn.setToolTip(self.tr('Xóa các thư mục chưa gắn sao khỏi lịch sử.\nThư mục đã gắn sao luôn được giữ lại.'))
        self.clear_btn.clicked.connect(self.on_clear_history)
        layout.addWidget(self.clear_btn)

        layout.addStretch()

        tip = QLabel(
            self.tr('Kéo thả thư mục vào đây để mở nhanh.\nBấm Ctrl+O trong màn hình dịch để mở lại thư viện này.'),
            self.left_sidebar,
        )
        tip.setObjectName('LauncherTipDesc')
        tip.setWordWrap(True)
        tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(tip)
        return self.left_sidebar

    def _build_main_panel(self) -> QFrame:
        self.right_panel = QFrame(self.surface)
        self.right_panel.setObjectName('LauncherRightPanel')
        layout = QVBoxLayout(self.right_panel)
        layout.setContentsMargins(28, 22, 22, 16)
        layout.setSpacing(0)

        # Header: small muted label above a plain title.
        self.title_bar = QWidget(self.right_panel)
        self.title_bar.setObjectName('LauncherTitleBar')
        header = QHBoxLayout(self.title_bar)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(6)
        self.sub_lbl = QLabel(self.tr('Thư viện'), self.title_bar)
        self.sub_lbl.setObjectName('LauncherEyebrow')
        title_col.addWidget(self.sub_lbl)
        self.title_lbl = QLabel(self.tr('Chọn chapter để tiếp tục dịch'), self.title_bar)
        self.title_lbl.setObjectName('LauncherTitle')
        title_col.addWidget(self.title_lbl)
        header.addLayout(title_col)
        header.addStretch()

        self.close_button = DialogCloseButton(self.title_bar)
        self.close_button.clicked.connect(self.reject)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.title_bar)
        layout.addSpacing(20)

        # Search + plain text filter tabs.
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 6, 0)
        filter_row.setSpacing(6)

        self.search_input = QLineEdit(self.right_panel)
        self.search_input.setObjectName('LauncherSearchInput')
        # Dropped folders go to the dialog instead of pasting their path here.
        self.search_input.setAcceptDrops(False)
        self.search_input.setPlaceholderText(
            self.tr('Tìm chapter hoặc đường dẫn   ·   ↑↓ chọn, Enter mở')
        )
        self.search_input.setToolTip(self.tr('Gõ để lọc, bấm Enter để mở kết quả đầu tiên'))
        self.search_input.setFixedHeight(34)
        self.search_input.textChanged.connect(self.on_search_changed)
        self.search_input.returnPressed.connect(self._activate_current)
        filter_row.addWidget(self.search_input, 1)
        filter_row.addSpacing(6)

        self.btn_all = self._make_filter_tab(self.tr('Tất cả'), checked=True)
        self.btn_all.clicked.connect(self._show_all)
        filter_row.addWidget(self.btn_all)

        self.btn_starred = self._make_filter_tab(self.tr('Đã gắn sao'), checked=False)
        self.btn_starred.clicked.connect(self._show_starred)
        filter_row.addWidget(self.btn_starred)
        layout.addLayout(filter_row)
        layout.addSpacing(14)

        # Rows.
        self.scroll_area = QScrollArea(self.right_panel)
        self.scroll_area.setObjectName('LauncherScrollArea')
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.viewport().setObjectName('LauncherScrollViewport')

        self.cards_content = QWidget()
        self.cards_content.setObjectName('LauncherCardsContent')
        self.cards_layout = QVBoxLayout(self.cards_content)
        self.cards_layout.setContentsMargins(0, 0, 6, 0)
        self.cards_layout.setSpacing(2)
        self.empty_box = self._build_empty_state()
        self.cards_layout.addWidget(self.empty_box)
        self.cards_layout.addStretch()

        self.scroll_area.setWidget(self.cards_content)
        layout.addWidget(self.scroll_area, 1)
        layout.addSpacing(10)

        self.stats_lbl = QLabel('', self.right_panel)
        self.stats_lbl.setObjectName('LauncherStatsLabel')
        layout.addWidget(self.stats_lbl)
        return self.right_panel

    def _make_filter_tab(self, text: str, checked: bool) -> QPushButton:
        tab = QPushButton(text, self.right_panel)
        tab.setObjectName('LauncherFilterPill')
        tab.setCheckable(True)
        tab.setChecked(checked)
        tab.setFixedHeight(30)
        tab.setCursor(Qt.CursorShape.PointingHandCursor)
        return tab

    def _build_empty_state(self) -> QWidget:
        empty_box = QWidget(self.cards_content)
        empty_layout = QVBoxLayout(empty_box)
        empty_layout.setContentsMargins(10, 60, 10, 60)
        empty_layout.setSpacing(6)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.empty_title = QLabel(empty_box)
        self.empty_title.setObjectName('LauncherEmptyTitle')
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setWordWrap(True)
        empty_layout.addWidget(self.empty_title)

        self.empty_sub = QLabel(empty_box)
        self.empty_sub.setObjectName('LauncherEmptySub')
        self.empty_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_sub.setWordWrap(True)
        empty_layout.addWidget(self.empty_sub)
        return empty_box

    def apply_theme_stylesheet(self) -> None:
        c = launcher_palette()
        style = f"""
        #LauncherSurface {{
            background-color: {c['bg']};
            border: 1px solid {c['border']};
            border-radius: 14px;
        }}
        #LauncherSurface QLabel {{
            background: transparent;
            border: none;
            padding: 0px;
        }}
        #LauncherTitleBar {{ background: transparent; border: none; }}
        #LauncherLeftSidebar {{
            background-color: {c['sidebar']};
            border-right: 1px solid {c['border']};
            border-top-left-radius: 14px;
            border-bottom-left-radius: 14px;
        }}
        #LauncherRightPanel {{
            background-color: {c['bg']};
            border: 2px dashed transparent;
            border-top-right-radius: 14px;
            border-bottom-right-radius: 14px;
        }}
        #LauncherRightPanel[drop_active="true"] {{ border-color: {c['faint']}; }}
        #LauncherAnimBox {{
            background-color: {c['logo_bg']};
            border: 1px solid {c['border']};
            border-radius: 18px;
        }}
        #LauncherAppTitle {{ color: {c['text']}; font-size: 15px; font-weight: 600; }}
        #LauncherAppSubtitle {{ color: {c['faint']}; font-size: 12px; }}
        #LauncherTipDesc {{ color: {c['faint']}; font-size: 11px; }}
        #LauncherEyebrow {{ color: {c['sub']}; font-size: 12px; font-weight: 600; }}
        #LauncherTitle {{ color: {c['text']}; font-size: 20px; font-weight: 400; }}
        #LauncherPrimaryBtn {{
            background-color: {c['primary_bg']};
            color: {c['primary_fg']};
            border: none;
            border-radius: 8px;
            padding: 0 14px;
            font-size: 13px;
            font-weight: 500;
        }}
        #LauncherPrimaryBtn:hover {{ background-color: {c['primary_hover']}; }}
        #LauncherClearBtn {{
            background-color: transparent;
            color: {c['sub']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            padding: 0 12px;
            font-size: 12px;
        }}
        #LauncherClearBtn:hover {{
            color: {c['danger']};
            background-color: {c['hover']};
        }}
        QMenu#LauncherRowMenu {{
            background-color: {c['bg']};
            color: {c['text']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            padding: 4px;
            font-size: 12px;
        }}
        QMenu#LauncherRowMenu[windowsBorderOverlay="true"] {{ border: none; }}
        QMenu#LauncherRowMenu::item {{
            padding: 6px 16px 6px 12px;
            border-radius: 6px;
        }}
        QMenu#LauncherRowMenu::item:selected {{ background-color: {c['hover']}; }}
        QMenu#LauncherRowMenu::item:disabled {{ color: {c['faint']}; }}
        QMenu#LauncherRowMenu::separator {{
            height: 1px;
            background-color: {c['border']};
            margin: 4px 6px;
        }}
        #LauncherSearchInput {{
            background-color: {c['bg']};
            color: {c['text']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            padding: 0 12px;
            font-size: 13px;
        }}
        #LauncherSearchInput:focus {{ border-color: {c['faint']}; }}
        #LauncherFilterPill {{
            background-color: transparent;
            color: {c['sub']};
            border: none;
            border-radius: 7px;
            padding: 0 12px;
            font-size: 12px;
            font-weight: 500;
        }}
        #LauncherFilterPill:hover {{ color: {c['text']}; }}
        #LauncherFilterPill:checked {{
            background-color: {c['hover']};
            color: {c['text']};
        }}
        #LauncherCardsContent #LauncherGroupLabel {{
            color: {c['sub']};
            font-size: 12px;
            font-weight: 600;
            padding: 10px 10px 4px 10px;
        }}
        #FolderCardItemWidget {{
            background-color: transparent;
            border: none;
            border-radius: 8px;
        }}
        #FolderCardItemWidget:hover {{ background-color: {c['hover']}; }}
        #FolderCardItemWidget[current="true"] {{ background-color: {c['hover']}; }}
        #FolderCardItemWidget[pressed="true"] {{ background-color: {c['pressed']}; }}
        #FolderCardItemWidget QLabel {{ background: transparent; border: none; }}
        #CardFolderTitle {{ color: {c['text']}; font-size: 13px; font-weight: 500; }}
        #FolderCardItemWidget[missing="true"] #CardFolderTitle {{ color: {c['faint']}; }}
        #CardMetaLabel, #CardFolderPath {{ color: {c['faint']}; font-size: 12px; }}
        #FolderCardItemWidget[missing="true"] #CardMetaLabel {{ color: {c['danger']}; }}
        #LauncherEmptyTitle {{ color: {c['text']}; font-size: 14px; }}
        #LauncherEmptySub {{ color: {c['faint']}; font-size: 12px; }}
        #LauncherStatsLabel {{ color: {c['faint']}; font-size: 11px; }}
        #LauncherScrollArea, #LauncherScrollViewport, #LauncherCardsContent {{
            background: transparent;
            border: none;
        }}
        #LauncherScrollArea QScrollBar:vertical {{
            background: transparent;
            width: 6px;
            margin: 0;
        }}
        #LauncherScrollArea QScrollBar::handle:vertical {{
            background: {c['border']};
            min-height: 24px;
            border-radius: 3px;
        }}
        #LauncherScrollArea QScrollBar::handle:vertical:hover {{ background: {c['faint']}; }}
        #LauncherScrollArea QScrollBar::add-line:vertical,
        #LauncherScrollArea QScrollBar::sub-line:vertical {{ height: 0px; }}
        #LauncherScrollArea QScrollBar::add-page:vertical,
        #LauncherScrollArea QScrollBar::sub-page:vertical {{ background: transparent; }}
        """
        self.setStyleSheet(style)

    # ------------------------------------------------------------- list state

    def _show_all(self) -> None:
        self.set_star_filter(False)

    def _show_starred(self) -> None:
        self.set_star_filter(True)

    def set_star_filter(self, starred_only: bool) -> None:
        self.filter_starred_only = starred_only
        self.btn_all.setChecked(not starred_only)
        self.btn_starred.setChecked(starred_only)
        self._apply_filter()

    def on_search_changed(self, text: str) -> None:
        self.search_query = text
        self._apply_filter()

    def _update_stats_and_filter_counts(self) -> None:
        items = self.manager.get_items()
        total_items = len(items)
        total_starred = sum(1 for item in items if item.starred)
        self.btn_all.setText(self.tr('Tất cả  {0}').format(total_items))
        self.btn_starred.setText(self.tr('Đã gắn sao  {0}').format(total_starred))
        self.stats_lbl.setText(
            self.tr('{0} thư mục  ·  {1} gắn sao').format(total_items, total_starred)
        )

    def refresh_list(self) -> None:
        """Rebuild the rows from history, grouped as starred then recent.

        Only list mutations (open, star, remove, clear) rebuild; search and the
        star filter just toggle row visibility in :meth:`_apply_filter`, so
        typing never re-creates widgets or re-reads covers.
        """
        for widget in (*self._cards, *self._group_labels):
            self.cards_layout.removeWidget(widget)
            widget.deleteLater()
        self._cards = []
        self._group_labels = []

        index = 0
        current_group: Optional[bool] = None
        for item_data in self.manager.get_items():
            if item_data.starred != current_group:
                current_group = item_data.starred
                label = QLabel(
                    self.tr('Đã gắn sao') if current_group else self.tr('Gần đây'),
                    self.cards_content,
                )
                label.setObjectName('LauncherGroupLabel')
                label.setProperty('starred_group', current_group)
                self.cards_layout.insertWidget(index, label)
                self._group_labels.append(label)
                index += 1
            card = FolderCardItemWidget(item_data, self.cards_content)
            card.folder_clicked.connect(self.on_select_folder)
            card.star_toggled.connect(self._on_star_toggled)
            card.item_deleted.connect(self._on_item_deleted)
            card.relocate_requested.connect(self._on_relocate_requested)
            self.cards_layout.insertWidget(index, card)
            self._cards.append(card)
            index += 1
        self._apply_filter()

    def _apply_filter(self) -> None:
        # The history manager owns matching rules; rows only mirror the result.
        matches = {
            item.path
            for item in self.manager.get_items(
                filter_starred=self.filter_starred_only,
                query=self.search_query,
            )
        }
        visible_groups = set()
        for card in self._cards:
            show = card.item.path in matches
            card.setVisible(show)
            if show:
                visible_groups.add(card.item.starred)
        for label in self._group_labels:
            label.setVisible(label.property('starred_group') in visible_groups)
        self._update_stats_and_filter_counts()

        visible = self._visible_cards()
        current = next((c for c in visible if c.item.path == self._current_path), None)
        self._set_current(current or (visible[0] if visible else None))

        if visible_groups:
            self.empty_box.hide()
            return
        if self.search_query.strip() and self._cards:
            self.empty_title.setText(self.tr('Không tìm thấy kết quả'))
            self.empty_sub.setText(self.tr('Thử từ khóa khác, hoặc một phần đường dẫn.'))
        elif self.filter_starred_only:
            self.empty_title.setText(self.tr('Chưa có thư mục nào được gắn sao'))
            self.empty_sub.setText(self.tr('Bấm ngôi sao trên một dòng để giữ nó khi dọn dẹp lịch sử.'))
        else:
            self.empty_title.setText(self.tr('Chưa có thư mục nào'))
            self.empty_sub.setText(self.tr('Bấm "Mở thư mục mới…" để bắt đầu dịch.'))
        self.empty_box.show()

    # -------------------------------------------------------------- drag & drop
    @staticmethod
    def _dropped_folder(event: QDropEvent) -> Optional[str]:
        """Folder to open from a drop: the folder itself, or a dropped file's
        folder (dragging a page image opens its chapter)."""
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            return None
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = url.toLocalFile()
            if osp.isdir(path):
                return path
            if osp.isfile(path):
                return osp.dirname(path)
        return None

    def _set_drop_active(self, active: bool) -> None:
        if bool(self.right_panel.property('drop_active')) == active:
            return
        self.right_panel.setProperty('drop_active', active)
        style = self.right_panel.style()
        style.unpolish(self.right_panel)
        style.polish(self.right_panel)
        self.title_lbl.setText(
            self.tr('Thả thư mục vào đây để mở') if active
            else self.tr('Chọn chapter để tiếp tục dịch')
        )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._dropped_folder(event) is None:
            event.ignore()
            return
        self._set_drop_active(True)
        event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._set_drop_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drop_active(False)
        folder = self._dropped_folder(event)
        if folder is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.on_select_folder(folder)

    # ------------------------------------------------------------ keyboard rows
    def _visible_cards(self) -> List[FolderCardItemWidget]:
        return [card for card in self._cards if not card.isHidden()]

    def _set_current(self, card: Optional[FolderCardItemWidget]) -> None:
        for other in self._cards:
            if other is not card:
                other._set_style_state('current', False)
        self._current_path = card.item.path if card is not None else None
        if card is not None:
            card._set_style_state('current', True)
            self.scroll_area.ensureWidgetVisible(card, 0, 8)

    def _move_current(self, step: int) -> None:
        visible = self._visible_cards()
        if not visible:
            return
        index = next((i for i, c in enumerate(visible) if c.item.path == self._current_path), -1)
        index = min(max(index + step, 0), len(visible) - 1)
        self._set_current(visible[index])

    def _activate_current(self) -> None:
        current = next((c for c in self._visible_cards() if c.item.path == self._current_path), None)
        if current is not None:
            current.activate()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # The search box ignores Up/Down, so they arrive here while typing.
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._move_current(-1 if key == Qt.Key.Key_Up else 1)
            event.accept()
            return
        super().keyPressEvent(event)

    # ----------------------------------------------------------------- window

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is None:
            screen = QApplication.primaryScreen()
            if screen:
                geo = self.frameGeometry()
                geo.moveCenter(screen.geometry().center())
                self.move(geo.topLeft())
        if not getattr(self, '_fade_in_started', False):
            self._fade_in_started = True
            self.search_input.setFocus()
            self.setWindowOpacity(0.0)
            self._fade_anim = QPropertyAnimation(self, b"windowOpacity")
            self._fade_anim.setDuration(140)
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim.start()

    def _can_drag_title(self, watched: QWidget) -> bool:
        interactive = (
            getattr(self, 'close_button', None),
            getattr(self, 'browse_btn', None),
            getattr(self, 'clear_btn', None),
            getattr(self, 'search_input', None),
            getattr(self, 'btn_all', None),
            getattr(self, 'btn_starred', None),
        )
        for w in interactive:
            if w is not None and (watched is w or w.isAncestorOf(watched)):
                return False
        if hasattr(self, 'scroll_area') and (watched is self.scroll_area or self.scroll_area.isAncestorOf(watched)):
            return False
        return (
            (hasattr(self, 'title_bar') and (watched is self.title_bar or self.title_bar.isAncestorOf(watched)))
            or (hasattr(self, 'left_sidebar') and (watched is self.left_sidebar or self.left_sidebar.isAncestorOf(watched)))
        )

    def _dismiss_transient_window(self) -> None:
        self.reject()

    def _preserve_on_outside_click(self) -> bool:
        return self.parentWidget() is None

    def on_select_folder(self, folder_path: str) -> None:
        self.selected_folder = folder_path
        self.hide()
        QApplication.processEvents()
        self.accept()

    def reject(self) -> None:
        self.hide()
        QApplication.processEvents()
        super().reject()

    def _on_star_toggled(self, folder_path: str, starred: bool) -> None:
        self.manager.set_star(folder_path, starred)
        # Rebuild so the row moves to its group; covers come from the cache.
        self.refresh_list()

    def _on_item_deleted(self, folder_path: str) -> None:
        self.manager.remove(folder_path)
        self.refresh_list()

    def _on_relocate_requested(self, folder_path: str) -> None:
        # Start from the nearest folder that still exists, usually the series
        # folder the chapter was moved out of or renamed inside.
        start_dir = osp.dirname(folder_path)
        while start_dir and not osp.isdir(start_dir) and osp.dirname(start_dir) != start_dir:
            start_dir = osp.dirname(start_dir)
        new_path = QFileDialog.getExistingDirectory(
            self,
            self.tr('Tìm lại thư mục: {0}').format(osp.basename(folder_path)),
            start_dir if osp.isdir(start_dir) else '',
        )
        if new_path and osp.isdir(new_path):
            self.manager.relocate(folder_path, new_path)
            self.refresh_list()

    def on_clear_history(self) -> None:
        self.manager.clear_history()
        self.refresh_list()

    def on_browse_folder(self) -> None:
        recent_items = self.manager.get_items()
        initial_dir = recent_items[0].path if recent_items and recent_items[0].exists else None
        folder_path = QFileDialog.getExistingDirectory(
            self,
            self.tr('Chọn thư mục truyện'),
            initial_dir or '',
        )
        # The main window records history once the project has loaded, so the
        # folder is not scanned here a second time.
        if folder_path and osp.isdir(folder_path):
            self.on_select_folder(folder_path)

    def closeEvent(self, event) -> None:
        if self.fox_movie:
            try:
                self.fox_movie.stop()
            except Exception:
                pass
        super().closeEvent(event)
