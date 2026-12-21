#!/usr/bin/env python3
import sys

with open('build.py', 'r') as f:
    content = f.read()

# Add timedelta to the datetime import
content = content.replace(
    'from datetime import datetime',
    'from datetime import datetime, timedelta'
)

# Add ZoneInfo import after the datetime import
if 'from zoneinfo import ZoneInfo' not in content:
    lines = content.split('\n')
    new_lines = []
    for i, line in enumerate(lines):
        new_lines.append(line)
        if line.strip() == 'from datetime import datetime, timedelta':
            new_lines.append('from zoneinfo import ZoneInfo')
    content = '\n'.join(new_lines)

with open('build.py', 'w') as f:
    f.write(content)

print('Imports updated successfully')