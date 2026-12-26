"""Run from any folder with: python -m unittest discover -s web/tests"""
import gzip
import hashlib
import http.server
import io
import json
import os
import re
import smtplib
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

WEB = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, WEB)

from app import create_app, incident_store, mail, risk, store


class WebTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(folder.name)
        self.client = self.member(self.link('Lagos Air'), 'owner@lagos.example')

    def link(self, organisation):
        with self.app.app_context():
            return '/join/' + store.create_link(store.create_organisation(organisation))

    def post(self, client, url, **data):
        """Posts a form the way a browser does, with the token from a page it has seen."""
        client.get('/login')
        with client.session_transaction() as session:
            data['csrf'] = session.setdefault('csrf', 'test')
        return client.post(url, data=data)

    def member(self, link, email, password='correct horse'):
        client = self.app.test_client()
        self.assertEqual(self.post(client, link, email=email, password=password).status_code, 302)
        return client

    def saved(self):
        with self.app.app_context():
            return store.get_db().execute('SELECT id FROM reports').fetchall()

    def upload(self, content, name='reports.csv', client=None):
        client = client or self.client
        if isinstance(content, str):
            content = content.encode()
        response = self.post(client, '/', file=(io.BytesIO(content), name))
        if response.status_code == 302:
            self.address = response.location
            response = client.get(response.location)
        return response, re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', response.get_data(as_text=True)))

    def test_starts_from_either_folder(self):
        for cwd, code in [(WEB, 'import run'), (os.path.dirname(WEB), 'import web.run as run'),
                          (os.path.dirname(WEB), 'import runpy; runpy.run_path("web/run.py")')]:
            done = subprocess.run([sys.executable, '-c', code], cwd=cwd, env={**os.environ, 'ASMS_DATA': self.app.config['DATA_FOLDER']},
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_chart_is_served_and_uploads_do_not_overwrite_each_other(self):
        images = []
        for day in ('2024-01-01', '2024-05-01'):
            response, _ = self.upload(f'date\n{day}\n')
            url = re.search(r'href="(/reports/[^"]+png)"', response.get_data(as_text=True))[1]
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
        self.assertEqual(self.saved(), [])
        self.assertEqual(self.post(self.client, '/').status_code, 400)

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

    def test_visitors_cannot_upload_or_open_reports(self):
        self.upload('date\n2024-01-01\n')
        visitor = self.app.test_client()
        self.assertEqual(visitor.get('/').status_code, 200)
        self.assertNotIn(b'type="file"', visitor.get('/').data)
        self.assertEqual(self.post(visitor, '/', file=(io.BytesIO(b'date\n2024-01-01\n'), 'a.csv')).location, '/login')
        for url in (self.address, self.address + '/chart.png', '/team'):
            self.assertEqual(visitor.get(url).location, '/login')
        self.assertEqual(len(self.saved()), 1)

    def test_organisations_cannot_reach_each_others_reports(self):
        self.upload('date\n2024-01-01\n', 'lagos-only.csv')
        other = self.member(self.link('Abuja Air'), 'owner@abuja.example')
        self.assertNotIn(b'lagos-only', other.get('/').data)
        self.assertEqual(other.get(self.address).status_code, 404)
        self.assertEqual(other.get(self.address + '/chart.png').status_code, 404)
        self.assertEqual(self.post(other, self.address + '/delete').status_code, 404)
        self.assertEqual(self.client.get(self.address).status_code, 200)

    def test_reports_can_be_reopened_and_deleted(self):
        self.upload('date\n2024-01-01\n', 'march.csv')
        self.assertIn(b'march.csv', self.client.get('/').data)
        self.assertEqual(self.post(self.client, self.address + '/delete').status_code, 302)
        self.assertEqual(self.client.get(self.address).status_code, 404)
        self.assertEqual(self.saved(), [])

    def test_links_work_once_and_expire(self):
        link = self.link('Kano Air')
        self.member(link, 'a@kano.example')
        self.assertEqual(self.client.get(link).status_code, 404)
        expired = self.link('Jos Air')
        with self.app.app_context():
            store.get_db().execute('UPDATE links SET expires = 1')
        self.assertEqual(self.client.get(expired).status_code, 404)

    def test_joining_needs_a_new_email_and_a_long_password(self):
        link, visitor = self.link('Kano Air'), self.app.test_client()
        for email, password in [('OWNER@lagos.example', 'correct horse'), ('a@kano.example', 'short'), ('nope', 'correct horse')]:
            self.assertEqual(self.post(visitor, link, email=email, password=password).status_code, 400)
        self.member(link, 'a@kano.example')

    def test_owner_invites_and_removes_people(self):
        page = self.post(self.client, '/team/invite').get_data(as_text=True)
        colleague = self.member(re.search(r'/join/[\w-]+', page)[0], 'crew@lagos.example')
        self.upload('date\n2024-01-01\n')
        self.assertEqual(colleague.get(self.address).status_code, 200)
        self.assertEqual(self.post(colleague, '/team/invite').status_code, 403)
        self.assertEqual(self.post(colleague, '/team/1/remove').status_code, 403)
        self.assertEqual(self.post(self.client, '/team/1/remove').status_code, 404)  # the owner
        self.assertEqual(self.post(self.client, '/team/2/remove').status_code, 302)
        self.assertEqual(colleague.get(self.address).location, '/login')

    def test_signing_in_and_out(self):
        client = self.app.test_client()
        wrong = self.post(client, '/login', email='owner@lagos.example', password='wrong')
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(self.post(client, '/login', email=' Owner@Lagos.example ', password='correct horse').location, '/incidents')
        self.assertIn(b'Lagos Air', client.get('/').data)
        self.post(client, '/logout')
        self.assertNotIn(b'Lagos Air', client.get('/').data)

    def test_repeated_wrong_passwords_are_blocked_for_known_and_unknown_emails(self):
        for email in ('owner@lagos.example', 'nobody@lagos.example'):
            client = self.app.test_client()
            codes = [self.post(client, '/login', email=email, password='wrong').status_code for _ in range(11)]
            self.assertEqual(codes, [400] * 10 + [429])
        self.assertEqual(self.post(client, '/login', email='owner@lagos.example', password='correct horse').status_code, 429)

    def test_new_password_signs_out_other_browsers(self):
        with self.app.app_context():
            link = '/join/' + store.create_link(1, 1)
        fresh = self.member(link, 'ignored@example.com', 'a brand new one')
        self.assertIn(b'owner@lagos.example', fresh.get('/').data)
        self.assertNotIn(b'owner@lagos.example', self.client.get('/').data)

    def test_changing_a_password(self):
        other = self.app.test_client()
        self.post(other, '/login', email='owner@lagos.example', password='correct horse')
        with self.app.app_context():
            reset = '/join/' + store.create_link(1, 1)
        for current, new in [('wrong', 'a brand new one'), ('correct horse', 'short')]:
            self.assertEqual(self.post(self.client, '/password', current=current, new=new).status_code, 400)
        self.assertEqual(self.post(self.client, '/password', current='correct horse', new='a brand new one').location, '/')
        self.assertIn(b'Password changed', self.client.get('/').data)
        self.assertEqual(other.get('/team').location, '/login')
        self.assertEqual(self.client.get(reset).status_code, 404)
        self.assertEqual(self.post(other, '/login', email='owner@lagos.example', password='correct horse').status_code, 400)
        self.assertEqual(self.post(other, '/login', email='owner@lagos.example', password='a brand new one').location, '/incidents')
        self.assertEqual(self.app.test_client().get('/password').location, '/login')

    def test_forms_without_the_token_are_refused(self):
        for url in ('/', '/login', '/logout', '/team/invite', '/team/2/remove'):
            self.assertEqual(self.client.post(url).status_code, 400, url)

    def test_account_commands(self):
        env = {**os.environ, 'ASMS_DATA': self.app.config['DATA_FOLDER'], 'ASMS_URL': 'https://asms.example'}
        for args, code in [(['invite', 'Kano Air'], 0), (['reset', 'owner@lagos.example'], 0), (['reset', 'no@one'], 1), ([], 1)]:
            done = subprocess.run([sys.executable, os.path.join(WEB, 'manage.py'), *args], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, code, done.stderr)
            if code == 0:
                link = re.fullmatch(r'https://asms\.example(/join/[\w-]+)\n', done.stdout)[1]
                self.assertEqual(self.client.get(link).status_code, 200)


    def reporting_link(self, client=None):
        page = (client or self.client).get('/incidents').get_data(as_text=True)
        return re.search(r'/report/[\w-]+', page)[0]

    def report(self, client=None, **changes):
        form = {'happened': '2024-03-01', 'type': 'Hard landing', 'location': 'Lagos', 'description': 'Heavy touchdown.',
                'reporter': '', **changes}
        return self.post(self.app.test_client(), self.reporting_link(client), **form)

    def test_staff_report_without_an_account(self):
        sent = self.report(description='Heavy <b>touchdown</b>.')
        self.assertIn(b'<strong>1</strong>', sent.data)
        page = self.client.get('/incidents/1').get_data(as_text=True)
        self.assertIn('stay anonymous', page)
        self.assertIn('Heavy &lt;b&gt;touchdown', page)
        self.report(reporter='Ada, ext 12')
        self.assertIn(b'Ada, ext 12', self.client.get('/incidents/2').data)
        for url in ('/incidents', '/incidents/1', '/incidents.csv', '/incidents/analysis', '/actions'):
            self.assertEqual(self.app.test_client().get(url).location, '/login')

    def test_incomplete_reports_are_refused_and_keep_what_was_typed(self):
        for change in ({'happened': ''}, {'happened': '2999-01-01'}, {'description': ' '}, {'type': ''}, {'location': ''}):
            response = self.report(**{'reporter': 'Ada', **change})
            self.assertEqual(response.status_code, 400, change)
            self.assertIn(b'value="Ada"', response.data)
        self.assertIn(b'Open (0)', self.client.get('/incidents').data)

    def test_replacing_the_reporting_link(self):
        old = self.reporting_link()
        self.post(self.client, '/incidents/link')
        self.assertNotEqual(self.reporting_link(), old)
        self.assertEqual(self.app.test_client().get(old).status_code, 404)

    def test_reports_are_limited_per_hour(self):
        with self.app.app_context():
            for _ in range(60):
                incident_store.add_incident(1, '2024-01-01', 't', 'l', 'd', '')
        self.assertEqual(self.report().status_code, 429)

    def test_risk_levels_match_icao(self):
        levels = {'Intolerable': '5A 5B 5C 4A 4B 3A', 'Tolerable': '5D 5E 4C 4D 4E 3B 3C 3D 2A 2B 2C 1A',
                  'Acceptable': '3E 2D 2E 1B 1C 1D 1E'}
        self.assertEqual(sum(len(v.split()) for v in levels.values()), 25)
        for level, indexes in levels.items():
            for index in indexes.split():
                self.assertEqual(risk.get_level(index), level, index)

    def test_an_incident_from_report_to_closed(self):
        self.report()
        def act(path, **data):
            return self.post(self.client, '/incidents/1' + path, **data)
        self.assertIn(b'Assess the risk before', act('/close', note='x').data)
        self.assertEqual(act('/risk', likelihood='9', severity='A').status_code, 400)
        act('/risk', likelihood='4', severity='B')
        self.assertIn(b'intolerable risk can', act('/close', note='x').data)
        act('/risk', likelihood='2', severity='B')
        self.assertEqual(act('/actions', task='Inspect gear', owner='Ada', due='soon').status_code, 400)
        act('/actions', task='Inspect gear', owner='Ada', due='2024-03-05')
        self.assertIn(b'1 overdue', self.client.get('/actions').data)
        self.assertIn(b'Finish the open actions', act('/close', note='x').data)
        act('/actions/1', done='1')
        self.assertIn(b'No open actions', self.client.get('/actions').data)
        self.assertEqual(act('/close', note='').status_code, 400)
        self.assertEqual(act('/close', note='Gear inspected').status_code, 302)
        self.assertEqual(act('/risk', likelihood='1', severity='E').status_code, 400)
        self.assertIn(b'Closed (1)', self.client.get('/incidents').data)
        act('/reopen')
        page = self.client.get('/incidents/1').get_data(as_text=True)
        steps = ['Reopened', 'Closed the incident: Gear inspected', 'Marked an action done', 'Added an action for Ada',
                 '2B, tolerable (was 4B)', '4B, intolerable', 'Reported the incident']
        places = [page.index(step, page.index('History')) for step in steps]
        self.assertEqual(places, sorted(places))

    def test_the_most_pressing_incidents_come_first(self):
        for index in ('1E', '4A', '', '3C'):
            self.report(type='Risk ' + (index or 'unknown'))
            if index:
                self.post(self.client, f'/incidents/{self.latest()}/risk', likelihood=index[0], severity=index[1])
        page = self.client.get('/incidents').get_data(as_text=True)
        self.assertEqual(re.findall(r'>Risk (\w+)</a>', page), ['unknown', '4A', '3C', '1E'])

    def latest(self):
        with self.app.app_context():
            return store.get_db().execute('SELECT MAX(number) FROM incidents').fetchone()[0]

    def test_organisations_cannot_reach_each_others_incidents(self):
        self.report(type='Lagos secret')
        self.post(self.client, '/incidents/1/actions', task='Secret task', owner='Ada', due='2024-03-05')
        other = self.member(self.link('Abuja Air'), 'owner@abuja.example')
        for url in ('/incidents', '/actions', '/incidents.csv'):
            self.assertNotIn(b'ecret', other.get(url).data)
        self.assertEqual(other.get('/incidents/1').status_code, 404)
        self.report(other, type='Abuja one')  # also number 1, in its own organisation
        self.post(other, '/incidents/1/actions/1', done='1')
        self.post(other, '/incidents/1/delete')
        self.assertIn(b'Lagos secret', self.client.get('/incidents/1').data)
        self.assertIn(b'Secret task', self.client.get('/actions').data)

    def test_backups_are_sent_off_the_server_and_failures_are_loud(self):
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                ok = self.headers['Authorization'] == 'Bearer secret'
                if ok:
                    received.append((self.path, body, self.headers['X-SHA256']))
                self.send_response(201 if ok else 403)
                self.end_headers()
                self.wfile.write(json.dumps({'size': len(body)}).encode())

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        data = self.app.config['DATA_FOLDER']
        env = {**os.environ, 'ASMS_DATA': data, 'ASMS_BACKUP_URL': f'http://127.0.0.1:{server.server_port}'}
        with tempfile.TemporaryDirectory() as folder:
            for token, code in [('secret', 0), ('wrong', 1)]:
                with open(os.path.join(data, 'backup-token'), 'w') as f:
                    f.write(token)
                done = subprocess.run([sys.executable, os.path.join(WEB, 'manage.py'), 'backup', folder],
                                      env=env, capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stderr)
            self.assertIn('off-server copy failed', done.stderr)
        (path, body, sha256), = received
        self.assertRegex(path, r'^/asms-\d{8}-\d{6}\.db\.gz$')
        self.assertEqual(hashlib.sha256(body).hexdigest(), sha256)
        self.assertTrue(gzip.decompress(body).startswith(b'SQLite format 3'))

    def test_only_owners_delete_incidents(self):
        self.report()
        page = self.post(self.client, '/team/invite').get_data(as_text=True)
        colleague = self.member(re.search(r'/join/[\w-]+', page)[0], 'crew@lagos.example')
        for url in ('/incidents/1/delete', '/incidents/link'):
            self.assertEqual(self.post(colleague, url).status_code, 403)
        self.assertEqual(self.post(self.client, '/incidents/1/delete').status_code, 302)
        self.assertEqual(self.client.get('/incidents/1').status_code, 404)

    def test_charts_count_identical_incidents_separately(self):
        self.report()
        self.report()
        self.post(self.client, '/incidents/1/risk', likelihood='3', severity='C')
        text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', self.client.get('/incidents/analysis').get_data(as_text=True)))
        self.assertIn('2 incidents', text)
        self.assertIn('Major 1 50%', text)

    def test_csv_export_opens_safely_and_can_be_analysed(self):
        self.report(description='=HYPERLINK("http://bad.example")')
        content = self.client.get('/incidents.csv').data
        self.assertIn(b"'=HYPERLINK", content)
        _, text = self.upload(content)
        self.assertIn('1 incident,', text)

    def test_backups_can_be_restored_and_old_ones_go(self):
        self.report(type='Kept safe')
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as restored:
            for day in range(1, 16):
                open(os.path.join(folder, f'asms-202001{day:02}-000000.db.gz'), 'w').close()
            env = {**os.environ, 'ASMS_DATA': self.app.config['DATA_FOLDER']}
            done = subprocess.run([sys.executable, os.path.join(WEB, 'manage.py'), 'backup', folder],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            saved = sorted(os.listdir(folder))
            self.assertEqual((len(saved), saved[0]), (14, 'asms-20200103-000000.db.gz'))
            path = done.stdout.strip()
            self.assertEqual(os.stat(path).st_mode & 0o077, 0)
            with gzip.open(path) as source, open(os.path.join(restored, 'asms.db'), 'wb') as out:
                out.write(source.read())
            client = create_app(restored).test_client()
            self.assertEqual(self.post(client, '/login', email='owner@lagos.example', password='correct horse').location, '/incidents')
            self.assertIn(b'Kept safe', client.get('/incidents').data)


    def turn_on_email(self):
        with self.app.app_context():
            mail.save_settings({'host': 'mail.example', 'port': 587, 'sender': 'asms@example.com',
                                'username': 'u', 'password': 'p'})

    def send(self, refuse=(), code=451):
        """Sends queued emails to a stand-in server. Returns what it accepted, and the problems."""
        accepted = []

        def send_message(message):
            if message['To'] in refuse:
                raise smtplib.SMTPRecipientsRefused({message['To']: (code, b'refused')})
            accepted.append(message)
        server = mock.Mock(send_message=send_message)
        with self.app.app_context(), mock.patch.object(mail, 'connect', return_value=server):
            return accepted, mail.send_queued()[1]

    def test_nothing_is_queued_until_email_is_set_up(self):
        self.report()
        self.assertNotIn(b'Email alerts', self.client.get('/team').data)
        self.turn_on_email()
        self.assertEqual(self.send(), ([], []))
        self.assertIn(b'Turn off my alerts', self.client.get('/team').data)

    def test_the_safety_team_is_emailed_about_new_incidents(self):
        self.turn_on_email()
        page = self.post(self.client, '/team/invite').get_data(as_text=True)
        colleague = self.member(re.search(r'/join/[\w-]+', page)[0], 'crew@lagos.example')
        self.member(self.link('Abuja Air'), 'owner@abuja.example')
        self.report(type='Bird\r\nBcc: x@bad.example', description='Private details', reporter='Ada')
        sent, _ = self.send()
        self.assertEqual({m['To'] for m in sent}, {'owner@lagos.example', 'crew@lagos.example'})
        self.assertIn('/incidents/1', sent[0].get_content())
        self.assertIsNone(sent[0]['Bcc'])
        for private in ('Private details', 'Ada'):
            self.assertNotIn(private, sent[0].as_string())
        self.assertEqual(self.send(), ([], []))  # only once
        self.post(colleague, '/team/alerts', on='0')
        self.report()
        self.assertEqual([m['To'] for m in self.send()[0]], ['owner@lagos.example'])
        self.post(colleague, '/team/alerts', on='1')
        self.report()
        self.assertEqual(len(self.send()[0]), 2)

    def test_a_refused_email_is_kept_and_does_not_block_others(self):
        self.turn_on_email()
        page = self.post(self.client, '/team/invite').get_data(as_text=True)
        self.member(re.search(r'/join/[\w-]+', page)[0], 'crew@lagos.example')
        self.report()
        sent, problems = self.send(refuse=['owner@lagos.example'])
        self.assertEqual(([m['To'] for m in sent], len(problems)), (['crew@lagos.example'], 1))
        self.assertEqual([m['To'] for m in self.send()[0]], ['owner@lagos.example'])
        self.report()
        self.send(refuse=['owner@lagos.example'], code=554)  # refused for good
        self.assertEqual(self.send(), ([], []))

    def test_overdue_actions_are_listed_in_one_reminder(self):
        self.turn_on_email()
        self.report()
        for task, due in [('Late one', '2024-01-01'), ('Late two', '2024-01-02'), ('Not late', '2999-01-01')]:
            self.post(self.client, '/incidents/1/actions', task=task, owner='Ada', due=due)
        self.send()
        with self.app.app_context():
            self.assertEqual(mail.remind_about_actions(), 1)
        (message,), _ = self.send()
        self.assertEqual(message['Subject'], '2 overdue actions')
        self.assertIn('Late one', message.get_content())
        self.assertNotIn('Not late', message.get_content())

    def test_the_mail_login_is_private(self):
        self.turn_on_email()
        with self.app.app_context():
            self.assertEqual(os.stat(mail.settings_path()).st_mode & 0o077, 0)


if __name__ == '__main__':
    unittest.main()
