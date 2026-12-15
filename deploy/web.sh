#!/bin/sh
set -eu
python manage.py migrate --noinput
python manage.py shell -c 'from hotspot.bootstrap import seed;seed()'
exec gunicorn hotspot.wsgi --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 40 --error-logfile - --log-level warning --no-control-socket
