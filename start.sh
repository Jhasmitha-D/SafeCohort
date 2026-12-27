#!/bin/sh
# Opens SafeCohort on a Mac or Linux: sh start.sh [zip, folder or CSV files to clean first]
for python in python3 python3.14 python3.13 python3.12 python3.11; do
    if "$python" -c "import sys; sys.exit(sys.version_info[:2] < (3, 11))" 2>/dev/null; then
        exec "$python" "$(dirname "$0")/start.py" "$@"
    fi
done
echo "SafeCohort needs Python 3.11 or newer. Get it from https://www.python.org/downloads/"
exit 1
