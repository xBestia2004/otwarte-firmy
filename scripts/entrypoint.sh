#!/bin/sh
# Punkt wejścia kontenera: migracje + przykładowy podmiot przy pierwszym starcie.
set -eu

role="${1:-web}"

if [ "$role" = "web" ] || [ "$role" = "migrate" ]; then
  python manage.py migrate --noinput
  python manage.py collectstatic --noinput
  # Wczytaj przykładowy odpis ORLEN-u, jeśli baza jest pusta.
  python manage.py load_example --if-empty || true
fi

case "$role" in
  web)
    if [ "${DEBUG:-0}" = "1" ]; then
      exec python manage.py runserver 0.0.0.0:8000
    fi
    exec gunicorn otwarte_firmy.wsgi:application --bind 0.0.0.0:8000 --workers 2 --timeout 60
    ;;
  worker)
    exec celery -A otwarte_firmy worker --loglevel=info
    ;;
  beat)
    exec celery -A otwarte_firmy beat --loglevel=info
    ;;
  migrate)
    exit 0
    ;;
  *)
    exec "$@"
    ;;
esac
