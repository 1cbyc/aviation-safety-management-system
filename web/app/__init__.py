import os
import sys
from datetime import timedelta

from flask import Flask, g, render_template
from werkzeug.exceptions import HTTPException

# Add the 'web' directory to sys.path so that `src` can be imported
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


def create_app(data_folder=None):
    app = Flask(__name__)

    from . import store
    from .auth import auth, csrf_token
    from .incidents import incidents
    from .routes import main

    site_url = os.environ.get('ASMS_URL', 'http://127.0.0.1:5000').rstrip('/')
    data_folder = data_folder or os.environ.get('ASMS_DATA') or os.path.join(app.root_path, '..', 'instance')
    app.config.update(
        SITE_URL=site_url,
        DATA_FOLDER=os.path.abspath(data_folder),
        SECRET_KEY=store.prepare(data_folder),
        SESSION_COOKIE_SECURE=site_url.startswith('https://'),
        SESSION_COOKIE_SAMESITE='Lax',
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        MAX_CONTENT_LENGTH=20 * 1024 * 1024,
    )
    app.teardown_appcontext(store.close_db)
    app.register_blueprint(auth)
    app.register_blueprint(incidents)
    app.register_blueprint(main)

    # changes with the stylesheet, so browsers and the CDN never show an old one
    css_version = int(os.path.getmtime(os.path.join(app.static_folder, 'css', 'asms.css')))
    app.jinja_env.globals.update(csrf_token=csrf_token, css_version=css_version)

    @app.errorhandler(HTTPException)
    def show_error(error):
        g.setdefault('user', None)
        message = 'That file is too big. The limit is 20 MB.' if error.code == 413 else error.description
        return render_template('error.html', message=message), error.code

    @app.after_request
    def add_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'")
        if 'Cache-Control' not in response.headers:
            response.headers['Cache-Control'] = 'no-store'
        return response

    return app
