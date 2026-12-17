#!/bin/sh
set -eu
exec python manage.py shell -v 0 -c 'from hotspot.operations import loop;loop()'
