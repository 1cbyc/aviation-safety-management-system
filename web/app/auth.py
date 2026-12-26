import hmac
import secrets
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import mail, store

auth = Blueprint('auth', __name__)

MIN_PASSWORD = 10
# checked when the email is unknown, so both cases take the same time
NO_USER_HASH = generate_password_hash(secrets.token_hex(16))


def sign_in(user_id):
    session.clear()
    session.permanent = True
    session['user'] = user_id
    # tied to the password, so changing it signs out every other browser
    session['check'] = store.get_user(user_id)['password_hash'][-16:]


@auth.before_app_request
def load_user():
    g.user = None
    if request.endpoint == 'static':
        return
    if 'user' in session:
        user = store.get_user(session['user'])
        if user and hmac.compare_digest(user['password_hash'][-16:], session.get('check', '')):
            g.user = user
        else:
            session.clear()
    if request.method == 'POST':
        sent = request.form.get('csrf', '')
        if not hmac.compare_digest(sent.encode(), session.get('csrf', '').encode()) or not sent:
            abort(400, 'This page was open too long. Go back, reload it and try again.')


def csrf_token():
    if 'csrf' not in session:
        session['csrf'] = secrets.token_urlsafe(32)
    return session['csrf']


def signed_in(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for('auth.login'))
        return view(*args, **kwargs)
    return wrapped


def owner_only(view):
    @wraps(view)
    @signed_in
    def wrapped(*args, **kwargs):
        if not g.user['is_owner']:
            abort(403, 'Only the owner of your organisation can do this.')
        return view(*args, **kwargs)
    return wrapped


@auth.route('/login', methods=['GET', 'POST'])
def login():
    if g.user:
        return redirect(url_for('incidents.index'))
    if request.method == 'GET':
        return render_template('login.html')

    email, password = request.form.get('email', ''), request.form.get('password', '')
    if store.too_many_failures(email):
        return render_template('login.html', email=email,
                               error='Too many failed attempts. Try again in 15 minutes.'), 429
    user = store.get_user_by_email(email)
    if not check_password_hash(user['password_hash'] if user else NO_USER_HASH, password) or not user:
        store.add_failure(email)
        return render_template('login.html', email=email, error='That email and password don\'t match.'), 400
    store.clear_failures(email)
    sign_in(user['id'])
    return redirect(url_for('incidents.index'))


@auth.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('main.home'))


@auth.route('/join/<token>', methods=['GET', 'POST'])
def join(token):
    link = store.get_link(token)
    if link is None:
        abort(404, 'This link has expired or has already been used. Ask for a new one.')
    if request.method == 'GET':
        return render_template('join.html', link=link)

    email = link['email'] or request.form.get('email', '')
    password = request.form.get('password', '')
    error = None
    if '@' not in email.strip()[1:-1] or len(email) > 254:
        error = 'Enter a valid email address.'
    elif len(password) < MIN_PASSWORD:
        error = f'Use a password of at least {MIN_PASSWORD} characters.'
    elif not link['email'] and store.get_user_by_email(email):
        error = 'An account with that email already exists.'
    user_id = None if error else store.use_link(token, email, password)
    if user_id is None:
        return render_template('join.html', link=link, email=email,
                               error=error or 'This link has already been used.'), 400
    sign_in(user_id)
    return redirect(url_for('incidents.index'))


@auth.route('/password', methods=['GET', 'POST'])
@signed_in
def password():
    if request.method == 'GET':
        return render_template('password.html')

    email, new = g.user['email'], request.form.get('new', '')
    if store.too_many_failures(email):
        return render_template('password.html', error='Too many failed attempts. Try again in 15 minutes.'), 429
    if not check_password_hash(g.user['password_hash'], request.form.get('current', '')):
        store.add_failure(email)
        return render_template('password.html', error="Your current password isn't right."), 400
    if len(new) < MIN_PASSWORD:
        return render_template('password.html',
                               error=f'Use a new password of at least {MIN_PASSWORD} characters.'), 400
    store.set_password(g.user['id'], new)
    store.clear_failures(email)
    sign_in(g.user['id'])
    flash('Password changed. Any other browsers have been signed out.')
    return redirect(url_for('main.home'))


def team_page(**extra):
    return render_template('team.html', members=store.get_members(g.user['organisation_id']),
                           email_ready=mail.get_settings() is not None, alerts=mail.wants_alerts(g.user['id']),
                           **extra)


@auth.route('/team', methods=['GET'])
@signed_in
def team():
    return team_page()


@auth.route('/team/alerts', methods=['POST'])
@signed_in
def alerts():
    on = request.form.get('on') == '1'
    mail.set_alerts(g.user['id'], on)
    flash('Email alerts are on.' if on else 'Email alerts are off.')
    return redirect(url_for('auth.team'))


@auth.route('/team/invite', methods=['POST'])
@owner_only
def invite():
    token = store.create_link(g.user['organisation_id'])
    link = current_app.config['SITE_URL'] + url_for('auth.join', token=token)
    return team_page(link=link)


@auth.route('/team/<int:user_id>/remove', methods=['POST'])
@owner_only
def remove(user_id):
    if not store.remove_member(g.user['organisation_id'], user_id):
        abort(404, 'That person is no longer in your organisation.')
    flash('Removed from your organisation.')
    return redirect(url_for('auth.team'))
