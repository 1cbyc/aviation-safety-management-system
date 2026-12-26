import os
import uuid
from functools import lru_cache

from flask import Blueprint, current_app, render_template, request, send_from_directory
from werkzeug.utils import secure_filename

from src.analysis import analyse
from src.data_ingestion import load_data
from src.data_preprocessing import ReportError, prepare_reports
from src.visualization import plot_safety_trends

main = Blueprint('main', __name__)

EXAMPLE_FILE = os.path.join(os.path.dirname(__file__), 'static', 'example-reports.csv')


@lru_cache(maxsize=1)
def example_results():
    """The example file, run through the same steps as an upload."""
    reports, quality = prepare_reports(load_data(EXAMPLE_FILE))
    return analyse(reports), quality


def upload_page(error=None):
    return render_template('upload.html', error=error, example=example_results()[0]), 400 if error else 200


@main.route('/', methods=['GET', 'POST'])
def upload_file():
    if request.method == 'GET':
        return upload_page()

    file = request.files.get('file')
    if file is None or file.filename == '':
        return upload_page('Choose a CSV file to upload.')

    # a unique id, so two uploads with the same name never overwrite each other
    upload_id = uuid.uuid4().hex
    safe_name = secure_filename(file.filename) or 'upload.csv'
    file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f'{upload_id}_{safe_name[-100:]}')
    file.save(file_path)

    try:
        reports, quality = prepare_reports(load_data(file_path))
    except ReportError as e:
        os.remove(file_path)
        return upload_page(str(e))

    results = analyse(reports)
    plot_filename = f'safety_trends_{upload_id}.png'
    plot_safety_trends(results['trends'], os.path.join(current_app.config['PLOTS_FOLDER'], plot_filename))

    return render_template('results.html', filename=file.filename, results=results,
                           quality=quality, plot_filename=plot_filename)


@main.route('/example')
def example():
    results, quality = example_results()
    return render_template('results.html', filename='example-reports.csv', results=results,
                           quality=quality, is_example=True)


@main.route('/download/<filename>')
def download_file(filename):
    return send_from_directory(current_app.config['PLOTS_FOLDER'], filename)
