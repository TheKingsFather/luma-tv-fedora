import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QApplication, QWidget
from player import Player
from player_view import PlaybackView

APP = QApplication.instance() or QApplication([])


class Surface(QWidget):
    failure = pyqtSignal(str)

    def __init__(self, player, parent):
        super().__init__(parent)


class SeekTests(unittest.TestCase):
    def test_preview_does_not_follow_the_next_title(self):
        player = Player()
        with patch('player_view.VideoSurface', Surface):
            view = PlaybackView(player, 'Movie', *[Mock() for _ in range(6)])
        self.addCleanup(view.close)
        player.duration = 100
        view.frames[50] = QPixmap(160, 90)
        view.preview_seek(view.seek.width() / 2)
        self.assertFalse(view.thumbnail.pixmap().isNull())
        self.assertEqual(view.preview_time.text(), '0:50')
        view.preview_seek(0)
        self.assertTrue(view.thumbnail.isHidden())
        player.stop()
        self.assertFalse(view.frames)
        self.assertTrue(view.thumbnail.pixmap().isNull())
        self.assertTrue(view.preview.isHidden())
