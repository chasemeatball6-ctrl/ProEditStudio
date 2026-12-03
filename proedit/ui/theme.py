"""Dark charcoal theme with purple / electric-blue accents."""

BG0 = "#141418"      # deepest
BG1 = "#1B1B21"      # panels
BG2 = "#23232B"      # widgets
BG3 = "#2E2E38"      # hover / headers
BORDER = "#34343F"
TEXT = "#E6E6EE"
TEXT_DIM = "#9A9AAA"
PURPLE = "#8B5CF6"
PURPLE_D = "#6D3FE0"
BLUE = "#22D3EE"
BLUE_D = "#0EA5E9"
RED = "#F43F5E"
GREEN = "#22C55E"
YELLOW = "#FACC15"

CLIP_VIDEO = "#5B3FD1"
CLIP_AUDIO = "#0E7490"
CLIP_IMAGE = "#7C3AED"
CLIP_TITLE = "#BE185D"
CLIP_SEQ = "#B45309"
CLIP_MULTICAM = "#15803D"

QSS = f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial; font-size: 9.5pt; }}
QMainWindow, QWidget {{ background: {BG1}; color: {TEXT}; }}
QMainWindow::separator {{ background: {BG0}; width: 4px; height: 4px; }}
QMainWindow::separator:hover {{ background: {PURPLE}; }}
QDockWidget {{ color: {TEXT}; titlebar-close-icon: none; }}
QDockWidget::title {{ background: {BG0}; padding: 5px 8px; border-bottom: 2px solid {BG2};
    text-transform: uppercase; font-weight: 600; letter-spacing: 1px; }}
QMenuBar {{ background: {BG0}; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {BG3}; border-radius: 4px; }}
QMenu {{ background: {BG2}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 26px 6px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {PURPLE}; color: white; }}
QMenu::item:disabled {{ color: {TEXT_DIM}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
QToolBar {{ background: {BG0}; border: none; spacing: 4px; padding: 3px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px 8px; color: {TEXT}; }}
QToolButton:hover {{ background: {BG3}; }}
QToolButton:checked {{ background: {PURPLE}; color: white; }}
QToolButton:pressed {{ background: {PURPLE_D}; }}
QPushButton {{ background: {BG3}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px 14px; color: {TEXT}; }}
QPushButton:hover {{ border-color: {PURPLE}; background: #383845; }}
QPushButton:pressed {{ background: {PURPLE_D}; }}
QPushButton:disabled {{ color: {TEXT_DIM}; background: {BG2}; }}
QPushButton:checked {{ background: {PURPLE}; color: white; border-color: {PURPLE}; }}
QPushButton[accent="true"] {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PURPLE}, stop:1 {BLUE_D});
    border: none; color: white; font-weight: 600; }}
QPushButton[accent="true"]:hover {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #9D74FF, stop:1 {BLUE}); }}
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTimeEdit {{
    background: {BG0}; border: 1px solid {BORDER}; border-radius: 5px; padding: 4px 6px; color: {TEXT};
    selection-background-color: {PURPLE}; }}
QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {BLUE}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {BG2}; border: 1px solid {BORDER}; selection-background-color: {PURPLE}; }}
QSlider::groove:horizontal {{ height: 4px; background: {BG3}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PURPLE}, stop:1 {BLUE}); border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::groove:vertical {{ width: 4px; background: {BG3}; border-radius: 2px; }}
QSlider::add-page:vertical {{ background: qlineargradient(x1:0,y1:1,x2:0,y2:0, stop:0 {PURPLE}, stop:1 {BLUE}); border-radius: 2px; }}
QSlider::handle:vertical {{ background: white; width: 14px; height: 8px; margin: 0 -6px; border-radius: 3px; }}
QScrollBar:vertical {{ background: {BG1}; width: 11px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BG3}; min-height: 24px; border-radius: 5px; margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: {PURPLE}; }}
QScrollBar:horizontal {{ background: {BG1}; height: 11px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {BG3}; min-width: 24px; border-radius: 5px; margin: 2px; }}
QScrollBar::handle:horizontal:hover {{ background: {PURPLE}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QTreeWidget, QListWidget, QTableWidget, QTreeView, QListView {{ background: {BG0}; border: 1px solid {BORDER};
    border-radius: 6px; alternate-background-color: {BG1}; outline: 0; }}
QTreeWidget::item, QListWidget::item {{ padding: 3px; border-radius: 4px; }}
QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected {{ background: {PURPLE}; color: white; }}
QTreeWidget::item:hover, QListWidget::item:hover {{ background: {BG3}; }}
QHeaderView::section {{ background: {BG2}; color: {TEXT_DIM}; border: none; padding: 4px; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; top: -1px; }}
QTabBar::tab {{ background: {BG2}; padding: 6px 12px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; color: {TEXT_DIM}; }}
QTabBar::tab:selected {{ background: {BG3}; color: white; border-bottom: 2px solid {BLUE}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {BLUE}; font-weight: 600; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1px solid {BORDER}; background: {BG0}; }}
QCheckBox::indicator:checked {{ background: {PURPLE}; border-color: {PURPLE}; }}
QProgressBar {{ background: {BG0}; border: 1px solid {BORDER}; border-radius: 6px; text-align: center; color: white; height: 16px; }}
QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {PURPLE}, stop:1 {BLUE}); border-radius: 5px; }}
QStatusBar {{ background: {BG0}; color: {TEXT_DIM}; border-top: 1px solid {BORDER}; }}
QToolTip {{ background: {BG2}; color: {TEXT}; border: 1px solid {PURPLE}; padding: 5px; border-radius: 4px; }}
QLabel[dim="true"] {{ color: {TEXT_DIM}; }}
QLabel[heading="true"] {{ font-size: 11pt; font-weight: 600; color: white; }}
QScrollArea {{ border: none; }}
QSplitter::handle {{ background: {BG0}; }}
"""
