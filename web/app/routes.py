import io
import os
from functools import lru_cache

from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for

from src.analysis import analyse
from src.data_ingestion import load_data
from src.data_preprocessing import ReportError, prepare_reports
from src.visualization import plot_safety_trends

from . import store
from .auth import signed_in

main = Blueprint('main', __name__)

EXAMPLE_FILE = os.path.join(os.path.dirname(__file__), 'static', 'example-reports.csv')


@lru_cache(maxsize=1)
def example_results():
    """The example file, run through the same steps as an upload."""
    reports, quality = prepare_reports(load_data(EXAMPLE_FILE))
    return analyse(reports), quality


def home_page(error=None):
    saved = store.get_reports(g.user['organisation_id']) if g.user else []
    return render_template('home.html', error=error, saved=saved,
                           example=example_results()[0]), 400 if error else 200


@main.route('/')
def home():
    return home_page()


@main.route('/', methods=['POST'])
@signed_in
def upload_file():
    file = request.files.get('file')
    if file is None or file.filename == '':
        return home_page('Choose a CSV file to upload.')
    content = file.read()
    try:
        results = analyse(prepare_reports(load_data(io.BytesIO(content)))[0])
    except ReportError as e:
        return home_page(str(e))
    report_id = store.save_report(g.user['organisation_id'], file.filename[-200:], content, results)
    return redirect(url_for('main.report', report_id=report_id))


def open_report(report_id):
    saved = store.get_report(g.user['organisation_id'], report_id)
    if saved is None:
        abort(404, "This report doesn't exist, or it has been deleted.")
    reports, quality = prepare_reports(load_data(io.BytesIO(saved['content'])))
    return saved, analyse(reports), quality


@main.route('/reports/<report_id>')
@signed_in
def report(report_id):
    saved, results, quality = open_report(report_id)
    return render_template('results.html', filename=saved['filename'], report_id=report_id,
                           results=results, quality=quality)


@main.route('/reports/<report_id>/chart.png')
@signed_in
def chart(report_id):
    image = io.BytesIO()
    plot_safety_trends(open_report(report_id)[1]['trends'], image)
    image.seek(0)
    return send_file(image, mimetype='image/png', download_name='incidents-per-month.png', max_age=0)


@main.route('/reports/<report_id>/delete', methods=['POST'])
@signed_in
def delete_report(report_id):
    if not store.delete_report(g.user['organisation_id'], report_id):
        abort(404, 'This report has already been deleted.')
    flash('Report deleted.')
    return redirect(url_for('main.home'))


@main.route('/example')
def example():
    results, quality = example_results()
    return render_template('results.html', filename='example-reports.csv', results=results,
                           quality=quality, is_example=True)
