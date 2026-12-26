import logging
import os
import sys

# put the web folder first, so `app` and `src` are always the ones in here,
# whichever folder the app is started from
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app

logging.basicConfig(level=logging.INFO)

app = create_app()

if __name__ == '__main__':
    # set FLASK_DEBUG=1 while developing. it must stay off anywhere public.
    app.run(debug=os.environ.get('FLASK_DEBUG') == '1')
