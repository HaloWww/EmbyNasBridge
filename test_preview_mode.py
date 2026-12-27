import unittest
from copy import deepcopy
from preview_mode import configure, FLAG


class Tests(unittest.TestCase):
    def setUp(self):
        self.opts = {'EnableChapterImageExtraction': True, FLAG: True, 'interval': 10, 'extra': [1]}
        self.v = {'ItemId': '1', 'Locations': ['/movies'], 'LibraryOptions': deepcopy(self.opts)}
        self.tasks = [{'Key': 'RefreshChapterImages', 'State': 'Idle', 'Triggers': [{'Type': 'DailyTrigger'}]}]
        self.posts = []

    def api(self, path, data=None):
        if path == 'Library/VirtualFolders':
            return [deepcopy(self.v), {'Locations': ['/movies2']}]
        if path == 'ScheduledTasks':
            return self.tasks
        self.assertEqual(path, 'Library/VirtualFolders/LibraryOptions')
        self.assertEqual(data['Id'], '1')
        self.posts.append(data)
        self.v['LibraryOptions'] = data['LibraryOptions']

    def test_switch(self):
        self.assertEqual(configure(self.api, '/movies', 'check', '1'), (True, False))
        self.assertFalse(self.posts)
        self.assertEqual(configure(self.api, '/movies', 'scheduled', '1'), (False, True))
        self.assertEqual(self.v['LibraryOptions'], dict(self.opts, **{FLAG: False}))
        self.assertEqual(configure(self.api, '/movies', 'scheduled', '1'), (False, False))
        self.assertEqual(len(self.posts), 1)
        configure(self.api, '/movies', 'scan', '1')
        self.assertEqual(self.v['LibraryOptions'], self.opts)

    def test_guards(self):
        for path, key in [('/movies', '2'), ('/movie', '1')]:
            self.assertRaises(ValueError, configure, self.api, path, 'scheduled', key)
        self.tasks[0]['State'] = 'Running'
        self.assertRaises(ValueError, configure, self.api, '/movies', 'scheduled', '1')
        self.tasks.clear()
        self.assertRaises(ValueError, configure, self.api, '/movies', 'scheduled', '1')
        self.assertFalse(self.posts)

    def test_weekly(self):
        self.tasks[0]['Triggers']=[{'Type':'WeeklyTrigger'}]
        self.assertEqual(configure(self.api,'/movies','scheduled','1'),(False,True))
        self.tasks.clear()
        self.assertEqual(configure(self.api,'/movies','check','1'),(False,False))

    def test_verify(self):
        def ignored(path, data=None):
            if data is None:
                return self.api(path)
        self.assertRaises(ValueError, configure, ignored, '/movies', 'scheduled', '1')


if __name__ == '__main__':
    unittest.main()
