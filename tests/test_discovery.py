import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtCore import QTimer, QSettings
from PyQt6.QtWidgets import QApplication, QPushButton, QLabel, QComboBox
from tempfile import TemporaryDirectory
from luma import Window, Client
from discovery import formats, progress, programme, trailer, library_rows

APP = QApplication.instance() or QApplication([])


class MetadataTests(unittest.TestCase):
    def test_rewatch_and_completion(self):
        self.assertEqual(progress(dict(flaggedWatched=True, timeOffset=20, duration=100)), .2)
        self.assertEqual(progress(dict(timeOffset=95, duration=100)), 1)
        self.assertEqual(progress(dict(timeOffset='nan', duration=0)), 0)

    def test_provider_formats(self):
        self.assertEqual(formats(dict(name='4K HDR', quality='HD')), '')
        self.assertEqual(formats(dict(height=2160, hdr=True, dolbyVision=True)), '4K · Dolby Vision')

    def test_trailer_ids_only(self):
        self.assertIsNone(trailer(dict(trailers=[dict(source='https://invalid')])))
        self.assertTrue(trailer(dict(trailerStreams=[dict(ytId='abc-123_XYZ')])).endswith('abc-123_XYZ'))

    def test_unordered_guide(self):
        items = [dict(title='Later', start=1700004000000),
                 dict(title='Next', start=1700002000),
                 dict(title='On air', start='2023-11-14T22:13:20Z', end=1700002000)]
        now, upcoming = programme(dict(epg=dict(schedule=items)), 1700000100)
        self.assertTrue(now.endswith('On air'))
        self.assertTrue(upcoming.endswith('Next'))
        self.assertEqual(programme(dict(epg=dict(now=dict(title='A'), next=dict(name='B')))), ('A', 'B'))
        self.assertEqual(programme(dict(schedule=[None, {}])), ('', ''))

    def test_saved_and_in_progress(self):
        saved = [dict(type='movie'), dict(type='series', state=dict(timesWatched=1))]
        client = Mock()
        client.library.side_effect = [saved, [saved[1]]]
        sections = dict(library_rows(client))
        self.assertEqual(sections['Watchlist'], saved[:1])
        self.assertEqual(sections['Series'], sections['Continue watching'])


class InteractionTests(unittest.TestCase):
    def setUp(self):
        with patch.object(Window, 'work'):
            self.window = Window(preview=True)
        self.addCleanup(self.window.close)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window.settings = QSettings(folder.name+'/test.ini', QSettings.Format.IniFormat)

    def test_guide_toggle(self):
        w = self.window
        w.guide({'fixture':dict(name='Channel', now=dict(title='News'))})
        self.assertTrue(any('News' in label.text() for label in w.root.findChildren(QLabel)))
        next(b for b in w.root.findChildren(QPushButton) if b.text() == '☆').click()
        self.assertEqual(w.settings.value('liveFavourites', type=list), ['fixture'])
        w.root.findChild(QComboBox).setCurrentIndex(1)
        self.assertTrue(any(b.text() == '★' for b in w.root.findChildren(QPushButton)))

    def test_oled_and_cancel_autoplay(self):
        self.window.settings_page()
        self.window.root.findChild(QComboBox).setCurrentText('Cinema OLED')
        self.assertEqual(self.window.settings.value('theme'), 'Cinema OLED')
        QTimer.singleShot(1, lambda: APP.activeModalWidget().reject())
        self.assertFalse(self.window.confirm_next(dict(title='Next episode')))
