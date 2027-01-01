#!/usr/bin/env python3
"""批量头像匹配测试：python3 tools/test_avatar_batch.py"""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import avatar_batch as ab


class MatchingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (ab.ROOT / 'merged' / 'person').is_dir():
            import build
            build.build()
        people, merged = ab.load_catalog()
        cls.people = people
        cls.m = ab.Matcher(people, merged)

    def check(self, filename, status, person=None, kind=None):
        r = self.m.match(filename)
        self.assertEqual(r['status'], status, (filename, r))
        if person is not None:
            self.assertEqual(r['person'], person, (filename, r))
        if kind is not None:
            self.assertEqual(r['match_type'], kind, (filename, r))
        return r

    def test_names(self):
        self.check('刘备.jpg', 'auto', 'P0001', '姓名')
        self.check('P0003.png', 'auto', 'P0003', '编号')
        self.check('p0003.PNG', 'auto', 'P0003', '编号')
        self.check('Ｐ０００３.png', 'auto', 'P0003', '编号')
        for f in ['马忠（吴）.jpg', '马忠(吴).jpg', '马忠-吴.jpg', '马忠－吴.webp', '马忠【吴】.jpg']:
            self.check(f, 'auto', 'P1210', '姓名')
        self.check('曹璜.jpg', 'auto', 'P0251', '姓名')
        self.assertEqual(self.m.match('曹璜.jpg')['level'], '原名')

    def test_aliases(self):
        r = self.check('孔明.jpg', 'auto', 'P0005', '别名')
        self.assertTrue(r['alias'])
        self.check('玄德.jpeg', 'auto', 'P0001', '别名')
        self.check('主公.jpg', 'unmatched')

    def test_ambiguous(self):
        r = self.check('马忠.jpg', 'confirm')
        self.assertEqual(r['candidates'], ['P0074', 'P1210'])
        r = self.check('刘氏.jpg', 'confirm')
        self.assertEqual(set(r['candidates']), {'P0219', 'P1220', 'P1221'})

        aliases = {}
        for p in self.people:
            for a in p['aliases']:
                aliases.setdefault(a, set()).add(p['id'])
        shared = [a for a, ids in aliases.items()
                  if len(ids) > 1 and self.m.match(a + '.jpg')['match_type'] == '别名']
        self.assertTrue(shared, '真实数据中应存在多人共用的别名')
        for a in shared:
            r = self.m.match(a + '.jpg')
            self.assertEqual(r['status'], 'confirm', a)

    def test_unmatched(self):
        self.check('不存在的人.jpg', 'unmatched')
        self.check('P9999.png', 'unmatched')

    def test_normalization(self):
        for f in ['刘备 (1).jpg', '刘备_1.jpg', '刘备（2）.jpg', '  刘备  .jpg',
                  '刘备.JPG', 'Ｐ0001.jpg'.replace('Ｐ0001', '刘备'), '头像/刘备.webp',
                  '刘备 (1)_2.gif', '刘备_10.png']:
            self.check(f, 'auto', 'P0001', '姓名')
        self.check('马忠（吴） (1).JPG', 'auto', 'P1210')

    def test_priority(self):
        people = [
            {'id': 'P0001', 'name': '甲', 'ai_name': '甲', 'aliases': ['乙', 'P0002']},
            {'id': 'P0002', 'name': '乙', 'ai_name': '旧乙', 'aliases': []},
            {'id': 'P0003', 'name': '丙', 'ai_name': '乙', 'aliases': ['旧乙']},
        ]
        m = ab.Matcher(people)
        self.assertEqual(m.match('乙.jpg')['person'], 'P0002')
        self.assertEqual(m.match('P0002.jpg')['person'], 'P0002')
        self.assertEqual(m.match('旧乙.jpg')['person'], 'P0002')

    def test_conflicts(self):
        names = ['刘备.jpg', 'P0001.png', '玄德.JPG', '马忠.jpg', '不存在的人.jpg']
        rows = [self.m.match(n) for n in names]
        self.assertEqual(ab.find_conflicts(rows), {'P0001': [0, 1, 2]})
        rows[1]['skip'] = True
        rows[2]['skip'] = True
        self.assertEqual(ab.find_conflicts(rows), {})

    def test_formats(self):
        for ext in ['jpg', 'jpeg', 'png', 'webp', 'gif', 'JPG', 'bmp', 'tiff', 'svg']:
            self.assertTrue(ab.supported('刘备.' + ext), ext)
        self.assertFalse(ab.supported('说明.txt'))
        self.assertFalse(ab.supported('Thumbs.db'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
