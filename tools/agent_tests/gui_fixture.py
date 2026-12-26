"""复用项目原本的离屏窗口测试台。只允许离线模拟数据和私有临时配置。"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import guikit as kit  # noqa: E402


class Window(unittest.TestCase):
    def test_coexist(self):
        root = Path(os.environ['LD_ISOLATED_TEST'])
        self.assertIn(root, Path(kit.BOX).resolve().parents)
        window = kit.start()
        self.assertEqual(kit.APP.platformName(), 'offscreen')
        self.assertTrue(window.isVisible())
        marker = Path(kit.DATA) / 'gui-only.txt'
        marker.write_bytes(b'GUI-only local fixture')
        ready = root / 'gui-pending'
        ready.write_text(kit.BOX, encoding='utf-8')
        ready.rename(root / 'gui-ready')
        kit.spin(until=(root/'agent-downloading').exists, limit=50, why='等待测试传输')
        saved = Path(kit.SAVE) / 'gui-record.txt'
        saved.write_bytes(b'GUI history entry')
        window.history.add_record('gui-sample', '离屏样本', '测试', '', 'https://example.org/gui',
                                  'offline', str(saved), saved.stat().st_size)
        window.settings.save()
        (root/'gui-changed').touch()
        kit.spin(until=(root/'agent-finished').exists, limit=60, why='等待完成')
        self.assertEqual(marker.read_bytes(), b'GUI-only local fixture')
        self.assertEqual(saved.read_bytes(), b'GUI history entry')
        with window.history._lock:
            self.assertEqual(window.history.conn.execute('SELECT COUNT(*) FROM downloads').fetchone()[0], 1)
        # 助手的记录只在自己的 ai 文件夹里，不和软件的数据混在一起
        self.assertLessEqual({p.parent.name for p in Path(kit.BOX).rglob('agent.db')}, {'ai'})
        self.assertFalse(kit.OPENED)
        kit.clean('离屏共存检查')


if __name__ == '__main__':
    kit.main()
