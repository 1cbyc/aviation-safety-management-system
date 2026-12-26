"""Run from any folder with: python -m unittest discover -s web/tests"""
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest

WEB = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, WEB)

from app import create_app


class WebTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = create_app()
        app.config.update(TESTING=True, UPLOAD_FOLDER=folder.name, PLOTS_FOLDER=folder.name)
        self.folder = folder.name
        self.client = app.test_client()

    def upload(self, content, name='reports.csv'):
        if isinstance(content, str):
            content = content.encode()
        response = self.client.post('/', data={'file': (io.BytesIO(content), name)})
        return response, re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', response.get_data(as_text=True)))

    def test_starts_from_either_folder(self):
        for cwd, code in [(WEB, 'import run'), (os.path.dirname(WEB), 'import web.run as run'),
                          (os.path.dirname(WEB), 'import runpy; runpy.run_path("web/run.py")')]:
            done = subprocess.run([sys.executable, '-c', code], cwd=cwd, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_chart_is_served_and_uploads_do_not_overwrite_each_other(self):
        images = []
        for day in ('2024-01-01', '2024-05-01'):
            response, _ = self.upload(f'date\n{day}\n')
            url = re.search(r'href="(/download/[^"]+)"', response.get_data(as_text=True))[1]
            with self.client.get(url) as image:
                self.assertEqual((image.status_code, image.content_type), (200, 'image/png'))
            images.append(url)
        self.assertNotEqual(*images)

    def test_breakdowns(self):
        response, text = self.upload('Incident Date,EventType,Location,Severity\n'
                                     '2024-01-10,Incident,Lagos,Minor\n2024-01-11,Accident,Abuja,Critical\n'
                                     '2024-03-12,Incident, lagos ,minor\n2024-03-13,Incident,,Major\n')
        self.assertEqual(response.status_code, 200)
        for expected in ('4 incidents', 'Critical 1 25%', 'Minor 2 50%', 'Lagos 2 50% 0 0 2',
                         'Not recorded 1 25% 0 1 0', 'Event type Total Share Critical Major Minor',
                         'Incident 3 75% 0 1 2', 'Accident 1 25% 1 0 0'):
            self.assertIn(expected, text)
        self.assertLess(text.index('Critical 1'), text.index('Minor 2'))

    def test_missing_columns_and_dropped_rows_are_reported(self):
        _, text = self.upload('date,severity\n2024-01-01,low\n2024-01-01,low\nnonsense,high\n,high\n')
        for expected in ('1 incident,', 'duplicate rows left out: 1', 'unreadable: 2',
                         'No event type column', 'No location column'):
            self.assertIn(expected, text)

    def test_date_formats(self):
        for value, first in [('31/01/2024', '31 Jan 2024'), ('01/31/2024', '31 Jan 2024'),
                             ('03/04/2024', '03 Apr 2024'), ('10 Jan 2024', '10 Jan 2024'),
                             ('20240110', '10 Jan 2024'), ('2024-01-10T23:00:00Z', '10 Jan 2024')]:
            _, text = self.upload(f'date\n{value}\n')
            self.assertIn(first + ' to', text, value)

    def test_months_without_incidents_count_as_zero(self):
        from src.analysis import get_safety_trends
        import pandas as pd
        trends = get_safety_trends(pd.DataFrame({'incident_date': pd.to_datetime(['2024-01-05', '2024-04-05'])}))
        self.assertEqual(trends.tolist(), [1, 0, 0, 1])

    def test_bad_files_get_a_clear_message_and_are_not_kept(self):
        for content, message in [('', 'file is empty'), ('a,b\n1,2\n', 'No date column'),
                                 ('date\nnever\n', 'No usable dates'), ('date\n', 'No usable dates'),
                                 (bytes(range(256)) * 20, '')]:
            response, text = self.upload(content)
            self.assertEqual(response.status_code, 400, text)
            self.assertIn(message, text)
        self.assertEqual(os.listdir(self.folder), [])
        self.assertEqual(self.client.post('/').status_code, 400)

    def test_chart_draws_one_block_per_incident_until_there_are_too_many(self):
        response, _ = self.upload('date,severity\n2024-01-01,Minor\n2024-01-02,Minor\n2024-03-01,Critical\n')
        self.assertEqual(response.data.count(b'<i class="sev-6"></i>'), 3)  # two blocks and the key
        response, text = self.upload('date,location\n' + ''.join(f'2024-01-01,Gate {n}\n' for n in range(30)))
        self.assertEqual(response.data.count(b'solid'), 1)
        self.assertIn('January 2024: 30', text)

    def test_lettered_severities_keep_their_order(self):
        _, text = self.upload('date,severity,type\n2024-01-01,C,x\n2024-01-02,C,x\n2024-01-03,A,x\n2024-01-04,B,x\n')
        self.assertIn('Total Share A B C', text)

    def test_example_page(self):
        response = self.client.get('/example')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'These reports are made up', response.data)

    def test_file_contents_are_escaped(self):
        response, _ = self.upload('date,location\n2024-01-01,<script>x</script>\n')
        self.assertNotIn(b'<script>', response.data)

    def test_excel_windows_encoding(self):
        _, text = self.upload('date,location\n2024-01-01,Málaga\n'.encode('cp1252'))
        self.assertIn('Málaga', text)


if __name__ == '__main__':
    unittest.main()
